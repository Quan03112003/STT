"""Tra cứu tên riêng cuộc họp từ lexicon cục bộ.

Dataset chỉ cung cấp ứng viên dạng chữ, không thay đổi trọng số PhoWhisper. Module này
chuẩn hóa hotword người dùng nhập và lấy thêm tên xuất hiện nguyên văn trong tiêu đề job.
Nếu chưa chạy ``scripts/build_pho_lexicon.py`` thì giữ nguyên hotword người dùng nhập.
"""

import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

LEXICON_PATH = Path(__file__).resolve().parents[2] / "data" / "pho_lexicon" / "processed" / "entities.jsonl"
MEETING_PHRASE_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "vimd_meeting_phrases" / "phrases.jsonl"
)
MAX_HOTWORDS = 6
MAX_HOTWORD_CHARS = 180
MAX_CONTEXT_PHRASES = 2
MAX_ENGLISH_CONTEXT_TERMS = 2
DOMAIN_TITLE_TERMS = (
    "Chính phủ", "Quốc hội", "đầu tư công", "ngân sách nhà nước", "marketing", "bán hàng",
    "chuyển đổi số", "trí tuệ nhân tạo", "y tế", "bệnh viện", "giáo dục", "giao thông",
    "cao tốc", "xây dựng", "hạ tầng", "nông nghiệp", "môi trường", "công nghiệp",
    "năng lượng", "nhân sự", "lao động", "pháp luật", "an ninh", "quốc phòng",
    "du lịch", "thể thao", "đối ngoại", "thiên tai", "phòng cháy chữa cháy",
)
ENGLISH_TECHNICAL_TERMS = (
    "REST API", "GraphQL", "FastAPI", "PostgreSQL", "MySQL", "Redis",
    "Docker", "Kubernetes", "GitHub", "GitLab", "CI/CD", "DevOps",
    "machine learning", "deep learning", "artificial intelligence",
    "frontend", "backend", "database", "cloud", "microservice", "serverless",
    "dashboard", "workflow", "roadmap", "deadline", "security", "compliance",
    "blockchain", "fintech", "e-commerce", "SaaS", "API", "SDK", "KPI",
    "OKR", "LLM", "RAG", "CRM", "ERP", "AI",
)
_SPLIT_RE = re.compile(r"[,;\n]+")
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_ACRONYM_READINGS = {
    "A": "a",
    "B": "bê",
    "C": "xê",
    "D": "dê",
    "E": "e",
    "F": "ép",
    "G": "gờ",
    "H": "hát",
    "I": "i",
    "J": "giây",
    "K": "ca",
    "L": "lờ",
    "M": "mờ",
    "N": "nờ",
    "O": "ô",
    "P": "pê",
    "Q": "quy",
    "R": "rờ",
    "S": "ét",
    "T": "tê",
    "U": "u",
    "V": "vê",
    "W": "vê kép",
    "X": "ích",
    "Y": "i dài",
    "Z": "dét",
}


@dataclass(frozen=True)
class LexiconEntry:
    canonical: str
    aliases: tuple[str, ...]
    category: str
    source: str


@dataclass(frozen=True)
class MeetingPhrase:
    canonical: str
    matched_terms: tuple[str, ...]
    direct_topics: tuple[str, ...]
    score: float


@dataclass(frozen=True)
class _CorrectionTarget:
    display: str
    expected_words: tuple[str, ...]
    exact_forms: tuple[tuple[str, ...], ...]


def normalize_lookup(value: str) -> str:
    """Chuẩn hóa để so khớp không dấu, không phân biệt hoa thường."""
    normalized = unicodedata.normalize("NFD", " ".join(value.strip().split()).casefold())
    return "".join(char for char in normalized if unicodedata.category(char) != "Mn")


