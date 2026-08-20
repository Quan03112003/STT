"""Bước A — router episodic. File mới, không móc vào chat_service / retrieval.

Phân loại câu hỏi bằng rule (không LLM). Khi được phép, lấy `summary_items` +
cửa sổ `transcript_segments` của đúng một job hoặc một họp. ACL nằm trong SQL.
Không embed segment. Không đọc `facts`.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.agents.formatting import ms_to_mmss
from src.db.models import AudioJob, Meeting, MeetingParticipant, SummaryItem, TranscriptSegment

MemoryKind = Literal["semantic", "episodic", "hybrid", "short_term_only"]

TOM_TAT_MAX_CHARS = 4_000
CUA_SO_MAX_TU = 400

_TSQUERY_BAD = re.compile(r"[^\w\s]", re.UNICODE)

# Khớp sau khi bỏ dấu. Cụm dài trước để "hom nay hop" không bị nuốt bởi từ lẻ.
_TIN_EPISODIC = (
    "tranh luan",
    "hom nay hop",
    "moi nguoi noi",
    "doan phut",
    "luc phut",
    "bien ban luc",
    "nghe lai",
    "hom do",
    "transcript",
)

_TIN_SEMANTIC = (
    "da chot",
    "chot gi",
    "ai nhan",
    "deadline",
    "rui ro",
    "cam ket",
    "han",
)

# Từ chức năng — không dùng để chấm điểm cửa sổ segment.
_STOP = frozenset(
    {
        "the",
        "nao",
        "ve",
        "va",
        "cua",
        "la",
        "co",
        "mot",
        "nhung",
        "nay",
        "do",
        "hom",
        "moi",
        "nguoi",
        "lai",
        "doan",
        "phut",
        "luc",
        "file",
        "nay",
        "thi",
        "sao",
        "cai",
        "van",
    }
)


def _bo_dau(text: str) -> str:
    tach = unicodedata.normalize("NFD", text.lower())
    ket_qua = "".join(ky_tu for ky_tu in tach if not unicodedata.combining(ky_tu))
    return ket_qua.replace("đ", "d").replace("Đ", "d")


def _tach_tu(query: str) -> list[str]:
    return [tu for tu in _TSQUERY_BAD.sub(" ", _bo_dau(query)).split() if tu]


def _co_cum(chuan: str, cum: tuple[str, ...]) -> bool:
    """Cụm dài = substring; từ ngắn (`han`) phải là token — tránh khớp `hanh`."""
    tu = set(chuan.split())
    for c in cum:
        if " " in c or len(c) > 3:
            if c in chuan:
                return True
        elif c in tu:
            return True
    return False


def phan_loai_ngu_canh(
    query: str,
    *,
    job_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    meeting_id: uuid.UUID | None = None,
) -> MemoryKind:
    """Rule doc 19a §4.1. `job_id` thắng `conversation_id`. Không gọi LLM."""
    del conversation_id  # chỉ để chữ ký khớp 19a; job/meeting quyết định phạm vi
    if job_id is not None:
        meeting_id = None

    co_pham_vi = job_id is not None or meeting_id is not None
    if not co_pham_vi:
        return "semantic"

    chuan = _bo_dau(query)
    epi = _co_cum(chuan, _TIN_EPISODIC)
    sem = _co_cum(chuan, _TIN_SEMANTIC)
    if epi and sem:
        return "semantic"
    if epi:
        return "episodic"
    if sem:
        return "semantic"
    # Đã chốt: "tóm tắt file này" (có job/meeting, không tín hiệu chốt/tranh luận)
    # = hybrid — giữ facts, được thêm summary_items; không xếp semantic thuần.
    return "hybrid"


def can_lay_episodic(kind: MemoryKind) -> bool:
    return kind in {"episodic", "hybrid"}


def ghep_khoi_episodic(tom_tat: str, cua_so: str) -> str:
    parts: list[str] = []
    tom = (tom_tat or "").strip()
    cua = (cua_so or "").strip()
    if tom:
        parts.append(f"TOM TAT CUOC HOP/FILE\n{tom}")
    if cua:
        parts.append(f"DOAN GAN CAU HOI\n{cua}")
    return "\n\n".join(parts)


def _acl_job(user_id: uuid.UUID, job_id: uuid.UUID):
    return select(AudioJob.id).where(AudioJob.id == job_id, AudioJob.user_id == user_id)


def _acl_meeting_host(user_id: uuid.UUID, meeting_id: uuid.UUID):
    return select(Meeting.id).where(Meeting.id == meeting_id, Meeting.host_id == user_id)


def _acl_meeting_member(user_id: uuid.UUID, meeting_id: uuid.UUID):
    return select(MeetingParticipant.meeting_id).where(
        MeetingParticipant.meeting_id == meeting_id,
        MeetingParticipant.user_id == user_id,
    )


def _mot_nguon(
    job_id: uuid.UUID | None,
    meeting_id: uuid.UUID | None,
) -> tuple[uuid.UUID | None, uuid.UUID | None] | None:
    if (job_id is None) == (meeting_id is None):
        return None
    return job_id, meeting_id


def _duoc_xem(
    db: Session,
    user_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None,
    meeting_id: uuid.UUID | None,
) -> bool:
    if job_id is not None:
        return db.scalar(_acl_job(user_id, job_id)) is not None
    if meeting_id is not None:
        return (
            db.scalar(_acl_meeting_host(user_id, meeting_id)) is not None
            or db.scalar(_acl_meeting_member(user_id, meeting_id)) is not None
        )
    return False


def lay_tom_tat_episodic(
    db: Session,
    user_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None = None,
    meeting_id: uuid.UUID | None = None,
    limit: int = 8,
) -> str:
    nguon = _mot_nguon(job_id, meeting_id)
    if nguon is None:
        return ""
    job_id, meeting_id = nguon
    if not _duoc_xem(db, user_id, job_id=job_id, meeting_id=meeting_id):
        return ""

    dieu = (
        SummaryItem.job_id == job_id if job_id is not None else SummaryItem.meeting_id == meeting_id
    )
    rows = list(
        db.scalars(
            select(SummaryItem).where(dieu).order_by(SummaryItem.order_index).limit(limit)
        ).all()
    )
    lines: list[str] = []
    used = 0
    for item in rows:
        topic = (item.topic or "").strip()
        content = (item.content or "").strip()
        if not content:
            continue
        line = f"{topic}: {content}" if topic else content
        if used + len(line) + 1 > TOM_TAT_MAX_CHARS:
            con = TOM_TAT_MAX_CHARS - used
            if con > 8:
                lines.append(line[:con].rstrip() + "…")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def _text_segment(seg: TranscriptSegment) -> str:
    cleaned = (seg.text_cleaned or "").strip()
    if cleaned:
        return cleaned
    return (seg.text_raw or "").strip()


def _diem_chong(query_tu: set[str], text: str) -> int:
    if not query_tu:
        return 0
    tu_seg = {t for t in _tach_tu(text) if t not in _STOP and len(t) > 1}
    return len(query_tu & tu_seg)


def lay_cua_so_segment(
    db: Session,
    user_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None = None,
    meeting_id: uuid.UUID | None = None,
    query: str,
    max_chars: int = 1600,
) -> str:
    nguon = _mot_nguon(job_id, meeting_id)
    if nguon is None:
        return ""
    job_id, meeting_id = nguon
    if not _duoc_xem(db, user_id, job_id=job_id, meeting_id=meeting_id):
        return ""

    dieu = (
        TranscriptSegment.job_id == job_id
        if job_id is not None
        else TranscriptSegment.meeting_id == meeting_id
    )
    segs = list(
        db.scalars(select(TranscriptSegment).where(dieu).order_by(TranscriptSegment.start_ms)).all()
    )
    if not segs:
        return ""

    query_tu = {t for t in _tach_tu(query) if t not in _STOP and len(t) > 1}
    diem = [_diem_chong(query_tu, _text_segment(s)) for s in segs]
    if not diem or max(diem) <= 0:
        return ""

    best = max(range(len(segs)), key=lambda i: (diem[i], -i))
    left = right = best
    texts = [_text_segment(s) for s in segs]

    def _do_dai(a: int, b: int) -> tuple[int, int]:
        khoi = " ".join(texts[i] for i in range(a, b + 1) if texts[i])
        return len(khoi.split()), len(khoi)

    while True:
        tu, ch = _do_dai(left, right)
        if tu >= CUA_SO_MAX_TU or ch >= max_chars:
            break
        cand: list[int] = []
        if left > 0:
            cand.append(left - 1)
        if right + 1 < len(segs):
            cand.append(right + 1)
        if not cand:
            break
        nxt = max(cand, key=lambda i: (diem[i], -abs(i - best)))
        if diem[nxt] <= 0:
            break
        nleft, nright = (nxt, right) if nxt < left else (left, nxt)
        _tu2, ch2 = _do_dai(nleft, nright)
        if ch2 > max_chars:
            break
        left, right = nleft, nright

    lines: list[str] = []
    used = 0
    for i in range(left, right + 1):
        text = texts[i]
        if not text:
            continue
        speaker = (segs[i].speaker_label or "speaker").strip() or "speaker"
        line = f"[{ms_to_mmss(segs[i].start_ms)}] {speaker}: {text}"
        if used + len(line) + 1 > max_chars:
            con = max_chars - used
            if con > 20:
                lines.append(line[: max(con - 1, 1)].rstrip() + "…")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)
