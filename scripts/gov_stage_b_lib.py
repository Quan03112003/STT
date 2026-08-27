"""Government GOLD Stage B - shared library.

Audio is the highest source of truth. Official Government text is a REFERENCE ONLY and
may be a prepared script rather than what was spoken. PhoWhisper RAW is not GOLD.

Nothing in this module writes an API key to disk or to a log.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
STAGE_A = GOV / "gold_stage_a"
STAGE_B = GOV / "gold_stage_b"

RUNNER_VERSION = "government_gold_stage_b_v1"
PROMPT_VERSION = "gov_stage_b_prompt_v1"
DEFAULT_MODEL = "gemini-3.5-flash"

# windowing for long Group-A segments (never upload a 15-minute file)
WIN_TARGET_S, WIN_MAX_S, WIN_MIN_S, WIN_SEARCH_S = 45.0, 75.0, 12.0, 12.0
# audio context padding around a requested span
CTX_PAD_S = 3.0
# batching
BATCH_MAX_SEGMENTS, BATCH_MAX_AUDIO_S = 8, 170.0


# --------------------------------------------------------------------- io helpers
def jl(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            # tolerate a torn final line from an interrupted write
            continue
    return out


def append_jsonl(path: Path, records: list[dict]) -> None:
    """Append complete records only, then flush+fsync so a crash cannot tear a line."""
    if not records:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    with open(path, "a", encoding="utf-8") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())


def write_json_atomic(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


# --------------------------------------------------------------------- text utils
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def norm(t: str) -> str:
    t = unicodedata.normalize("NFC", (t or "")).casefold()
    return re.sub(r"\s+", " ", _PUNCT.sub(" ", t)).strip()


def sim(a: str, b: str) -> float:
    ta, tb = norm(a).split(), norm(b).split()
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    return round(difflib.SequenceMatcher(a=ta, b=tb, autojunk=False).ratio(), 4)


# --------------------------------------------------------------------- risk flags
DOC_CODE = re.compile(r"\b\d+\s*/\s*[A-ZĐ][\w\-]*(?:\s*-\s*[A-ZĐ]+)?\b")
ORG = ["ủy ban nhân dân", "hội đồng nhân dân", "ủy ban thường vụ quốc hội", "chính phủ",
       "quốc hội", "bộ chính trị", "ban chấp hành trung ương", "mặt trận tổ quốc",
       "kiểm toán nhà nước", "tòa án nhân dân", "viện kiểm sát nhân dân"]
TITLE = ["chủ tịch quốc hội", "thủ tướng", "phó thủ tướng", "tổng bí thư", "bộ trưởng",
         "chủ tịch nước", "phó chủ tịch quốc hội", "chánh án", "viện trưởng"]
DOC_TYPE = ["nghị định", "nghị quyết", "thông tư", "quyết định", "công văn", "tờ trình",
            "chỉ thị", "luật", "pháp lệnh"]
GOV_IT = ["chuyển đổi số", "kinh tế số", "xã hội số", "công dân số", "chính phủ điện tử",
          "chính phủ số", "dữ liệu quốc gia", "an ninh mạng", "không gian mạng",
          "công nghệ thông tin", "trí tuệ nhân tạo"]
MONEY = ["tỷ đồng", "triệu đồng", "nghìn tỷ", "tỷ usd", "ngân sách"]
DATE_W = ["ngày", "tháng", "năm"]


def change_flags(before: str, after: str) -> list[str]:
    """Flag high-risk Government fields that CHANGED between two texts."""
    nb, na = norm(before), norm(after)
    flags: list[str] = []
    if set(DOC_CODE.findall(before or "")) != set(DOC_CODE.findall(after or "")):
        flags.append("DOCUMENT_CODE")
    if set(re.findall(r"\d[\d.,]*", before or "")) != set(re.findall(r"\d[\d.,]*", after or "")):
        flags.append("NUMBER")
    if (before or "").count("%") != (after or "").count("%"):
        flags.append("PERCENT")
    for kws, tag in ((ORG, "ORGANIZATION"), (TITLE, "TITLE_ROLE"), (DOC_TYPE, "DOCUMENT_TYPE"),
                     (GOV_IT, "GOV_IT_TERM"), (MONEY, "MONEY_BUDGET"), (DATE_W, "DATE")):
        for k in kws:
            if nb.count(k) != na.count(k):
                flags.append(tag)
                break
    return sorted(set(flags))


def name_change_flags(before: str, after: str) -> list[str]:
    """Flag a genuine person/place NAME introduced or altered by Gemini.

    PhoWhisper RAW is entirely lowercase, so a capitalisation-based detector would fire on
    every record and carry no information. Instead: take each capitalised token in the
    Gemini output and check whether it exists in the reference CASE-INSENSITIVELY. Only a
    token that is genuinely absent counts - e.g. RAW "nguyễn hồng duyên" -> Gemini
    "Nguyễn Hồng Diên" flags on "Diên", while pure casing restoration does not flag.
    """
    CAPTOK = re.compile(r"\b[A-ZĐÂÊÔƠƯĂÁÀẢÃẠÉÈẺẼẸÍÌỈĨỊÓÒỎÕỌÚÙỦŨỤÝỲỶỸỴ]"
                        r"[\wàáảãạăâđèéẻẽẹêìíỉĩịòóỏõọôơùúủũụưỳýỷỹỵ]+")
    ref = set(norm(before).split())
    intro = [t for t in CAPTOK.findall(after or "") if norm(t) and norm(t) not in ref]
    return ["PERSON_NAME_OR_LOCATION"] if intro else []


# --------------------------------------------------------------------- audio pauses
def pause_mask(path: Path) -> tuple[Any, int, float]:
    """Per-10 ms boolean: True where below the speech threshold."""
    import numpy as np
    import soundfile as sf
    x, sr = sf.read(str(path), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    W, H = int(0.025 * sr), int(0.010 * sr)
    n = 1 + (len(x) - W) // H
    idx = np.arange(W)[None, :] + H * np.arange(n)[:, None]
    e = 20 * np.log10(np.sqrt(((x[idx] * np.hanning(W)) ** 2).mean(1)) + 1e-12)
    thr = max(np.percentile(e, 10) + 12, np.percentile(e, 95) - 30)
    return (e <= thr), sr, len(x) / sr


def window_long_segment(audio: Path, dur_s: float) -> list[tuple[float, float]]:
    """Split a long segment into ~45 s windows cut at real silence."""
    import numpy as np
    if dur_s <= WIN_MAX_S:
        return [(0.0, dur_s)]
    quiet, _sr, _d = pause_mask(audio)
    H = 0.010
    cuts, t = [], 0.0
    while dur_s - t > WIN_MAX_S:
        target = t + WIN_TARGET_S
        lo, hi = max(t + WIN_MIN_S, target - WIN_SEARCH_S), min(dur_s, target + WIN_SEARCH_S)
        i0, i1 = int(lo / H), min(int(hi / H), len(quiet) - 1)
        best, best_run = None, 0
        i = i0
        while i <= i1:
            if quiet[i]:
                j = i
                while j <= i1 and quiet[j]:
                    j += 1
                if (j - i) > best_run:
                    best_run, best = (j - i), (i + j) / 2 * H
                i = j
            else:
                i += 1
        cut = best if best is not None else target
        cuts.append(round(cut, 2))
        t = cut
    bounds = [0.0] + cuts + [round(dur_s, 3)]
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]


# --------------------------------------------------------------------- job model
@dataclass
class Job:
    sample_id: str
    group: str                    # A_needs_audio_gold | B_review_required | C_auto_accept_audit
    source_event_id: str
    dataset_split: str
    audio_file: str               # path relative to repo root
    local_start_ms: int           # offset INSIDE audio_file
    local_end_ms: int
    stage_a_start_ms: int | None  # untouched Stage-A/RAW timestamps
    stage_a_end_ms: int | None
    text_raw: str
    official_text_candidate: str | None = None
    stage_a_risk_flags: list[str] = field(default_factory=list)
    speech_style: str | None = None
    transcript_class: str | None = None
    speaker: str | None = None
    gov_it_overlap: bool = False
    window_of: str | None = None
    window_index: int | None = None
    source_url: str | None = None
    official_source_url: str | None = None

    @property
    def duration_s(self) -> float:
        return (self.local_end_ms - self.local_start_ms) / 1000.0

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------- job building
def _raw_index() -> dict[str, dict]:
    return {r["segment_id"]: r for r in jl(GOV / "phowhisper_raw_v2/raw_segments.jsonl")}


def build_jobs(audit_fraction: float = 0.08, audit_min: int = 20, seed: int = 42) -> list[Job]:
    """Group A (needs audio gold, windowed), Group B (review), Group C (deterministic audit)."""
    import random
    raw = _raw_index()
    jobs: list[Job] = []

    # ---- Group A: no defensible official GOLD -> transcribe from audio
    for r in jl(STAGE_A / "needs_audio_gold.jsonl"):
        seg = raw[r["sample_id"]]
        audio = REPO_ROOT / seg["audio_path"]
        wins = window_long_segment(audio, seg["duration_seconds"])
        multi = len(wins) > 1
        words = seg["words"]
        for wi, (a, b) in enumerate(wins):
            # RAW slice for this window (word timings are LOCAL to the audio file)
            txt = " ".join(w["t"] for w in words if w["s"] >= a - 0.01 and w["e"] <= b + 0.01).strip()
            sid = f"{r['sample_id']}::w{wi:03d}" if multi else r["sample_id"]
            jobs.append(Job(
                sample_id=sid, group="A_needs_audio_gold",
                source_event_id=r["source_event_id"], dataset_split=r["dataset_split"],
                audio_file=seg["audio_path"],
                local_start_ms=int(round(a * 1000)), local_end_ms=int(round(b * 1000)),
                stage_a_start_ms=r["start_ms"], stage_a_end_ms=r["end_ms"],
                text_raw=txt or seg["text_raw"],
                speech_style=r["speech_style"], transcript_class=r["transcript_class"],
                speaker=r.get("speaker"), gov_it_overlap=bool(r.get("gov_it_overlap")),
                window_of=r["sample_id"] if multi else None,
                window_index=wi if multi else None,
                source_url=r.get("source_url"),
            ))

    # ---- Group B: review queue. Stage-A timestamps live in the concatenated-event
    # timeline; map them back into the part file they actually belong to.
    for r in jl(STAGE_A / "review_queue.jsonl"):
        seg = raw[r["audio_id"]]
        off = seg["selected_audio_start_ms"]
        jobs.append(Job(
            sample_id=r["sample_id"], group="B_review_required",
            source_event_id=r["source_event_id"], dataset_split=r["dataset_split"],
            audio_file=seg["audio_path"],
            local_start_ms=int(r["start_ms"] - off), local_end_ms=int(r["end_ms"] - off),
            stage_a_start_ms=r["start_ms"], stage_a_end_ms=r["end_ms"],
            text_raw=r["text_raw"], official_text_candidate=r["official_text_candidate"],
            stage_a_risk_flags=r.get("risk_flags") or [],
            speech_style=r["speech_style"], transcript_class=r["transcript_class"],
            speaker=r.get("speaker"), gov_it_overlap=bool(r.get("gov_it_overlap")),
            source_url=r.get("source_url"), official_source_url=r.get("official_source_url"),
        ))

    # ---- Group C: deterministic stratified audit of Stage-A AUTO_ACCEPT
    cands = jl(STAGE_A / "candidate_pairs.jsonl")
    strata: dict[tuple, list[dict]] = {}
    for c in cands:
        strata.setdefault((c["dataset_split"], c["source_event_id"]), []).append(c)
    n_target = max(audit_min, int(round(len(cands) * audit_fraction)))
    rng = random.Random(seed)
    picked: list[dict] = []
    keys = sorted(strata)
    # one from every (split, event) stratum first, then round-robin until the target
    for k in keys:
        b = sorted(strata[k], key=lambda x: x["sample_id"])
        rng.shuffle(b)
        picked.append(b.pop(0))
        strata[k] = b
    ri = 0
    while len(picked) < n_target and any(strata[k] for k in keys):
        k = keys[ri % len(keys)]
        if strata[k]:
            picked.append(strata[k].pop(0))
        ri += 1
    picked.sort(key=lambda x: x["sample_id"])
    for c in picked:
        seg = raw[c["audio_id"]]
        off = seg["selected_audio_start_ms"]
        jobs.append(Job(
            sample_id=c["sample_id"], group="C_auto_accept_audit",
            source_event_id=c["source_event_id"], dataset_split=c["dataset_split"],
            audio_file=seg["audio_path"],
            local_start_ms=int(c["start_ms"] - off), local_end_ms=int(c["end_ms"] - off),
            stage_a_start_ms=c["start_ms"], stage_a_end_ms=c["end_ms"],
            text_raw=c["text_raw"], official_text_candidate=c["official_text_candidate"],
            stage_a_risk_flags=c.get("risk_flags") or [],
            speech_style=c["speech_style"], transcript_class=c["transcript_class"],
            speaker=c.get("speaker"), gov_it_overlap=bool(c.get("gov_it_overlap")),
            source_url=c.get("source_url"), official_source_url=c.get("official_source_url"),
        ))
    return jobs


def batch_jobs(jobs: list[Job]) -> list[list[Job]]:
    """Group temporally contiguous jobs from the same audio file into one request.

    Never crosses source_event_id, audio file, group, or a large temporal gap. Because
    every clip is cut from audio_selected_v2 (already narration-free), no batch can
    reintroduce removed reporter narration.
    """
    key = lambda j: (j.group, j.source_event_id, j.audio_file)
    buckets: dict[tuple, list[Job]] = {}
    for j in jobs:
        buckets.setdefault(key(j), []).append(j)
    out: list[list[Job]] = []
    for k in sorted(buckets):
        seq = sorted(buckets[k], key=lambda j: j.local_start_ms)
        cur: list[Job] = []
        for j in seq:
            if cur:
                gap = (j.local_start_ms - cur[-1].local_end_ms) / 1000.0
                span = (j.local_end_ms - cur[0].local_start_ms) / 1000.0
                if (len(cur) >= BATCH_MAX_SEGMENTS or gap > 20.0 or span > BATCH_MAX_AUDIO_S):
                    out.append(cur)
                    cur = []
            cur.append(j)
        if cur:
            out.append(cur)
    return out


def batch_id(batch: list[Job]) -> str:
    import hashlib
    h = hashlib.sha256("|".join(j.sample_id for j in batch).encode()).hexdigest()[:12]
    return f"{batch[0].group[0]}-{batch[0].source_event_id[:12]}-{h}"


def batch_audio_span(batch: list[Job]) -> tuple[float, float]:
    """Clip window with modest context padding, clamped to the file."""
    import soundfile as sf
    f = REPO_ROOT / batch[0].audio_file
    dur = sf.info(str(f)).duration
    lo = max(0.0, batch[0].local_start_ms / 1000.0 - CTX_PAD_S)
    hi = min(dur, batch[-1].local_end_ms / 1000.0 + CTX_PAD_S)
    return round(lo, 3), round(hi, 3)


# --------------------------------------------------------------------- prompt
SYSTEM_PROMPT = """Bạn là chuyên gia thẩm định bản ghi ASR tiếng Việt cho lĩnh vực Nhà nước/Chính phủ.