@lru_cache(maxsize=4)
def _load_lexicon_cached(path_value: str, modified_ns: int) -> tuple[LexiconEntry, ...]:
    del modified_ns  # Chỉ dùng trong cache key để tự nạp lại khi snapshot thay đổi.
    entries: list[LexiconEntry] = []
    with Path(path_value).open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            payload = json.loads(line)
            canonical = " ".join(str(payload.get("canonical", "")).split())
            if not canonical:
                continue
            acronym_aliases = [
                token.strip(".,()[]")
                for token in canonical.split()
                if 2 <= len(token.strip(".,()[]")) <= 12
                and token.strip(".,()[]").isascii()
                and token.strip(".,()[]").isupper()
            ]
            aliases = tuple(
                alias
                for alias in dict.fromkeys(
                    " ".join(str(value).split())
                    for value in [
                        canonical,
                        *(payload.get("aliases") or []),
                        *acronym_aliases,
                    ]
                )
                if alias
            )
            entries.append(
                LexiconEntry(
                    canonical=canonical,
                    aliases=aliases,
                    category=str(payload.get("category", "other")),
                    source=str(payload.get("source", "unknown")),
                )
            )
    return tuple(entries)


def load_meeting_lexicon(path: Path | None = None) -> tuple[LexiconEntry, ...]:
    lexicon_path = path or LEXICON_PATH
    try:
        modified_ns = lexicon_path.stat().st_mtime_ns
    except FileNotFoundError:
        return ()
    return _load_lexicon_cached(str(lexicon_path.resolve()), modified_ns)


@lru_cache(maxsize=4)
def _load_alias_index_cached(
    path_value: str,
    modified_ns: int,
) -> dict[str, tuple[tuple[LexiconEntry, str], ...]]:
    entries = _load_lexicon_cached(path_value, modified_ns)
    mutable: dict[str, list[tuple[LexiconEntry, str]]] = {}
    for entry in entries:
        for alias in entry.aliases:
            key = normalize_lookup(alias)
            if key:
                mutable.setdefault(key, []).append((entry, alias))
    return {key: tuple(values) for key, values in mutable.items()}


def load_alias_index(
    path: Path | None = None,
) -> dict[str, tuple[tuple[LexiconEntry, str], ...]]:
    lexicon_path = path or LEXICON_PATH
    try:
        modified_ns = lexicon_path.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    return _load_alias_index_cached(str(lexicon_path.resolve()), modified_ns)


@lru_cache(maxsize=4)
def _load_meeting_phrases_cached(path_value: str, modified_ns: int) -> tuple[MeetingPhrase, ...]:
    del modified_ns
    phrases: list[MeetingPhrase] = []
    with Path(path_value).open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            payload = json.loads(line)
            canonical = " ".join(str(payload.get("canonical") or "").split())
            if not canonical or not payload.get("recommended_for_context", True):
                continue
            matched_terms = tuple(
                dict.fromkeys(
                    " ".join(str(term).split())
                    for term in [
                        *(payload.get("matched_terms") or []),
                        *(payload.get("matched_meeting_terms") or []),
                    ]
                    if str(term).strip()
                )
            )
            if not matched_terms:
                continue
            phrases.append(
                MeetingPhrase(
                    canonical=canonical,
                    matched_terms=matched_terms,
                    direct_topics=tuple(str(topic) for topic in payload.get("direct_topics") or []),
                    score=float(payload.get("score") or 0.0),
                )
            )
    return tuple(phrases)


def load_meeting_phrases(path: Path | None = None) -> tuple[MeetingPhrase, ...]:
    phrase_path = path or MEETING_PHRASE_PATH
    try:
        modified_ns = phrase_path.stat().st_mtime_ns
    except FileNotFoundError:
        return ()
    return _load_meeting_phrases_cached(str(phrase_path.resolve()), modified_ns)


def _contains_normalized_term(text: str, term: str) -> bool:
    return f" {term} " in f" {text} "


def _normalize_surface(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _normalize_english_surface(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.casefold()).split())


def select_english_technical_terms(
    text: str,
    *,
    limit: int = MAX_ENGLISH_CONTEXT_TERMS,
) -> list[str]:
    """Lấy thuật ngữ Anh thực sự có trong probe; acronym đơn phải viết hoa."""
    if not text or limit <= 0:
        return []
    normalized = _normalize_english_surface(text)
    surface_tokens = [match.group(0) for match in _WORD_RE.finditer(text)]
    candidates: list[tuple[int, int, int, str]] = []
    for priority, canonical in enumerate(ENGLISH_TECHNICAL_TERMS):
        key = _normalize_english_surface(canonical)
        compact = re.sub(r"[^A-Za-z]", "", canonical)
        is_single_acronym = " " not in key and compact.isupper() and len(compact) <= 5
        if is_single_acronym:
            count = sum(token == compact for token in surface_tokens)
        else:
            count = f" {normalized} ".count(f" {key} ")
        if count:
            candidates.append((count, len(key.split()), -priority, canonical))
    candidates.sort(reverse=True)
    return [item[3] for item in candidates[:limit]]


