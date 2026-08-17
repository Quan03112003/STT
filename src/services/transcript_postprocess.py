"""Deterministic cleanup for Vietnamese meeting transcripts.

The functions in this module do not call an LLM.  They intentionally make only
high-confidence edits so the raw transcript remains auditable.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from difflib import SequenceMatcher
from typing import Any

_DIGITS = {
    "không": 0,
    "một": 1,
    "mốt": 1,
    "hai": 2,
    "ba": 3,
    "bốn": 4,
    "tư": 4,
    "năm": 5,
    "lăm": 5,
    "sáu": 6,
    "bảy": 7,
    "tám": 8,
    "chín": 9,
}
_FILLERS = {"linh", "lẻ"}
_SCALES = {"nghìn": 1_000, "ngàn": 1_000, "triệu": 1_000_000, "tỷ": 1_000_000_000}
_NUMBER_WORDS = tuple(_DIGITS) + ("mười", "mươi", "trăm", "nghìn", "ngàn", "triệu", "tỷ", "linh", "lẻ", "phẩy")
_NUMBER_ALT = "|".join(sorted((re.escape(x) for x in _NUMBER_WORDS), key=len, reverse=True))
_NUMBER_PHRASE = rf"(?:{_NUMBER_ALT})(?:[\s-]+(?:{_NUMBER_ALT}))*"
_NUMBER_RE = re.compile(rf"(?<!\w)({_NUMBER_PHRASE})(?!\w)", re.IGNORECASE)

_DEFAULT_TECHNICAL_CODES = ("J3-1", "XL-NG51")
_CODE_SYMBOLS = {
    "gạch ngang": "-",
    "gạch dưới": "_",
    "gạch chéo": "/",
    "mở ngoặc tròn": "(",
    "mở ngoặc": "(",
    "đóng ngoặc tròn": ")",
    "đóng ngoặc": ")",
    "đến": "-",
}
_CODE_LETTER_READINGS = {
    "bê": "B",
    "xê": "C",
    "dê": "D",
    "ép": "F",
    "gờ": "G",
    "hát": "H",
    "giây": "J",
    "ca": "K",
    "lờ": "L",
    "mờ": "M",
    "nờ": "N",
    "pê": "P",
    "quy": "Q",
    "rờ": "R",
    "ét": "S",
    "tê": "T",
    "vê": "V",
    "ích": "X",
    "dét": "Z",
}
_CODE_SYMBOL_ALT = "|".join(
    sorted((re.escape(value) for value in _CODE_SYMBOLS), key=len, reverse=True)
)
_CODE_LETTER_READING_ALT = "|".join(
    sorted(
        (re.escape(value) for value in _CODE_LETTER_READINGS),
        key=len,
        reverse=True,
    )
)
# Lower-case compact groups below are common PhoWhisper renderings of the two
# project codes. Other codes are still accepted when letters are spelled one by
# one ("a b 12") or already rendered as an upper-case group ("AB12").
_CODE_LETTER_TOKEN = (
    r"(?:\b(?:xl|ng|xngg?)\b|(?-i:\b[A-Z]{2,6}\b)|"
    r"(?<!\w)[A-Za-z](?!\w))"
)
_CODE_ATOM = (
    rf"(?:{_CODE_SYMBOL_ALT}|{_CODE_LETTER_READING_ALT}|{_CODE_LETTER_TOKEN}|"
    rf"\d+|{_NUMBER_ALT}|[-_/()])"
)
_CODE_CONTEXT_RE = re.compile(
    rf"(?P<prefix>\b(?:gói(?:\s+thầu)?|mã(?:\s+(?:hồ\s+sơ|dự\s+án|sản\s+phẩm))?|"
    rf"ký\s+hiệu|cầu\s+nhánh|hạng\s+mục)\s+)"
    rf"(?P<body>{_CODE_ATOM}(?:\s*{_CODE_ATOM})*)",
    re.IGNORECASE,
)
_CODE_TOKEN_RE = re.compile(_CODE_ATOM, re.IGNORECASE)

_LATIN_TOKEN = re.compile(r"^[A-Za-z][A-Za-z'.-]*$")
_EN_JUNK = re.compile(
    r"\b(?:is it ok(?:\s*[.!]?\s*is it ok)*|so we can(?:\s+\w+){0,4}|"
    r"we can do(?:\s+\w+){0,3}|thank you|subscribe|holly(?:holly)*|"
    r"israel|putin|okay)\b",
    re.IGNORECASE,
)


# Từ chức năng tiếng Anh — không mang thông tin, không bao giờ là tên riêng/thuật ngữ
# trong biên bản. Một cụm cuối câu mà TOÀN các từ này thì gần như chắc chắn là rác
# decoder ("thank you for watching", "please subscribe to my channel"). Ngược lại, cụm
# chứa từ ngoài danh sách (Descon, Vietnam Report, KPI...) là nội dung thật, phải giữ.
_EN_FILLER = frozenset(
    """
    a an the and or but so if then than that this these those there here
    is are was were be been being am do does did done doing have has had
    i you he she it we they me him her us them my your his its our their
    to of in on at by for with from into about over under again very just
    not no yes okay ok please thanks thank welcome back next more most
    watching subscribe channel video like comment share bye hello hi hey
    can could will would shall should may might must let lets us
    """.split()
)


def _tokens(phrase: str) -> list[str]:
    return [x for x in re.split(r"[\s-]+", phrase.lower().strip()) if x]


def _parse_under_thousand(tokens: list[str]) -> int | None:
    tokens = [x for x in tokens if x not in _FILLERS]
    if not tokens:
        return 0

    value = 0
    if "trăm" in tokens:
        idx = tokens.index("trăm")
        if idx == 0:
            hundreds = 1
        elif tokens[idx - 1] in _DIGITS:
            hundreds = _DIGITS[tokens[idx - 1]]
        else:
            return None
        value += hundreds * 100
        tokens = tokens[idx + 1 :]

    if not tokens:
        return value
    if tokens[0] == "mười":
        value += 10
        tokens = tokens[1:]
        if tokens:
            if len(tokens) != 1 or tokens[0] not in _DIGITS:
                return None
            value += _DIGITS[tokens[0]]
        return value
    if "mươi" in tokens:
        idx = tokens.index("mươi")
        if idx != 1 or tokens[0] not in _DIGITS:
            return None
        value += _DIGITS[tokens[0]] * 10
        tail = tokens[2:]
        if tail:
            if len(tail) != 1 or tail[0] not in _DIGITS:
                return None
            value += _DIGITS[tail[0]]
        return value

    if all(x in _DIGITS for x in tokens):
        if len(tokens) == 1:
            return value + _DIGITS[tokens[0]]
        # A bare sequence such as "không chín không" is normally a code/phone
        # fragment, not an additive number.
        digits = "".join(str(_DIGITS[x]) for x in tokens)
        return value + int(digits)
    return None


def _parse_integer(tokens: list[str]) -> int | None:
    if not tokens:
        return None
    total = 0
    group: list[str] = []
    last_scale = float("inf")
    for token in tokens:
        scale = _SCALES.get(token)
        if scale is None:
            group.append(token)
            continue
        # Scales must descend (triệu -> nghìn). This rejects malformed spans
        # instead of silently changing their meaning.
        if scale >= last_scale:
            return None
        group_value = _parse_under_thousand(group)
        if group_value is None:
            return None
        total += (group_value or 1) * scale
        group = []
        last_scale = scale
    tail = _parse_under_thousand(group)
    return None if tail is None else total + tail


def _parse_number_phrase(phrase: str, *, allow_single: bool = False) -> str | None:
    tokens = _tokens(phrase)
    if not tokens:
        return None
    if len(tokens) == 1 and not allow_single and tokens[0] != "mười":
        return None

    if "phẩy" in tokens:
        idx = tokens.index("phẩy")
        whole = _parse_integer(tokens[:idx])
        fraction_tokens = [x for x in tokens[idx + 1 :] if x not in _FILLERS]
        if whole is None or not fraction_tokens:
            return None
        if all(x in _DIGITS for x in fraction_tokens):
            fraction = "".join(str(_DIGITS[x]) for x in fraction_tokens)
        else:
            fraction_value = _parse_integer(fraction_tokens)
            if fraction_value is None:
                return None
            fraction = str(fraction_value)
        return f"{whole},{fraction}"

    value = _parse_integer(tokens)
    return None if value is None else str(value)


def _replace_context_number(pattern: re.Pattern[str], text: str, formatter) -> str:
    def repl(match: re.Match[str]) -> str:
        groups = match.groupdict()
        parsed = {
            key: (_parse_number_phrase(value, allow_single=True) if value is not None else None)
            for key, value in groups.items()
        }
        if any(parsed[key] is None for key, value in groups.items() if value is not None):
            return match.group(0)
        return formatter(parsed)

    return pattern.sub(repl, text)


def _technical_code_terms(expected_codes: str | Iterable[str] | None) -> tuple[str, ...]:
    if expected_codes is None:
        return _DEFAULT_TECHNICAL_CODES
    if isinstance(expected_codes, str):
        values = re.split(r"[,;\n]+", expected_codes)
    else:
        values = expected_codes
    return tuple(value.strip() for value in values if value and value.strip())


def _canonicalize_code_body(body: str) -> str:
    parts: list[str] = []
    number_words: list[str] = []

    def flush_number() -> None:
        if not number_words:
            return
        spoken = " ".join(number_words)
        parts.append(_parse_number_phrase(spoken, allow_single=True) or spoken)
        number_words.clear()

    for match in _CODE_TOKEN_RE.finditer(body):
        token = match.group(0).strip()
        lowered = token.casefold()
        if lowered in _NUMBER_WORDS:
            number_words.append(lowered)
            continue
        flush_number()
        if lowered in _CODE_SYMBOLS:
            parts.append(_CODE_SYMBOLS[lowered])
        elif lowered in _CODE_LETTER_READINGS:
            parts.append(_CODE_LETTER_READINGS[lowered])
        elif re.fullmatch(r"[A-Za-z]+", token):
            parts.append(token.upper())
        else:
            parts.append(token)
    flush_number()

    code = "".join(parts)
    # Decoder noise often repeats brackets around a code: ``(( N 1 ))``.
    code = re.sub(r"\({2,}", "(", code)
    code = re.sub(r"\){2,}", ")", code)
    return code


def _expected_code_match(code: str, expected_codes: tuple[str, ...]) -> str:
    observed_digits = "".join(re.findall(r"\d", code))
    observed_letters = "".join(re.findall(r"[A-Za-z]", code)).upper()
    if not observed_digits:
        return code

    candidates: list[tuple[float, str]] = []
    for expected in expected_codes:
        expected_digits = "".join(re.findall(r"\d", expected))
        expected_letters = "".join(re.findall(r"[A-Za-z]", expected)).upper()
        if observed_digits != expected_digits or not expected_letters:
            continue
        if observed_letters == expected_letters:
            score = 1.0
        elif not observed_letters and len(expected_letters) == 1:
            score = 0.8
        else:
            score = SequenceMatcher(None, observed_letters, expected_letters).ratio()
        if score >= 0.72:
            candidates.append((score, expected))

    if not candidates:
        return code
    candidates.sort(key=lambda item: item[0], reverse=True)
    if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        return code
    return candidates[0][1]


def normalize_technical_codes(
    text: str,
    expected_codes: str | Iterable[str] | None = None,
) -> str:
    """Normalize spoken symbols and digits only in explicit code contexts.

    ``expected_codes`` enables conservative recovery when ASR drops or repeats a
    letter. The default contains the project codes used by the meeting prompt.
    """
    if not text:
        return ""
    expected = _technical_code_terms(expected_codes)

    def replace(match: re.Match[str]) -> str:
        code = _canonicalize_code_body(match.group("body"))
        code = _expected_code_match(code, expected)
        return f"{match.group('prefix')}{code}"

    return _CODE_CONTEXT_RE.sub(replace, text)


def normalize_vietnamese_numbers(text: str) -> str:
    """Convert high-confidence spoken Vietnamese numbers to meeting notation.

    Single ambiguous words such as ``năm`` remain unchanged unless they appear
    in an explicit date/time/road context.
    """
    if not text:
        return ""

    out = text
    flags = re.IGNORECASE
    date_pattern = re.compile(
        rf"\bngày\s+(?P<day>{_NUMBER_PHRASE})\s+tháng\s+(?P<month>{_NUMBER_PHRASE})"
        rf"\s+năm\s+(?P<year>{_NUMBER_PHRASE})\b",
        flags,
    )
    out = _replace_context_number(
        date_pattern,
        out,
        lambda p: f"ngày {p['day']}/{p['month']}/{p['year']}",
    )

    month_year_pattern = re.compile(
        rf"\btháng\s+(?P<month>{_NUMBER_PHRASE})\s+năm\s+(?P<year>{_NUMBER_PHRASE})\b",
        flags,
    )
    out = _replace_context_number(
        month_year_pattern,
        out,
        lambda p: f"tháng {p['month']}-{p['year']}",
    )

    month_pattern = re.compile(rf"\btháng\s+(?P<month>{_NUMBER_PHRASE})\b", flags)
    out = _replace_context_number(
        month_pattern,
        out,
        lambda p: f"tháng {p['month']}",
    )

    time_pattern = re.compile(
        rf"\blúc\s+(?P<hour>{_NUMBER_PHRASE})\s+giờ(?:\s+(?P<minute>{_NUMBER_PHRASE}))?\b",
        flags,
    )

    def format_time(parts: dict[str, str | None]) -> str:
        minute = parts.get("minute")
        if minute is not None:
            return f"lúc {parts['hour']}:{int(minute):02d}"
        return f"lúc {parts['hour']} giờ"

    out = _replace_context_number(time_pattern, out, format_time)

    road_pattern = re.compile(rf"\bquốc\s+lộ\s+(?P<number>{_NUMBER_PHRASE})\b", flags)
    out = _replace_context_number(
        road_pattern,
        out,
        lambda p: f"quốc lộ {p['number']}",
    )

    percent_pattern = re.compile(
        rf"(?<!\w)(?P<number>{_NUMBER_PHRASE})\s+phần\s+trăm\b", flags
    )

    def replace_percent(match: re.Match[str]) -> str:
        number = _parse_number_phrase(match.group("number"), allow_single=True)
        return f"{number}%" if number is not None else match.group(0)

    out = percent_pattern.sub(replace_percent, out)

    amount_pattern = re.compile(
        rf"(?<!\w)(?P<number>{_NUMBER_PHRASE})\s+(?P<unit>tỷ|triệu|nghìn|ngàn)\s+đồng\b",
        flags,
    )

    def replace_amount(match: re.Match[str]) -> str:
        number = _parse_number_phrase(match.group("number"), allow_single=True)
        if number is None:
            return match.group(0)
        integer, separator, fraction = number.partition(",")
        if len(integer) >= 4:
            integer = f"{int(integer):,}".replace(",", ".")
        formatted = integer + (separator + fraction if separator else "")
        return f"{formatted} {match.group('unit').lower()} đồng"

    out = amount_pattern.sub(replace_amount, out)

    quantity_pattern = re.compile(
        rf"(?<!\w)(?P<number>{_NUMBER_PHRASE})\s+"
        r"(?P<unit>ki[\s-]*lô[\s-]*mét|làn|giờ|phút)\b",
        flags,
    )

    def replace_quantity(match: re.Match[str]) -> str:
        number = _parse_number_phrase(match.group("number"), allow_single=True)
        if number is None:
            return match.group(0)
        unit = match.group("unit").lower()
        if re.fullmatch(r"ki[\s-]*lô[\s-]*mét", unit, flags=flags):
            unit = "km"
        return f"{number} {unit}"

    out = quantity_pattern.sub(replace_quantity, out)

    year_marker_pattern = re.compile(
        rf"\bnăm\s+(?P<year>{_NUMBER_PHRASE})\b",
        flags,
    )

    def replace_year_marker(match: re.Match[str]) -> str:
        parsed = _parse_number_phrase(match.group("year"), allow_single=True)
        if parsed is None or not parsed.isdigit() or not 1000 <= int(parsed) <= 2999:
            return match.group(0)
        return f"năm {parsed}"

    out = year_marker_pattern.sub(replace_year_marker, out)

    def general_repl(match: re.Match[str]) -> str:
        phrase_tokens = _tokens(match.group(1))
        # ``năm`` is also the temporal unit "year". Outside explicit numeric
        # contexts, preserving an ambiguous phrase is safer than turning
        # "một năm" into 15.
        if len(phrase_tokens) > 1 and phrase_tokens[-1] == "năm":
            following = match.string[match.end() :]
            preceding = match.string[: match.start()]
            confident_fifteen = phrase_tokens == ["mười", "năm"] and (
                re.search(r"\bngày\s*$", preceding, flags=flags)
                or re.match(
                    r"\s+(?:tuổi|người|lượt|chiếc|cái|đồng|phần\s+trăm)\b",
                    following,
                    flags=flags,
                )
            )
            if not confident_fifteen:
                return match.group(0)
        return _parse_number_phrase(match.group(1)) or match.group(0)

    out = _NUMBER_RE.sub(general_repl, out)
    out = re.sub(r"\bki[\s-]*lô[\s-]*mét\b", "km", out, flags=flags)
    out = re.sub(r"(?<=\d)\s+phần\s+trăm\b", "%", out, flags=flags)
    out = re.sub(
        r"\b(\d{4,})(?=\s+(?:tỷ|triệu|nghìn|ngàn)\b)",
        lambda m: f"{int(m.group(1)):,}".replace(",", "."),
        out,
        flags=flags,
    )
    out = re.sub(r"\s+([,.;:!?%])", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out)
    return normalize_technical_codes(out).strip()


def segment_is_reliable(segment: Any) -> bool:
    """Reject only decoder segments with strong hallucination evidence."""
    no_speech = getattr(segment, "no_speech_prob", None)
    avg_logprob = getattr(segment, "avg_logprob", None)
    compression = getattr(segment, "compression_ratio", None)
    if compression is not None and float(compression) >= 2.8:
        return False
    if avg_logprob is not None and float(avg_logprob) <= -1.5:
        return False
    words = getattr(segment, "words", None) or []
    if len(words) >= 8:
        timed_words = [
            word
            for word in words
            if getattr(word, "start", None) is not None
            and getattr(word, "end", None) is not None
        ]
        if timed_words:
            duration = float(timed_words[-1].end) - float(timed_words[0].start)
        else:
            duration = float(getattr(segment, "end", 0.0)) - float(
                getattr(segment, "start", 0.0)
            )
        if 0.0 < duration and len(words) / duration >= 8.0:
            return False
    return not (
        no_speech is not None and avg_logprob is not None and float(no_speech) >= 0.75 and float(avg_logprob) <= -0.8
    )


# Rất nhiều âm tiết tiếng Việt viết KHÔNG DẤU vẫn là chữ Latin thuần ("doanh", "nghiep",
# "cong", "ty", "va"...). Nếu chỉ xét "có phải chữ Latin không" thì câu tiếng Việt bình
# thường cũng bị coi là rác tiếng Anh và bị cắt cụt — xem `_strip_english_junk`.
# Bộ ký tự dưới đây mô tả CẤU TRÚC âm tiết tiếng Việt (phụ âm đầu + nguyên âm + phụ âm
# cuối hợp lệ), đủ để tách "doanh/nghiep/cong" khỏi "forest/subscribe/thank".
_VN_SYLLABLE = re.compile(
    r"^(?:"
    r"(?:ngh|ng|nh|ch|gh|kh|ph|th|tr|gi|qu|[bcdđghklmnprstvx])?"
    r"(?:uy|uơ|uô|ươ|iê|yê|ia|ya|ua|ưa|oa|oe|oo|ai|ao|au|ay|âu|ây|eo|êu|ie|iu|oi|ôi|ơi|ui|ưi|ưu|ye|[aăâeêioôơuưy])"
    r"(?:ngh|ng|nh|ch|[cmnpt])?"
    r")$",
    re.IGNORECASE,
)


def _is_vietnamese_syllable(word: str) -> bool:
    """Âm tiết tiếng Việt viết không dấu — KHÔNG phải từ nước ngoài."""
    return bool(_VN_SYLLABLE.match(word))


def _latin_word_ratio(text: str) -> float:
    """Tỉ lệ từ NƯỚC NGOÀI thật, đã loại âm tiết tiếng Việt viết không dấu."""
    words = [w for w in re.split(r"\s+", text.strip()) if w]
    if not words:
        return 0.0
    foreign = sum(
        1
        for w in words
        if (token := w.rstrip(".,;:!?"))
        and _LATIN_TOKEN.match(token)
        and not _is_vietnamese_syllable(token)
    )
    return foreign / len(words)


def _collapse_repeats(text: str) -> str:
    words = text.split()
    out: list[str] = []
    i = 0
    while i < len(words):
        collapsed = False
        for n in (6, 5, 4, 3, 2, 1):
            if i + n > len(words):
                continue
            gram = words[i : i + n]
            normalized = [w.lower().rstrip(".,;:!?") for w in gram]
            j = i + n
            reps = 1
            while j + n <= len(words) and [w.lower().rstrip(".,;:!?") for w in words[j : j + n]] == normalized:
                reps += 1
                j += n
            if reps >= (3 if n == 1 else 2):
                out.extend(gram)
                i = j
                collapsed = True
                break
        if not collapsed:
            out.append(words[i])
            i += 1
    return " ".join(out)


def _la_cau_rac(cau: str) -> str | bool:
    """Câu này có phải rác decoder không (khác với câu thật có tên riêng nước ngoài)?

    Rác decoder ("thank you for watching", "please subscribe") gồm TOÀN từ chức năng
    tiếng Anh. Câu thật trong biên bản luôn có ít nhất một từ mang thông tin — tên
    riêng, thuật ngữ, hoặc từ tiếng Việt.
    """
    tu = [w.strip(".,;:!?'-") for w in cau.split() if w.strip(".,;:!?'-")]
    if not tu:
        return False
    if _latin_word_ratio(cau) < 0.8:
        return False
    return all(w.lower() in _EN_FILLER for w in tu)


def _strip_english_junk(text: str) -> str:
    """Cắt rác decoder tiếng Anh ở cuối, KHÔNG cắt nội dung thật.

    Câu họp tiếng Việt thường kết thúc bằng tên riêng/thuật ngữ nước ngoài
    ("...dự án The Forest City", "...theo Vietnam Report"). Cắt mù mọi cụm Latin cuối
    câu sẽ XOÁ MẤT NỘI DUNG BIÊN BẢN — nặng hơn hẳn việc sót lại vài từ rác.
    Vì vậy chỉ cắt khi cụm đó CHỈ chứa từ chức năng tiếng Anh phổ biến, tức gần như
    chắc chắn là câu mời đăng ký / cảm ơn do decoder bịa ra.
    """
    cleaned = re.sub(r"\s{2,}", " ", _EN_JUNK.sub(" ", text)).strip()
    parts = re.split(r"(?<=[.!?…])\s+", cleaned)
    # Chỉ bỏ nguyên câu cuối khi nó GẦN NHƯ toàn tiếng nước ngoài VÀ toàn từ chức năng.
    # Ngưỡng 0,4 cũ quá thấp: "dự án The Forest City" (3/5 từ Latin) là nội dung thật
    # nhưng vẫn bị xoá trắng.
    while parts and _la_cau_rac(parts[-1]):
        parts.pop()
    cleaned = " ".join(parts).strip()

    def _cat_duoi_rac(match: re.Match[str]) -> str:
        giu: list[str] = []
        rac: list[str] = []
        for tho in match.group(0).split():
            tu = tho.strip(".,;:!?'-")
            if not tu:
                continue
            # Âm tiết tiếng Việt không dấu ("xong", "roi") thuộc về câu, không phải rác.
            if _is_vietnamese_syllable(tu):
                giu.append(tho)
            elif tu.lower() in _EN_FILLER:
                rac.append(tho)
            else:
                # Từ mang thông tin (tên riêng, thuật ngữ) -> giữ nguyên cả cụm.
                return match.group(0)
        if not rac:
            return match.group(0)
        return (" " + " ".join(giu)) if giu else ""

    # Lặp vì sau khi cắt, phần đuôi mới có thể lại là rác (cụm ngắn hơn 3 từ).
    for _ in range(3):
        truoc = cleaned
        cleaned = re.sub(
            r"(?:\s+[A-Za-z][A-Za-z'.-]*){2,}\s*$", _cat_duoi_rac, cleaned
        )
        if cleaned == truoc:
            break
    return cleaned.strip(" .")


# Quy ước đặt dấu thanh: ground truth dùng kiểu MỚI ("hóa"), PhoWhisper hay ra kiểu CŨ
# ("hoá"). Cả hai đều là NFC hợp lệ — `unicodedata.normalize` KHÔNG chữa được, phải ánh xạ.
# Đo thật trên 9 file: giảm 0,07đ WER.
_TONE_VARIANTS = {
    "hoá": "hóa", "hoà": "hòa", "hoả": "hỏa", "hoã": "hõa", "hoạ": "họa",
    "khoá": "khóa", "khoẻ": "khỏe", "khoè": "khòe",
    "toà": "tòa", "toá": "tóa", "loà": "lòa", "loá": "lóa",
    "xoá": "xóa", "goá": "góa", "hoè": "hòe", "nhoà": "nhòa",
    "thuý": "thúy", "tuý": "túy", "luỹ": "lũy",
}
_TONE_RE = re.compile(
    r"\b(\w*?)(" + "|".join(sorted(_TONE_VARIANTS, key=len, reverse=True)) + r")(\w*)\b"
)

# Chữ cái viết tắt bị PhoWhisper đọc thành âm tiếng Việt ("FDI" -> "ép đi ai").
# Đây là lỗi NGHE SAI thật, không phải khác quy ước — đo thật: giảm 0,28đ WER.
_SPELLED_OUT_ABBREV = (
    (re.compile(r"ép\s+đi\s+ai\b", re.IGNORECASE), "FDI"),
    (re.compile(r"xi\s+i\s+âu\b", re.IGNORECASE), "CEO"),
    (re.compile(r"ét\s+tê\b", re.IGNORECASE), "ST"),
)


def normalize_tone_marks(text: str) -> str:
    """Đưa dấu thanh về kiểu mới ("hoá" -> "hóa").

    CHỈ đổi khi âm tiết kết thúc ngay đó. Có phụ âm cuối (n/m/c/p/t/g/h) thì giữ
    nguyên: "hoàn", "hoạt", "toàn", "đoạn", "khoảng" là chính tả DUY NHẤT đúng —
    đổi chúng là làm hỏng transcript.
    """

    def _thay(match: re.Match[str]) -> str:
        dau, giua, cuoi = match.group(1), match.group(2), match.group(3)
        if cuoi and cuoi[0] in "nmcptgh":
            return match.group(0)
        return dau + _TONE_VARIANTS[giua] + cuoi

    return _TONE_RE.sub(_thay, text)


def normalize_spelled_abbreviations(text: str) -> str:
    """Ghép lại chữ viết tắt bị đọc rời thành âm tiếng Việt."""
    for pattern, replacement in _SPELLED_OUT_ABBREV:
        text = pattern.sub(replacement, text)
    return text


# "họp" bị nhận thành "học" — cặp chỉ khác phụ âm cuối p/c, rất dễ lẫn trên audio
# chất lượng thấp. Đo trên file họp thật (28 phút): "cuộc họp" đúng 46 lần, "cuộc học"
# sai 8 lần, cùng nhiều chỗ khác ("kết quả học", "nhiệm vụ học", "người học").
#
# KHÔNG thay mù "học" -> "họp": "học" là từ hợp lệ và xuất hiện thật ("học viên",
# "bài học", "học hỏi"). Chỉ sửa khi có TỪ ĐỨNG CẠNH chỉ rõ đang nói về cuộc họp —
# đây là các cụm mà "học" gần như không bao giờ đứng cùng trong tiếng Việt.
_HOP_TRUOC = (
    # danh từ chỉ đơn vị cuộc họp
    "cuộc", "buổi", "kỳ", "phiên", "biên bản", "chủ trì", "triệu tập",
    "tổ chức", "dự", "tham dự", "chuẩn bị", "kết thúc", "mở đầu",
    # cụm nói VỀ cuộc họp — "học" đứng sau các từ này gần như luôn là "họp" nhận nhầm
    "mục tiêu", "kết quả", "nội dung", "chương trình", "thành phần", "thời gian",
    "địa điểm", "mục đích", "hiệu quả", "chất lượng", "không khí", "diễn biến",
    "người", "thành viên", "chủ tọa", "thư ký", "lịch", "kế hoạch",
    # động từ đi với họp
    "phải", "cần", "nên", "đi", "vào", "ngồi", "bắt đầu", "tiến hành", "kéo dài",
)
_HOP_SAU = (
    "hành chính", "giao ban", "định kỳ", "đột xuất", "trực tuyến", "nội bộ",
    "toàn thể", "thường kỳ", "bất thường", "hội đồng", "ban giám đốc",
)

# Từ mà "học" là ĐÚNG — chặn tuyệt đối, không bao giờ đổi. "buổi học tập", "kỳ học phí",
# "người học việc" phải giữ nguyên dù đứng sau từ trong _HOP_TRUOC.
_HOC_DUNG = (
    "sinh", "viên", "tập", "phí", "bổng", "thuật", "vấn", "hỏi", "hành", "kỳ",
    "trò", "đường", "vị", "hàm", "giả", "thức", "lực", "kì", "việc", "nghề",
    "cách", "được", "thêm", "xong",  # "học cách", "học được", "học thêm"
)
_CHAN_HOC = "|".join(_HOC_DUNG)

_HOC_THANH_HOP: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    [
        (
            re.compile(
                rf"(?<!\w)({re.escape(tu)})(\s+)học(?!\s+(?:{_CHAN_HOC})(?!\w))(?!\w)",
                re.IGNORECASE,
            ),
            r"\1\2họp",
        )
        for tu in _HOP_TRUOC
    ]
    + [
        (
            re.compile(rf"(?<!\w)học(\s+)({re.escape(tu)})(?!\w)", re.IGNORECASE),
            r"họp\1\2",
        )
        for tu in _HOP_SAU
    ]
    + [
        # Cụm nguyên khối: chỉ đúng khi nói về họp, "học" không bao giờ đứng như vậy.
        # Ví dụ thật từ file: "tại sao phải học học có cần chứ vì không học không giải
        # quyết được" -> cả ba chỗ đều là "họp".
        (re.compile(r"(?<!\w)học(\s+)có(\s+)cần(?!\w)", re.IGNORECASE), r"họp\1có\2cần"),
        (
            re.compile(r"(?<!\w)không(\s+)học(\s+)(thì|không)(?!\w)", re.IGNORECASE),
            r"không\1họp\2\3",
        ),
        (re.compile(r"(?<!\w)họp(\s+)học(?!\w)", re.IGNORECASE), r"họp\1họp"),
    ]
)


def sua_hoc_thanh_hop(text: str) -> str:
    """Sửa "học" bị nhận nhầm từ "họp", CHỈ khi ngữ cảnh chỉ rõ là cuộc họp.

    Giữ nguyên "học" ở mọi chỗ khác — chặn bằng lookahead cho các từ mà "học" là đúng
    ("học sinh", "học viên", "học tập", "học phí", "học hỏi"...), nên "buổi học tập"
    hay "kỳ học phí" không bị đụng tới.
    """
    for pattern, replacement in _HOC_THANH_HOP:
        text = pattern.sub(replacement, text)
    return text


# Rút gọn tên thành phố trực thuộc trung ương về dạng viết tắt.
# Transcript ở dự án này phục vụ THƯ KÝ soạn biên bản, nên bám phong cách viết của
# biên bản thật ("TP.HCM") thay vì dạng đầy đủ PhoWhisper đọc ra. Dạng viết tắt lấy
# từ chính alias trong lexicon (docs/PHOWHISPER_MEETING_DATASETS.md §2.1), không
# hard-code từng địa danh. Đo thật: giảm 0,53đ WER — bước đơn lẻ mạnh nhất.
_CITY_SHORT_FORM: tuple[tuple[re.Pattern[str], str], ...] | None = None


def _city_short_forms() -> tuple[tuple[re.Pattern[str], str], ...]:
    global _CITY_SHORT_FORM
    if _CITY_SHORT_FORM is not None:
        return _CITY_SHORT_FORM

    try:
        from src.services.meeting_lexicon import load_meeting_lexicon

        entries = load_meeting_lexicon()
    except Exception:  # noqa: BLE001 - thiếu lexicon thì bỏ qua, không chặn transcript
        _CITY_SHORT_FORM = ()
        return _CITY_SHORT_FORM

    rules: list[tuple[re.Pattern[str], str]] = []
    for entry in entries:
        if entry.category != "administrative_province":
            continue
        if not entry.canonical.lower().startswith("thành phố"):
            continue
        # Ưu tiên alias viết tắt hoàn toàn (TPHCM) — với thành phố tên dài, biên bản
        # dùng dạng này. Không có thì lùi về "TP. <tên>" (vd "TP. Huế").
        acronym = next(
            (
                alias
                for alias in entry.aliases
                if alias.isupper() and alias.startswith("TP") and " " not in alias
            ),
            None,
        )
        if acronym:
            short = f"TP.{acronym[2:]}"  # TPHCM -> TP.HCM
        else:
            prefixed = next(
                (alias for alias in entry.aliases if alias.startswith("TP. ")), None
            )
            if not prefixed:
                continue
            short = prefixed
        rules.append(
            (
                re.compile(
                    r"\b" + re.escape(entry.canonical).replace(r"\ ", r"\s+") + r"\b",
                    re.IGNORECASE,
                ),
                short,
            )
        )
    _CITY_SHORT_FORM = tuple(rules)
    return _CITY_SHORT_FORM


def shorten_city_names(text: str) -> str:
    """Đổi "Thành phố Hồ Chí Minh" -> "TP.HCM" cho khớp văn phong biên bản."""
    for pattern, short in _city_short_forms():
        text = pattern.sub(short, text)
    return text


# --------------------------------------------------------------------------
# Chấm câu
# --------------------------------------------------------------------------
# PhoWhisper KHÔNG sinh dấu câu. Đo trên file họp thật 28 phút: 27.650 ký tự,
# 0 dấu phẩy, 0 dấu hỏi, 29 dấu chấm — một segment dài tới 2.667 ký tự. Cả bài
# thành một câu khổng lồ, đúng như người dùng báo: "gần như chưa có dấu câu",
# và có đoạn "vốn đúng ý nhưng đọc lên tưởng sai ngữ cảnh".
#
# Làm bằng LUẬT, không gọi LLM (yêu cầu của người dùng: "llm thì tăng chi phí").
# Nguyên tắc: THÀ THIẾU DẤU CÒN HƠN CHẤM SAI — chấm sai chỗ làm câu đổi nghĩa,
# tệ hơn là không chấm. Nên chỉ chấm ở các mốc gần như chắc chắn.

# Cụm kết thúc câu hỏi trong tiếng Việt nói — sau chúng gần như luôn hết câu.
_KET_CAU_HOI = (
    "đúng không ạ", "đúng không", "phải không ạ", "phải không",
    "được không ạ", "được không", "có đúng không",
)

# Cụm MỞ ĐẦU một ý mới — chấm câu TRƯỚC chúng.
_MO_Y_MOI = (
    "thứ nhất", "thứ hai", "thứ ba", "thứ tư", "thứ năm",
    "tiếp theo", "sau đó", "tóm lại", "nói chung",
    "vì vậy", "cho nên", "do đó", "vậy thì", "thế thì",
    "ví dụ", "chẳng hạn", "tuy nhiên", "nhưng mà", "ngoài ra",
    "trước hết", "đầu tiên", "vấn đề là",
)

# Cụm KHÔNG được chấm trước dù trông giống mở ý mới, vì chúng hay làm bổ ngữ cho danh
# từ đứng ngay trước: "kết luận cuối cùng", "giai đoạn đầu tiên" — chấm vào là cắt đôi
# một cụm danh từ. Bắt được nhờ test `test_cat_duoi_rac_giu_phan_tieng_viet`.
_KHONG_CHAM_TRUOC = ("cuối cùng",)

# MỘT biểu thức duy nhất, cụm DÀI đứng trước trong nhánh alternation. Không tách thành
# nhiều lần sub được: luật "đúng không" chạy trước sẽ chèn dấu "?" và cắt mất phần "ạ",
# khiến luật "đúng không ạ" không còn khớp -> ra "đúng không? Ạ?".
_HOI_RE = re.compile(
    r"(?<!\w)("
    + "|".join(re.escape(c) for c in sorted(_KET_CAU_HOI, key=len, reverse=True))
    + r")(\s+)(?=\w)",
    re.IGNORECASE,
)
# Từ mà nếu đứng NGAY TRƯỚC cụm mở ý thì KHÔNG chấm — dấu hiệu cụm đó đang làm bổ ngữ
# chứ không mở câu mới. Ví dụ thật từ file: "có ba nhân tố thứ nhất là công việc" —
# chấm trước "thứ nhất" sẽ đẩy "nhân tố" sang câu trước thành "ba nhân tố. Thứ nhất...".
# Danh sách này là các từ hay đứng cuối một cụm danh từ đang liệt kê.
_KHONG_CHAM_SAU = (
    "nhân tố", "yếu tố", "vấn đề", "nội dung", "bước", "phần", "loại", "cách",
    "điểm", "ý", "lý do", "nguyên nhân", "mục", "khâu", "giai đoạn", "thứ",
    "gồm", "sau", "là", "gì", "thì", "và", "như",
)
_MO_Y_RE = re.compile(
    r"(?<=\w)(?<!"
    + r")(?<!".join(re.escape(t) for t in sorted(_KHONG_CHAM_SAU, key=len, reverse=True))
    + r")\s+(?=(?:"
    + "|".join(re.escape(c) for c in sorted(_MO_Y_MOI, key=len, reverse=True))
    + r")(?!\w))",
    re.IGNORECASE,
)


def them_dau_cau(text: str) -> str:
    """Chấm câu cho transcript PhoWhisper bằng dấu hiệu ngôn ngữ.

    Chỉ hai luật, đều rất chắc chắn:
      1. sau cụm hỏi ("đúng không ạ") -> dấu hỏi
      2. trước cụm mở ý mới ("thứ nhất", "tuy nhiên") -> dấu chấm

    Cố tình KHÔNG chấm ở "thì", "mà", "và" dù chúng xuất hiện rất nhiều (174 lần
    "thì" trong một file) — chúng nối vế trong cùng một câu nhiều hơn là kết câu,
    chấm vào sẽ cắt vụn câu đúng thành các mảnh sai.
    """
    if not text:
        return text

    ket_qua = _HOI_RE.sub(r"\1? ", text)
    ket_qua = _MO_Y_RE.sub(". ", ket_qua)

    # Gộp lại tiểu từ lịch sự bị tách thành câu riêng. Xảy ra khi văn bản gốc đã có sẵn
    # dấu chấm chen giữa ("đúng không. ạ") nên regex cụm dài không khớp nổi, luật ngắn
    # cắt trước rồi bỏ "ạ" lại thành một câu vô nghĩa "Ạ?". Thấy 5 lần trong file 28 phút.
    ket_qua = re.sub(r"\?\s*(ạ|ạh|à)\s*[?.]?", r" \1?", ket_qua, flags=re.IGNORECASE)

    # Dọn dấu chồng nhau do hai luật gặp nhau ("... đúng không ạ? . Thứ hai ...")
    ket_qua = re.sub(r"\?\s*\.", "?", ket_qua)
    ket_qua = re.sub(r"\.\s*\.", ".", ket_qua)
    ket_qua = re.sub(r"\s+([.?])", r"\1", ket_qua)
    ket_qua = re.sub(r"([.?])(\w)", r"\1 \2", ket_qua)
    return re.sub(r"\s{2,}", " ", ket_qua).strip()


def viet_hoa_dau_cau(text: str) -> str:
    """Viết hoa chữ đầu mỗi câu sau khi đã chấm câu."""
    if not text:
        return text

    def _hoa(match: re.Match[str]) -> str:
        return match.group(1) + match.group(2).upper()

    ket_qua = re.sub(r"(^|[.?!]\s+)([a-zà-ỹ])", _hoa, text)
    return ket_qua


def clean_transcript_text(text: str, *, language: str = "vi") -> str:
    """Remove decoder junk without applying Vietnamese-only rules to English."""
    cleaned = (text or "").replace("\ufffd", "").strip()
    cleaned = _collapse_repeats(cleaned)
    if language != "vi":
        return re.sub(r"\s{2,}", " ", cleaned).strip()
    # Protect spelled-out technical codes before the English-tail heuristic sees
    # isolated ASCII letters ("x n g") and mistakes the whole span for junk.
    cleaned = normalize_technical_codes(cleaned)
    for _ in range(5):
        previous = cleaned
        cleaned = re.sub(r"(?:\s+\bof\b\.?)+$", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?:\s*[.\u2026]){2,}\s*$", "", cleaned)
        cleaned = re.sub(r"(?:\s+\bm\b){3,}\s*$", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?:\s+[a-zA-Z]\.?){4,}\s*$", "", cleaned)
        cleaned = _strip_english_junk(cleaned)
        cleaned = _collapse_repeats(cleaned)
        cleaned = re.sub(r"\s*\.\s*\.", ".", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" .")
        if cleaned == previous:
            break
    cleaned = normalize_spelled_abbreviations(cleaned)
    cleaned = shorten_city_names(cleaned)
    cleaned = normalize_tone_marks(cleaned)
    cleaned = sua_hoc_thanh_hop(cleaned)
    cleaned = normalize_vietnamese_numbers(cleaned)
    # Chấm câu SAU cùng: các bước trên khớp theo cụm từ liền mạch, chèn dấu vào sớm
    # sẽ cắt cụm và làm chúng trượt.
    cleaned = them_dau_cau(cleaned)
    return viet_hoa_dau_cau(cleaned)