Bạn được cung cấp ÂM THANH THẬT và một số metadata.

ÂM THANH LÀ NGUỒN SỰ THẬT CAO NHẤT.

Nhiệm vụ: trả lại CHÍNH XÁC những gì đã được NÓI trong từng đoạn được yêu cầu.

BẮT BUỘC:
- Nghe âm thanh và ghi lại đúng lời nói thực tế.
- Sửa lỗi nhận dạng của PhoWhisper, lỗi từ vựng tiếng Việt, viết hoa, dấu câu.
- Ghi đúng tên tổ chức, chức danh, tên riêng, thuật ngữ pháp lý.
- Ghi đúng số, năm, ngày tháng, phần trăm, số tiền/ngân sách KHI nghe được rõ.
- Ghi đúng thuật ngữ Chính phủ số / CNTT, kể cả từ tiếng Anh phát âm theo kiểu Việt.
- Giữ nguyên lời nói tự nhiên, kể cả lặp từ, ngập ngừng, nói lại.

NGHIÊM CẤM:
- Tóm tắt, diễn giải lại, làm văn hay hơn.
- Xoá các đoạn lặp có thật trong lời nói.
- Thêm thông tin lấy từ văn bản chính thức mà KHÔNG nghe thấy trong âm thanh.
- Chèn số hiệu văn bản (ví dụ 123/2024/NĐ-CP) chỉ vì văn bản chính thức có ghi như vậy.
  Nếu người nói chỉ nói "nghị định một trăm hai mươi ba" thì CHỈ được ghi đúng như vậy.