def select_context_phrases(
    text: str,
    *,
    path: Path | None = None,
    limit: int = MAX_CONTEXT_PHRASES,
    filename: bool = True,
) -> list[str]:
    """Chọn tối đa hai cụm ViMD xuất hiện trong tiêu đề hoặc transcript probe."""
    source_text = Path(text).stem if filename else " ".join(_WORD_RE.findall(text))
    surface_title = _normalize_surface(source_text)
    # Tiêu đề có dấu phải so khớp có dấu để "số" không va chạm với "sở".
    normalize_context = _normalize_surface if surface_title != normalize_lookup(source_text) else normalize_lookup
    normalized_title = normalize_context(source_text)
    if not normalized_title or limit <= 0:
        return []

    if not filename:
        # Transcript probe cần phân loại ngành ổn định. Ưu tiên taxonomy rộng và đếm
        # số lần nhắc; corpus ViMD chỉ fallback vì các cụm dài, hiếm có thể đã được
        # model nhận đúng nhưng lại chiếm mất slot của ngành chính.
        domain_matches: list[tuple[int, int, str]] = []
        for priority, canonical in enumerate(DOMAIN_TITLE_TERMS):
            term = normalize_context(canonical)
            count = f" {normalized_title} ".count(f" {term} ")
            if count:
                domain_matches.append((count, -priority, canonical))
        if domain_matches:
            domain_matches.sort(reverse=True)
            return [item[2] for item in domain_matches[:limit]]

    title_tokens = set(normalized_title.split())
    candidates: list[tuple[int, int, int, float, MeetingPhrase, tuple[str, ...]]] = []
    for phrase in load_meeting_phrases(path):
        canonical_key = normalize_context(phrase.canonical)
        matching_terms = tuple(
            term
            for raw_term in phrase.matched_terms
            if (term := normalize_context(raw_term))
            and _contains_normalized_term(normalized_title, term)
        )
        exact = int(_contains_normalized_term(normalized_title, canonical_key))
        if not exact and not matching_terms:
            continue
        longest_trigger = max((len(term.split()) for term in matching_terms), default=0)
        overlap = len(title_tokens.intersection(canonical_key.split()))
        candidates.append(
            (exact, longest_trigger, overlap, phrase.score, phrase, matching_terms)
        )

    # Một số ngành hiếm không đủ tần suất để lọt corpus ViMD; vẫn giữ trigger
    # tiêu đề rõ ràng làm fallback, không suy đoán khi tiêu đề không chứa từ đó.
    corpus_exact_keys = {
        normalize_context(candidate[4].canonical)
        for candidate in candidates
        if candidate[0]
    }
    for canonical in DOMAIN_TITLE_TERMS:
        term = normalize_context(canonical)
        if term in corpus_exact_keys or not _contains_normalized_term(normalized_title, term):
            continue
        candidates.append(
            (
                1,
                len(term.split()),
                len(title_tokens.intersection(term.split())),
                -1.0,
                MeetingPhrase(canonical, (canonical,), (), -1.0),
                (term,),
            )
        )

    candidates.sort(key=lambda item: item[:4], reverse=True)
    output: list[str] = []
    used_triggers: set[str] = set()
    selected_keys: list[str] = []
    for _exact, _trigger_length, _overlap, _score, phrase, matching_terms in candidates:
        key = normalize_context(phrase.canonical)
        if any(key in selected or selected in key for selected in selected_keys):
            continue
        available_triggers = set(matching_terms) - used_triggers
        if matching_terms and not available_triggers:
            continue
        output.append(phrase.canonical)
        selected_keys.append(key)
        used_triggers.update(available_triggers)
        if len(output) >= limit:
            break
    return output


def _append_bounded(output: list[str], value: str, seen: set[str]) -> bool:
    term = " ".join(value.strip().split())
    key = normalize_lookup(term)
    if not term or not key or key in seen:
        return False
    extra = len(term) + (2 if output else 0)
    if (
        len(output) >= MAX_HOTWORDS
        or sum(len(item) for item in output) + 2 * max(0, len(output) - 1) + extra > MAX_HOTWORD_CHARS
    ):
        return False
    output.append(term)
    seen.add(key)
    return True


