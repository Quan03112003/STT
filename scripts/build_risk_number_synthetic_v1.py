#!/usr/bin/env python3
"""Synthetic Vietnamese Number/Date corpus for the Risk Assessor.

WHY
---
Workshop is IT conversation and barely contains numbers: the Risk Assessor V1 accepted pool
holds 463 number_risk LOW, 7 MEDIUM and exactly 1 HIGH. A number-risk head cannot be trained
from that. The Government data holds the numbers but is a frozen benchmark that must not be
used as training data. So the number class is generated.

DESIGN RULES
------------
1. No bare pairs. Every sample is a full sentence in meeting / IT / government register,
   because "hai phẩy năm" -> "2,5" out of context teaches a lookup table, not a risk model.
2. Negatives are generated too. Roughly a third of samples already carry correct digits, so
   the model learns "a sentence containing a number" is not automatically HIGH risk. Without
   them the head degenerates to a number detector.
3. The RAW side imitates PhoWhisper, not a clean transcript: mostly unpunctuated, sporadic
   sentence-initial capitals, occasional filler and hesitation, occasional partially
   digitised numbers - all of which appear in the real Workshop `text_raw`.
4. Every spoken form is round-tripped through the production parser
   `src/services/vi_numerals.numeralize`. Where that parser commits to a value it must agree
   with the label, otherwise the sample is dropped. The parser deliberately refuses ambiguous
   readings ("năm" = 5 or "year"), and those refusals are counted, not silently accepted.
5. `need_curator` is NOT generated. There is no DeepSeek output for a sentence that was never
   spoken, and inventing a routing label would be fabricating the exact measurement V2 exists
   to make honestly. These samples train the four risk heads and `needs_correction` only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from vi_number_speech import UNITS, say_decimal, say_digits, say_int  # noqa: E402

from src.services.vi_numerals import numeralize  # noqa: E402

OUT = ROOT / "Finetune/curator_finetune/data/risk_number_synthetic_v1"

MONTHS = list(range(1, 13))
FILLERS = ["à", "ừ", "thì", "là", "cái", "mà", "đó", "nha", "ạ"]
# Tokens that belong to a number span, spoken or written. Repetition must avoid these.
_NUMBER_WORDS = set(UNITS) | {
    "mười", "mươi", "trăm", "nghìn", "ngàn", "triệu", "tỷ", "tỉ", "mốt", "lăm", "nhăm",
    "tư", "linh", "lẻ", "phẩy", "chấm", "rưỡi", "phần", "trăm", "giờ", "ngày", "tháng",
    "năm", "đến", "tới", "trên",
}


def _IN_NUMBER(tok: str) -> bool:
    return any(c.isdigit() for c in tok) or tok.strip(".,%").casefold() in _NUMBER_WORDS

HEDGES = ["khoảng", "tầm", "chừng", "cỡ", "độ", "xấp xỉ", "gần"]


# --------------------------------------------------------------------------- categories
# Each generator returns (spoken, written, category, number_risk, extra_tags).


def g_integer(r: random.Random):
    n = r.choice([r.randint(2, 99), r.randint(100, 999), r.randint(1000, 9999)])
    return say_int(n, r), str(n), "integer", "HIGH", []


def g_decimal(r: random.Random):
    whole = r.randint(0, 99)
    n_frac = r.choice([1, 1, 1, 2])
    frac = "".join(str(r.randint(0, 9)) for _ in range(n_frac))
    while frac.rstrip("0") == "":  # "63,0" is not a thing a speaker produces
        frac = "".join(str(r.randint(1, 9)) for _ in range(n_frac))
    return say_decimal(whole, frac, r), f"{whole},{frac}", "decimal", "HIGH", []


def g_percent(r: random.Random):
    if r.random() < 0.25:
        whole, frac = r.randint(0, 99), str(r.randint(1, 9))
        return (f"{say_decimal(whole, frac, r)} phần trăm", f"{whole},{frac}%",
                "percentage", "HIGH", [])
    n = r.randint(1, 100)
    return f"{say_int(n, r)} phần trăm", f"{n}%", "percentage", "HIGH", []


def g_date(r: random.Random):
    d, m = r.randint(1, 28), r.choice(MONTHS)
    return f"ngày {say_int(d, r)} tháng {say_int(m, r)}", f"ngày {d}/{m}", "date", "HIGH", []


def g_full_date(r: random.Random):
    d, m, y = r.randint(1, 28), r.choice(MONTHS), r.randint(2015, 2030)
    return (f"ngày {say_int(d, r)} tháng {say_int(m, r)} năm {say_int(y, r)}",
            f"ngày {d}/{m}/{y}", "full_date", "HIGH", [])


def g_time(r: random.Random):
    h, mi = r.randint(0, 23), r.choice([0, 5, 10, 15, 20, 30, 40, 45, 50])
    if mi == 0:
        return f"{say_int(h, r)} giờ", f"{h} giờ", "time", "HIGH", []
    if mi == 30 and r.random() < 0.5:
        return f"{say_int(h, r)} giờ rưỡi", f"{h} giờ rưỡi", "time", "HIGH", ["ambiguous_ruoi"]
    return f"{say_int(h, r)} giờ {say_int(mi, r)}", f"{h}:{mi:02d}", "time", "HIGH", []


DURATION_UNITS = {
    # A cache hit is measured in seconds, a contract in months. Binding the unit to the
    # template's kind is what keeps "lần sau chỉ mất 6,4 tháng" out of the corpus.
    "duration_short": [("tiếng", 2, 12), ("phút", 2, 90), ("giây", 2, 59)],
    "duration_long": [("ngày", 2, 30), ("tuần", 2, 8), ("tháng", 2, 18)],
}


def g_duration_short(r: random.Random):
    return _duration(r, "duration_short")


def g_duration_long(r: random.Random):
    return _duration(r, "duration_long")


def _duration(r: random.Random, kind_hint: str):
    # Range per unit, so the corpus never says "61 tuần" for a transcription job.
    word, lo, hi = r.choice(DURATION_UNITS[kind_hint])
    if r.random() < 0.2:
        n = r.randint(1, min(9, hi))
        return (f"{say_int(n, r)} {word} rưỡi", f"{n} {word} rưỡi", "duration", "HIGH",
                ["ambiguous_ruoi"])
    if r.random() < 0.3:
        whole, frac = r.randint(lo, hi), str(r.randint(1, 9))
        return (f"{say_decimal(whole, frac, r)} {word}", f"{whole},{frac} {word}",
                "duration", "HIGH", [])
    n = r.randint(lo, hi)
    return f"{say_int(n, r)} {word}", f"{n} {word}", "duration", "HIGH", []


def g_money(r: random.Random):
    scale, sw = r.choice([(10 ** 3, "nghìn"), (10 ** 6, "triệu"), (10 ** 9, "tỷ")])
    n = r.randint(1, 999) * scale
    if scale == 10 ** 6 and r.random() < 0.4:
        n += r.randint(1, 9) * 10 ** 5
    return say_int(n, r) + " đồng", f"{n:,} đồng".replace(",", "."), "money", "HIGH", []


def g_large(r: random.Random):
    n = r.choice([r.randint(10, 999) * 1000, r.randint(1, 99) * 10 ** 6])
    return say_int(n, r), f"{n:,}".replace(",", "."), "large_number", "HIGH", []


def g_version(r: random.Random):
    major, minor = r.randint(1, 9), r.randint(0, 15)
    s = f"{major}.{minor}"
    lead = r.choice(["phiên bản", "bản", "version"])
    return f"{lead} {say_digits(s, r)}", f"{lead} {s}", "version", "HIGH", []


def g_model_name(r: random.Random):
    name, num = r.choice([
        ("GPT", "5"), ("GPT", "4"), ("Qwen", "2.5"), ("Qwen", "3"), ("Llama", "3.1"),
        ("Python", "3.13"), ("Node", "20"), ("CUDA", "12.4"), ("Claude", "4.5"),
        ("PostgreSQL", "16"), ("Redis", "7"), ("Whisper", "3"),
    ])
    spoken = say_digits(num, r) if ("." in num) else say_int(int(num), r)
    return f"{name.lower()} {spoken}", f"{name} {num}", "model_name", "HIGH", []


MEASURE_UNITS = {
    "size_data": [("gigabyte", 2, 128), ("megabyte", 2, 512), ("core", 2, 32)],
    "size_freq": [("kilohertz", 8, 48)],
    "size_distance": [("kilômét", 2, 100), ("mét", 2, 500)],
}


def g_size_data(r: random.Random):
    return _measurement(r, "size_data")


def g_size_freq(r: random.Random):
    return _measurement(r, "size_freq")


def g_size_distance(r: random.Random):
    return _measurement(r, "size_distance")


def _measurement(r: random.Random, kind_hint: str):
    unit, lo, hi = r.choice(MEASURE_UNITS[kind_hint])
    n = r.randint(lo, hi)
    if r.random() < 0.3:
        whole, frac = r.randint(lo, hi), str(r.randint(1, 9))
        return (f"{say_decimal(whole, frac, r)} {unit}", f"{whole},{frac} {unit}",
                "measurement", "HIGH", [])
    return f"{say_int(n, r)} {unit}", f"{n} {unit}", "measurement", "HIGH", []


def g_ordinal(r: random.Random):
    n = r.randint(1, 30)
    lead = r.choice(["thứ", "lần thứ", "đợt", "vòng"])
    return f"{lead} {say_int(n, r)}", f"{lead} {n}", "ordinal", "MEDIUM", []


def g_government(r: random.Random):
    kind = r.choice(["điều", "khoản", "chương", "mục", "quý", "nghị quyết số",
                     "quyết định số", "thông tư số", "nghị định số"])
    n = r.randint(1, 200) if "số" in kind else r.randint(1, 40)
    if "số" in kind and r.random() < 0.5:
        y = r.randint(2015, 2030)
        return (f"{kind} {say_int(n, r)} trên {say_int(y, r)}", f"{kind} {n}/{y}",
                "government", "HIGH", [])
    return f"{kind} {say_int(n, r)}", f"{kind} {n}", "government", "HIGH", []


def g_year(r: random.Random):
    y = r.randint(2015, 2030)
    return f"năm {say_int(y, r)}", f"năm {y}", "year", "HIGH", ["ambiguous_nam"]


def g_year_range(r: random.Random):
    a = r.randint(2015, 2026)
    b = a + r.choice([1, 2, 3, 4, 5])
    joiner = r.choice(["đến", "tới"])
    return (f"giai đoạn {say_int(a, r)} {joiner} {say_int(b, r)}", f"giai đoạn {a}-{b}",
            "year_range", "HIGH", ["ambiguous_nam"])


# (generator, weight, KIND). KIND is what the number MEANS, and a template only accepts
# slots of a kind it makes sense for. Without this the generator happily produces
# "Thời gian xử lý hiện tại là năm 2027" or "Dung lượng file khoảng ngày 11/9" - fluent
# Vietnamese that no human would ever say, which is exactly the fake data to avoid.
GENERATORS: list[tuple[Callable, float, str]] = [
    (g_integer, 1.0, "count"), (g_decimal, 1.0, "ratio"), (g_percent, 1.1, "percent"),
    (g_date, 1.0, "date"), (g_full_date, 0.9, "date"), (g_time, 1.0, "time"),
    (g_duration_short, 0.7, "duration_short"), (g_duration_long, 0.6, "duration_long"), (g_money, 1.0, "money"), (g_large, 0.8, "bignum"),
    (g_version, 0.9, "version"), (g_model_name, 1.0, "version"),
    (g_size_data, 0.6, "size_data"), (g_size_freq, 0.3, "size_freq"),
    (g_size_distance, 0.4, "size_distance"), (g_ordinal, 0.7, "ordinal"),
    (g_government, 1.1, "legal"), (g_year, 0.9, "year"), (g_year_range, 0.6, "period"),
]

# --------------------------------------------------------------------------- sentences
# {N} is the number slot, {H} an optional hedge. Every template declares the KINDS of number
# it accepts, so a duration never lands in a "starts at" slot and a date never lands in a
# "file size" slot.
TEMPLATES: list[tuple[str, str, tuple[str, ...]]] = [
    # --- counts -----------------------------------------------------------------
    ("Sprint này mình còn {N} công việc chưa đóng.", "meeting", ("count",)),
    ("Nhóm mình có {N} thành viên tham gia buổi này.", "meeting", ("count",)),
    ("Tổng cộng có {N} lỗi cần xử lý trước khi release.", "meeting", ("count",)),
    ("Mình đã review {N} pull request trong tuần này.", "technical", ("count",)),
    ("Số lượng người dùng hoạt động tăng lên {N}.", "meeting", ("count",)),
    ("Chúng tôi đã tiếp nhận {N} kiến nghị của cử tri.", "government", ("count",)),
    ("Hệ thống đang chịu được {N} request mỗi giây.", "technical", ("count",)),
    ("Hàng chờ hiện còn {N} job chưa chạy.", "technical", ("count",)),
    ("Có {N} đơn vị đã gửi báo cáo về bộ.", "government", ("count",)),
    # --- durations --------------------------------------------------------------
    ("Thời gian xử lý hiện tại là {N}.", "technical", ("duration_short",)),
    ("Em ước tính phần này mất {N} là xong.", "meeting", ("duration_short", "duration_long")),
    ("Task đó em làm hết {N} rồi mới chạy được.", "meeting", ("duration_short", "duration_long")),
    ("Job transcribe file đó mất {N} mới xong.", "technical", ("duration_short",)),
    ("Mình cache lại nên lần sau chỉ mất {N}.", "technical", ("duration_short",)),
    ("Độ trễ trung bình đo được là {N}.", "technical", ("duration_short",)),
    ("Đơn hàng của chị dự kiến giao trong {N}.", "support", ("duration_long",)),
    ("Hạn bảo hành còn {N} nữa là hết.", "support", ("duration_long",)),
    ("Anh cho em xin thêm {N} để hoàn thiện phần báo cáo.", "meeting", ("duration_long",)),
    ("Đề nghị các bộ ngành hoàn thành trong {N}.", "government", ("duration_long",)),
    # --- clock time -------------------------------------------------------------
    ("Cuộc họp bắt đầu lúc {N} nhé mọi người.", "meeting", ("time",)),
    ("Em gọi lại cho anh lúc {N} nha.", "support", ("time",)),
    ("Ca trực của em bắt đầu từ {N}.", "support", ("time",)),
    ("Phòng họp trống từ {N} trở đi.", "support", ("time",)),
    ("Phiên làm việc buổi chiều khai mạc lúc {N}.", "government", ("time",)),
    ("Hệ thống bảo trì từ {N} đêm nay.", "technical", ("time",)),
    # --- calendar dates ---------------------------------------------------------
    ("Deadline là {N}, mình phải chốt trước hôm đó.", "meeting", ("date",)),
    ("Buổi demo dời sang {N} được không anh.", "meeting", ("date",)),
    ("Kỳ họp sẽ khai mạc vào {N}.", "government", ("date",)),
    ("Hợp đồng có hiệu lực từ {N}.", "government", ("date",)),
    ("Bản vá được phát hành {N}.", "technical", ("date",)),
    ("Lịch hẹn của chị là {N} nhé.", "support", ("date",)),
    # --- percentages ------------------------------------------------------------
    ("Tỷ lệ hoàn thành đang {H} {N}.", "meeting", ("percent",)),
    ("Tỷ lệ lỗi từ giảm còn {N} sau khi fine-tune.", "technical", ("percent",)),
    ("Tỷ lệ giải ngân hiện mới đạt {N}.", "government", ("percent",)),
    ("Báo cáo nêu rõ chỉ tiêu đạt {N} so với kế hoạch.", "government", ("percent",)),
    ("Độ chính xác của model đang ở mức {N}.", "technical", ("percent",)),
    ("Mức tăng trưởng năm nay {H} {N}.", "meeting", ("percent",)),
    # --- money ------------------------------------------------------------------
    ("Chi phí dự kiến {H} {N} cho cả giai đoạn.", "meeting", ("money",)),
    ("Doanh thu quý vừa rồi đạt {N}.", "meeting", ("money",)),
    ("Tổng vốn đầu tư cho dự án là {N}.", "government", ("money",)),
    ("Anh chuyển khoản {N} rồi gửi em ảnh chụp màn hình.", "support", ("money",)),
    ("Ngân sách còn lại {H} {N}.", "government", ("money",)),
    ("Hoá đơn tháng này của chị là {N}.", "support", ("money",)),
    # --- sizes and measurements -------------------------------------------------
    ("Máy chủ này có {N} nên chạy song song thoải mái.", "technical", ("size_data",)),
    ("Dung lượng file ghi âm khoảng {N}.", "technical", ("size_data",)),
    ("Audio đầu vào phải resample về {N} thì model mới nhận.", "technical", ("size_freq",)),
    ("Model chạy trên máy {N} RAM là đủ.", "technical", ("size_data",)),
    ("Quãng đường di chuyển {H} {N}.", "support", ("size_distance",)),
    # --- versions and model names ------------------------------------------------
    ("Mình đang dùng {N} cho môi trường production.", "technical", ("version",)),
    ("Bản build mới nhất là {N}, anh cập nhật giúp em.", "technical", ("version",)),
    ("Team mình vừa nâng cấp lên {N}.", "technical", ("version",)),
    ("Lỗi này chỉ xuất hiện từ {N} trở đi.", "technical", ("version",)),
    ("Anh cài giúp em {N} trên máy chủ nhé.", "support", ("version",)),
    # --- legal references --------------------------------------------------------
    ("Kính thưa Quốc hội, nội dung này được quy định tại {N}.", "government", ("legal",)),
    ("Theo {N}, các đơn vị phải hoàn thành trước cuối năm.", "government", ("legal",)),
    ("Nội dung sửa đổi nằm ở {N} của dự thảo luật.", "government", ("legal",)),
    ("Đề nghị đại biểu xem lại {N} trong tài liệu.", "government", ("legal",)),
    ("Căn cứ {N}, chúng tôi đã triển khai thực hiện.", "government", ("legal",)),
    # --- ordinals ----------------------------------------------------------------
    ("Phiên họp {N} sẽ diễn ra vào tuần sau.", "government", ("ordinal",)),
    ("Đây là {N} mình thử lại rồi mà vẫn lỗi.", "technical", ("ordinal",)),
    ("Sang {N} mình sẽ chốt phương án cuối.", "meeting", ("ordinal",)),
    # --- years and periods --------------------------------------------------------
    ("Kế hoạch được thực hiện trong {N}.", "government", ("year", "period")),
    ("Chỉ tiêu này áp dụng cho {N}.", "government", ("year", "period")),
    ("Dự án khởi động từ {N} đến giờ.", "meeting", ("year",)),
    ("Nghiên cứu này công bố {N}.", "technical", ("year",)),
    ("Lộ trình chuyển đổi số của tỉnh là {N}.", "government", ("period",)),
    # --- large magnitudes ----------------------------------------------------------
    ("Số lượng người dùng hoạt động đã lên tới {N}.", "meeting", ("bignum",)),
    ("Hệ thống đã xử lý {N} bản ghi trong tháng.", "technical", ("bignum",)),
    ("Cả nước có {N} hồ sơ được tiếp nhận trực tuyến.", "government", ("bignum",)),
    ("Chỉ tiêu đặt ra là {N} lượt truy cập mỗi tháng.", "meeting", ("bignum",)),
    # --- bare ratios ---------------------------------------------------------------
    ("Hệ số quy đổi là {N}.", "technical", ("ratio",)),
    ("Điểm đánh giá trung bình đạt {N}.", "meeting", ("ratio",)),
    ("Chỉ số này đang dừng ở {N}.", "government", ("ratio",)),
]

TEMPLATE_INDEX: dict[str, int] = {t[0]: i for i, t in enumerate(TEMPLATES)}

BY_KIND: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {}
for _t in TEMPLATES:
    for _k in _t[2]:
        BY_KIND.setdefault(_k, []).append(_t)

# --------------------------------------------------------------------------- RAW styling


def rawify(sentence: str, r: random.Random) -> str:
    """Turn a clean GOLD sentence into something PhoWhisper would plausibly have emitted.

    Modelled on the real Workshop `text_raw`: mostly no terminal punctuation, commas usually
    absent, first letter often but not always capitalised, occasional filler and repetition.
    """
    t = sentence
    if r.random() < 0.85:
        t = t.replace(",", "")
    if r.random() < 0.80:
        t = t.rstrip(".!?")
    if r.random() < 0.30:  # PhoWhisper lowercases sentence starts fairly often
        t = t[:1].lower() + t[1:]
    if r.random() < 0.25:
        t = f"{r.choice(FILLERS)} {t[:1].lower() + t[1:]}"
    if r.random() < 0.12:  # honest speech repetition, must NOT be treated as junk
        w = t.split()
        # Never duplicate a token inside the number: "hai hai phẩy bảy tháng" would corrupt
        # the very value the sample is labelled against.
        ok = [i for i in range(1, len(w) - 1) if not _IN_NUMBER(w[i])]
        if len(w) > 3 and ok:
            i = r.choice(ok)
            t = " ".join(w[:i] + [w[i]] + w[i:])
    return re.sub(r"\s+", " ", t).strip()


# Words `vi_numerals` deliberately refuses to read as digits. Their survival in the parser
# output is the documented "not proven" signal, not a failure.
AMBIGUOUS_WORDS = {"năm", "tư", "mốt", "lăm", "nhăm", "rưỡi", "linh", "lẻ", "tá", "mươi", "mười"}


def _groups(t: str) -> list[str]:
    return re.findall(r"\d+", t)


def _reconcilable(got: list[str], want: list[str]) -> bool:
    """Can the parser's number groups be reassembled into the intended ones?

    `vi_numerals` is deliberately conservative and splits where it cannot prove a reading:
    "một trăm năm mươi bảy" comes back as ["100", "57"] rather than ["157"], because "năm"
    is ambiguous. That split is the parser working as designed, so a spoken form is accepted
    when consecutive parsed groups combine - by concatenation ("1","12" -> "112" for a
    version) or by sum ("100","57" -> 157) - into the intended value. This is the same
    reconciliation rule the production Curator guard uses to tell a legitimate numeral
    rewrite from an invented figure.
    """
    i = j = 0
    while i < len(want):
        if j >= len(got):
            return False
        target = want[i]
        for k in range(1, len(got) - j + 1):
            span = got[j:j + k]
            if "".join(span) == target:
                break
            if all(x.isdigit() for x in span) and str(sum(int(x) for x in span)) == target:
                break
        else:
            return False
        j += k
        i += 1
    return j == len(got)


def verify(spoken: str, written: str) -> str:
    """Round-trip the spoken form through the PRODUCTION parser as a safety net.

    Ground truth is the generator, which built both sides from the same integer; this check
    exists to catch generator bugs. Three outcomes:
      agree    - the parser reproduced the intended digits (exactly or after reconciliation)
      refused  - an ambiguous word survived unparsed; the parser declined to commit, which
                 is its documented behaviour and not an error
      conflict - the parser committed to a different value: the sample is dropped
    """
    got = numeralize(unicodedata.normalize("NFC", spoken))
    want = unicodedata.normalize("NFC", written)
    g, w = _groups(got), _groups(want)
    if not g:
        return "refused"
    if "".join(g) == "".join(w) or _reconcilable(g, w):
        return "agree"
    leftover = {t.casefold() for t in re.findall(r"\w+", got, re.UNICODE)}
    if AMBIGUOUS_WORDS & leftover:
        return "refused"
    return "conflict"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--target", type=int, default=8000)
    ap.add_argument("--negative-ratio", type=float, default=0.32,
                    help="fraction of samples where RAW already carries correct digits")
    ap.add_argument("--seed", type=int, default=20260828)
    a = ap.parse_args()

    r = random.Random(a.seed)
    gens = [g for g, _, _ in GENERATORS]
    weights = [w for _, w, _ in GENERATORS]
    kinds = {g: k for g, _, k in GENERATORS}
    missing = {k for k in kinds.values()} - set(BY_KIND)
    if missing:
        raise SystemExit(f'STOP: no template accepts number kinds {sorted(missing)}')
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    stats = Counter()
    guard = 0

    while len(rows) < a.target and guard < a.target * 60:
        guard += 1
        gen = r.choices(gens, weights=weights, k=1)[0]
        spoken, written, cat, num_risk, tags = gen(r)

        v = verify(spoken, written)
        stats[f"verify_{v}"] += 1
        if v == "conflict":
            continue

        tpl, register, _ = r.choice(BY_KIND[kinds[gen]])
        # Recorded so the train/dev split can hold whole TEMPLATES out. Splitting
        # synthetic rows at random would leak: the same sentence frame appears in
        # hundreds of samples, so dev would be testing memorised templates.
        template_id = TEMPLATE_INDEX[tpl]
        hedge = r.choice(HEDGES) if "{H}" in tpl else ""
        gold = tpl.replace("{H}", hedge).replace("{N}", written)
        gold = re.sub(r"\s+", " ", gold).strip()

        negative = r.random() < a.negative_ratio
        if negative:
            # RAW already carries the correct digits. Only punctuation/casing differ, so by
            # the V2 definition the content needs no correction at all.
            src = tpl.replace("{H}", hedge).replace("{N}", written)
        else:
            src = tpl.replace("{H}", hedge).replace("{N}", spoken)
        raw = rawify(re.sub(r"\s+", " ", src).strip(), r)

        key = hashlib.sha256((raw + "\x00" + gold).encode()).hexdigest()
        if key in seen:
            stats["dropped_duplicate"] += 1
            continue
        seen.add(key)

        rows.append({
            "sample_id": f"syn_{len(rows):06d}",
            "source": "synthetic_number_v1",
            "register": register,
            "number_category": cat,
            "number_kind": kinds[gen],
            "template_id": template_id,
            "text_raw": raw,
            "gold_text": gold,
            "deepseek_cleaned": None,
            "spoken_form": spoken,
            "written_form": written,
            "numeral_parser_check": v,
            "tags": tags + (["already_digitised"] if negative else []),
            "labels": {
                "asr_risk": "LOW",          # the words were heard correctly; only the
                                            # written form is wrong - that is number risk
                "technical_risk": "MEDIUM" if cat in ("model_name", "version") else "LOW",
                "number_risk": "LOW" if negative else num_risk,
                "abnormal_risk": "LOW",
                "needs_correction": "NO" if negative else "YES",
                "need_curator": None,       # never measured for synthetic text; see module docstring
            },
            "needs_correction_source": ("synthetic:digits_already_correct" if negative
                                        else "synthetic:spoken_numeral_requires_normalisation"),
            "need_curator_source": "not_applicable:synthetic_has_no_deepseek_output",
            "label_status": "ACCEPTED",
            "label_status_reasons": [],
            "gold_tier": "synthetic",
            "label_teacher": "deterministic_generator",
        })
        stats[f"cat_{cat}"] += 1
        stats["negative" if negative else "positive"] += 1
        stats[f"reg_{register}"] += 1

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "number_samples.jsonl").write_text(
        "".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in rows),
        encoding="utf-8")

    manifest = {
        "version": "risk_number_synthetic_v1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "seed": a.seed,
        "samples": len(rows),
        "target": a.target,
        "negative_ratio_requested": a.negative_ratio,
        "negative_ratio_actual": round(stats["negative"] / max(1, len(rows)), 4),
        "categories": {k[4:]: v for k, v in sorted(stats.items()) if k.startswith("cat_")},
        "registers": {k[4:]: v for k, v in sorted(stats.items()) if k.startswith("reg_")},
        "numeral_parser_roundtrip": {
            "agree": stats["verify_agree"], "refused_ambiguous": stats["verify_refused"],
            "conflict_dropped": stats["verify_conflict"],
            "note": "src/services/vi_numerals.numeralize deliberately refuses ambiguous "
                    "readings ('năm' = 5 or 'year'); a refusal is not an error. A conflict "
                    "means the generated spoken form disagreed with its own digit label and "
                    "the sample was dropped."},
        "duplicates_dropped": stats["dropped_duplicate"],
        "labels_present": ["asr_risk", "technical_risk", "number_risk", "abnormal_risk",
                           "needs_correction"],
        "labels_absent": ["need_curator"],
        "need_curator_absent_because":
            "There is no DeepSeek Curator output for a sentence nobody ever spoke. Inventing "
            "a routing label would fabricate the exact measurement Risk Assessor V2 exists to "
            "make honestly. These samples train the four risk heads and needs_correction only.",
        "not_from_any_benchmark": True,
        "government_frozen_benchmark_used": False,
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in manifest.items() if k != "sha256"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