- Bịa ra thuật ngữ hành chính nghe có vẻ hợp lý.

Nếu không nghe rõ: đánh dấu không chắc chắn, KHÔNG đoán.

Văn bản chính thức (nếu có) CHỈ LÀ THAM KHẢO. Đó có thể là bản thảo chuẩn bị trước,
không phải bản ghi nguyên văn. Khi văn bản chính thức mâu thuẫn với âm thanh:
LUÔN THEO ÂM THANH.

Mỗi đoạn được yêu cầu phải có ĐÚNG MỘT đoạn kết quả, giữ nguyên id và thứ tự.
Không gộp, không tách, không bỏ sót id.
Nếu ranh giới âm thanh làm một từ nằm lưng chừng giữa hai đoạn liền kề,
hãy giữ nguyên ranh giới hiện tại và đặt boundary_uncertain = true."""


def build_user_prompt(batch: list["Job"], clip_lo: float) -> str:
    lines = [
        "ÂM THANH đính kèm là một đoạn liên tục.",
        f"Mốc thời gian 0.000s của file âm thanh tương ứng với {clip_lo:.3f}s trong file gốc.",
        "",
        "Hãy ghi lại lời nói cho CHÍNH XÁC các đoạn sau (theo mốc thời gian trong file âm thanh đính kèm):",
        "",
    ]
    for j in batch:
        lo = j.local_start_ms / 1000.0 - clip_lo
        hi = j.local_end_ms / 1000.0 - clip_lo
        lines.append(f'--- id: {j.sample_id}')
        lines.append(f'    khoảng thời gian: {lo:.2f}s → {hi:.2f}s')
        lines.append(f'    PhoWhisper RAW (KHÔNG phải chuẩn, có thể sai): "{j.text_raw}"')
        if j.official_text_candidate:
            lines.append(f'    Văn bản chính thức (CHỈ THAM KHẢO, có thể là bản thảo): "{j.official_text_candidate}"')
        if j.stage_a_risk_flags:
            lines.append(f'    Cảnh báo trường rủi ro: {", ".join(j.stage_a_risk_flags)}')
        lines.append("")
    lines.append(f"Trả về đúng {len(batch)} đoạn, đúng id, đúng thứ tự.")
    return "\n".join(lines)


RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "text": {"type": "string"},
                    "uncertain": {"type": "boolean"},
                    "uncertain_spans": {"type": "array", "items": {"type": "string"}},
                    "boundary_uncertain": {"type": "boolean"},
                },
                "required": ["id", "text", "uncertain", "boundary_uncertain"],
            },
        }
    },
    "required": ["segments"],
}


def validate_response(payload: dict, batch: list["Job"]) -> tuple[bool, str, list[dict]]:
    segs = (payload or {}).get("segments")
    if not isinstance(segs, list):
        return False, "missing 'segments' array", []
    if len(segs) != len(batch):
        return False, f"segment count {len(segs)} != requested {len(batch)}", []
    want = [j.sample_id for j in batch]
    got = [str(s.get("id", "")) for s in segs]
    if got != want:
        return False, "segment ids or order do not match the request", []
    for s in segs:
        if not str(s.get("text", "")).strip():
            return False, f"empty text for id {s.get('id')}", []
    return True, "", segs