def _matched_display(
    entry: LexiconEntry,
    raw_query: str,
    matched_alias: str | None = None,
) -> str:
    """Giữ acronym người dùng nhập; còn tên không dấu thì trả về tên chuẩn có dấu."""
    compact = raw_query.replace(".", "").replace("-", "")
    if compact.isascii() and compact.isupper() and 2 <= len(compact) <= 12:
        return raw_query.strip()
    return matched_alias or entry.canonical


def _fuzzy_repeated_context_entities(
    context_text: str,
    alias_index: dict[str, tuple[tuple[LexiconEntry, str], ...]],
    *,
    limit: int = 2,
) -> list[str]:
    """Khôi phục tên nhiều từ bị probe nghe gần đúng và được nhắc ít nhất hai lần."""
    words = normalize_lookup(" ".join(_WORD_RE.findall(context_text))).split()
    observed_counts: dict[tuple[str, ...], int] = {}
    location_support: dict[tuple[str, ...], int] = {}
    location_cues = {
        "tinh", "thanh pho", "huyen", "xa", "phuong", "thi tran",
        "cao toc", "quoc lo", "san bay", "cang", "nut giao",
    }
    for size in range(2, 6):
        for start in range(0, len(words) - size + 1):
            phrase = tuple(words[start : start + size])
            observed_counts[phrase] = observed_counts.get(phrase, 0) + 1
            prefix = " ".join(words[max(0, start - 3) : start])
            if any(prefix.endswith(cue) for cue in location_cues):
                location_support[phrase] = location_support.get(phrase, 0) + 1

    allowed = {
        "administrative_province",
        "administrative_ward",
        "administrative_legacy_name",
    }
    generic_first_words = {"duong", "cau", "thanh", "tinh", "huyen", "xa", "phuong", "thi"}
    candidates: list[tuple[float, int, int, str]] = []
    for alias_key, matches in alias_index.items():
        expected = tuple(alias_key.split())
        if not 2 <= len(expected) <= 5:
            continue
        if expected[0] in generic_first_words:
            continue
        for observed, count in observed_counts.items():
            if (
                count < 2
                or location_support.get(observed, 0) < 1
                or len(observed) != len(expected)
                or observed[0] != expected[0]
            ):
                continue
            if " ".join(observed) in alias_index:
                # Tên đã đúng trong từ điển (Long Thành) không được sửa thành một
                # địa danh gần giống khác (Long Thuận/Long Khánh).
                continue
            if observed == expected:
                continue
            similarity = SequenceMatcher(None, " ".join(observed), alias_key).ratio()
            if similarity < 0.8:
                continue
            allowed_matches = [
                (entry, alias) for entry, alias in matches if entry.category in allowed
            ]
            if allowed_matches:
                display = min(
                    (alias for _entry, alias in allowed_matches),
                    key=lambda value: (value.isascii(), len(value)),
                )
                candidates.append((similarity, count, len(alias_key), display))

    candidates.sort(reverse=True)
    output: list[str] = []
    seen: set[str] = set()
    for _similarity, _count, _length, alias in candidates:
        key = normalize_lookup(alias)
        if key in seen or any(key in prior or prior in key for prior in seen):
            continue
        output.append(alias)
        seen.add(key)
        if len(output) >= limit:
            break
    return output


def resolve_meeting_hotwords(
    *,
    title: str = "",
    context_text: str = "",
    explicit: str | None = None,
    path: Path | None = None,
    phrase_path: Path | None = None,
) -> str | None:
    """Chuẩn hóa hotword và suy ra ngữ cảnh từ transcript probe hoặc tiêu đề.

    ``context_text`` (nội dung audio) được ưu tiên hơn tên file. Không đoán tên chỉ vì
    gần giống: mọi mục tự thêm phải xuất hiện trọn vẹn trong nguồn ngữ cảnh.
    """
    context_source = context_text or title
    context_is_filename = not bool(context_text)
    alias_index = load_alias_index(path)
    english_terms = select_english_technical_terms(context_source)
    context_phrases = select_context_phrases(
        context_source,
        path=phrase_path,
        limit=max(0, MAX_CONTEXT_PHRASES - len(english_terms)),
        filename=context_is_filename,
    )
    context_phrase_keys = [normalize_lookup(phrase) for phrase in context_phrases]

    output: list[str] = []
    seen: set[str] = set()

    for raw in _SPLIT_RE.split(explicit or ""):
        term = " ".join(raw.split())
        if not term:
            continue
        matches = alias_index.get(normalize_lookup(term), [])
        if matches:
            matched_entry, matched_alias = min(matches, key=lambda item: len(item[1]))
            resolved = _matched_display(matched_entry, term, matched_alias)
        else:
            resolved = term
        _append_bounded(output, resolved, seen)

    if context_text:
        for term in english_terms:
            _append_bounded(output, term, seen)
        for phrase in context_phrases:
            _append_bounded(output, phrase, seen)
        for entity in _fuzzy_repeated_context_entities(context_text, alias_index):
            _append_bounded(output, entity, seen)

    lookup_source = (
        Path(context_source).stem
        if context_is_filename
        else " ".join(_WORD_RE.findall(context_source))
    )
    normalized_title = normalize_lookup(lookup_source)
    if normalized_title and alias_index:
        candidates: list[tuple[int, int, LexiconEntry, str]] = []
        category_priority = {
            "organization": 5,
            "government_agency": 5,
            "university": 5,
            "brand": 5,
            "administrative_province": 4,
            "administrative_ward": 4,
            "administrative_legacy_name": 3,
        }
        title_tokens = normalized_title.split()
        candidate_keys = {
            " ".join(title_tokens[start:end])
            for start in range(len(title_tokens))
            for end in range(start + 1, min(len(title_tokens), start + 8) + 1)
        }
        for alias_key in candidate_keys:
            matches = alias_index.get(alias_key, ())
            for entry, alias in matches:
                # Một từ thông thường trong tiêu đề không dấu rất dễ trùng tên người
                # ("hop" -> Hợp, "tai" -> Tài). Tên người chỉ nhận từ input rõ ràng.
                if entry.category == "person_name":
                    continue
                if context_text and entry.category not in {
                    "organization",
                    "government_agency",
                    "university",
                    "brand",
                    "administrative_province",
                    "administrative_legacy_name",
                }:
                    continue
                if entry.category == "administrative_ward" and any(
                    alias_key != context_key
                    and _contains_normalized_term(context_key, alias_key)
                    for context_key in context_phrase_keys
                ):
                    continue
                candidates.append(
                    (
                        category_priority.get(entry.category, 1),
                        len(alias_key),
                        entry,
                        alias,
                    )
                )

        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        selected_entity_keys: list[str] = []
        for _priority, _length, entry, alias in candidates:
            alias_key = normalize_lookup(alias)
            if any(
                alias_key in selected or selected in alias_key
                for selected in selected_entity_keys
            ):
                continue
            _append_bounded(output, _matched_display(entry, alias, alias), seen)
            selected_entity_keys.append(alias_key)
            if len(output) >= MAX_HOTWORDS:
                break

    remaining = 0 if context_text else min(MAX_CONTEXT_PHRASES, MAX_HOTWORDS - len(output))
    if remaining > 0:
        for term in [*english_terms, *context_phrases]:
            if remaining <= 0:
                break
            if _append_bounded(output, term, seen):
                remaining -= 1

    # KHÔNG lấp ngân sách token còn thừa bằng từ vựng nền — đã thử và ĐO THẤY TỆ ĐI.
    #
    # Trần thật của Whisper là 223 token (~25 hotword) và hiện chỉ dùng ~39 token, nên
    # thoạt nhìn "còn thừa chỗ, lấp thêm cho phủ rộng" nghe rất hợp lý. Đo qua đường
    # production (`.tmp/verify_production.py`, 9 file): WER 7,00% -> 7,29%, tệ đi ở 6/9.
    #
    # Nguyên nhân: hotword là GỢI Ý CÓ TRỌNG SỐ, không phải từ điển tra cứu. Kiểm tra
    # thực tế cho thấy 11/12 từ vựng nền được bơm vào KHÔNG hề xuất hiện trong nội dung
    # cuộc họp — chúng chỉ làm loãng tín hiệu của vài hotword thật sự đúng.
    #
    # Module `meeting_hotword_core` vẫn giữ lại: phần đo trần token và bộ từ vựng theo
    # ngữ cảnh dùng được cho luồng NGƯỜI DÙNG TỰ CHỌN hotword trước cuộc họp — nơi từ
    # vựng được chọn vì thật sự liên quan, chứ không bơm tự động.

    return ", ".join(output) if output else None


def _normalized_words(value: str) -> tuple[str, ...]:
    return tuple(normalize_lookup(match.group(0)) for match in _WORD_RE.finditer(value))


def _acronym_forms(value: str) -> tuple[str, ...]:
    compact = value.replace(".", "").strip()
    if not compact.isalpha() or not compact.isascii() or not compact.isupper():
        return ()
    if not 2 <= len(compact) <= 12:
        return ()
    spoken = " ".join(_ACRONYM_READINGS.get(char, char.lower()) for char in compact)
    spelled = " ".join(compact.lower())
    return spoken, spelled


def _correction_targets(
    expected: str | None,
    path: Path | None,
) -> tuple[_CorrectionTarget, ...]:
    alias_index = load_alias_index(path)
    targets: list[_CorrectionTarget] = []
    seen: set[str] = set()
    for raw in _SPLIT_RE.split(expected or ""):
        display = " ".join(raw.split())
        key = normalize_lookup(display)
        if not display or not key or key in seen:
            continue
        seen.add(key)

        forms = [display, *_acronym_forms(display)]
        for entry, _matched_alias in alias_index.get(key, ()):
            forms.extend(entry.aliases)
        normalized_forms = tuple(
            dict.fromkeys(words for form in forms if (words := _normalized_words(form)))
        )
        targets.append(
            _CorrectionTarget(
                display=display,
                expected_words=_normalized_words(display),
                exact_forms=normalized_forms,
            )
        )
    return tuple(targets)


def correct_meeting_entities(
    text: str,
    expected: str | None,
    *,
    path: Path | None = None,
) -> str:
    """Correct names/acronyms only against this meeting's bounded hotword list.

    Exact aliases (for example ``vê e xê`` → ``VEC``) are always accepted.
    Fuzzy correction is limited to multi-word names with the same first word,
    which recovers ``Bến Lưng``/``Bến Nước`` without rewriting common one-word
    transcript content.
    """
    if not text or not expected:
        return text or ""
    targets = _correction_targets(expected, path)
    tokens = list(_WORD_RE.finditer(text))
    if not targets or not tokens:
        return text

    replacements: list[tuple[int, int, str]] = []
    token_index = 0
    while token_index < len(tokens):
        candidates: list[tuple[float, int, str]] = []
        for target in targets:
            for form in target.exact_forms:
                end_index = token_index + len(form)
                if end_index > len(tokens):
                    continue
                observed = tuple(
                    normalize_lookup(token.group(0))
                    for token in tokens[token_index:end_index]
                )
                if observed == form:
                    if (
                        len(form) == 1
                        and form == target.expected_words
                        and tokens[token_index].group(0).casefold()
                        != target.display.casefold()
                    ):
                        # Accent-insensitive lookup makes unrelated Vietnamese
                        # words collide ("đồng" and "Đông" both become "dong").
                        # A one-word name therefore needs an exact surface form.
                        continue
                    candidates.append((2.0, len(form), target.display))

            expected_words = target.expected_words
            end_index = token_index + len(expected_words)
            if len(expected_words) < 2 or end_index > len(tokens):
                continue
            observed = tuple(
                normalize_lookup(token.group(0))
                for token in tokens[token_index:end_index]
            )
            if observed[0] != expected_words[0]:
                continue
            similarity = SequenceMatcher(
                None,
                " ".join(observed),
                " ".join(expected_words),
            ).ratio()
            if similarity >= 0.8:
                candidates.append((similarity, len(expected_words), target.display))

        if not candidates:
            token_index += 1
            continue
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        best_score, length, display = candidates[0]
        tied_displays = {
            item[2]
            for item in candidates
            if item[0] == best_score and item[1] == length
        }
        if len(tied_displays) > 1:
            token_index += 1
            continue
        replacements.append(
            (
                tokens[token_index].start(),
                tokens[token_index + length - 1].end(),
                display,
            )
        )
        token_index += length

    corrected = text
    for start, end, replacement in reversed(replacements):
        corrected = corrected[:start] + replacement + corrected[end:]
    return corrected
