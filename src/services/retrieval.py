"""Truy hồi lai trên bảng `facts` — vector + full-text + RRF, ACL ngay trong SQL.

Không embed transcript. Không lọc quyền ở Python sau khi SELECT *.
Fact từ audio_job thường có `conversation_id` NULL — ACL còn cho phép job của chính user.
"""

from __future__ import annotations

import logging
import math
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

from src.db.enums import FactSourceType
from src.db.models import AudioJob, ConversationMember, Fact, Message
from src.services.embedding import embed_query

logger = logging.getLogger(__name__)

RRF_K = 60
CANDIDATE_K = 30
FINAL_K = 8
DECAY_DAYS = 30.0

_LIKE_META = re.compile(r"([%_\\])")

# Ký tự phá cú pháp tsquery (& | ! ( ) : * ') — thay bằng khoảng trắng trước khi tách từ.
# Chuỗi đi vào `to_tsquery` là CÚ PHÁP, không phải dữ liệu thuần, nên không escape được.
# Dùng chung cho cả `_fallback_like` (SQLite) — ký tự đó không hại gì cho ILIKE, tách từ
# thống nhất một chỗ để hai nhánh Postgres/SQLite không lệch nhau.
_TSQUERY_BAD = re.compile(r"[^\w\s]", re.UNICODE)


def _tach_tu(query: str) -> list[str]:
    """Tách câu hỏi thành các từ đơn đã làm sạch, giữ nguyên dấu tiếng Việt (SQL tự
    `unaccent()` sau ở nhánh Postgres, khớp cách `facts.tsv` được dựng)."""
    return [tu for tu in _TSQUERY_BAD.sub(" ", query).split() if tu]


def _tsquery_hoac(query: str) -> str:
    """Ghép các từ bằng OR cho `to_tsquery` — vd 'màn | hình | lịch | sử'.

    VÌ SAO KHÔNG DÙNG `plainto_tsquery`: nó nối MỌI từ bằng AND, nên câu hỏi tự nhiên chỉ
    khớp khi fact chứa ĐỦ mọi từ. Đo thật trên dữ liệu Neon (job IOT-NQU):
        "màn hình lịch sử cảm biến"                -> 1 fact
        "giải thích lại Màn hình lịch sử cảm biến" -> 0 fact
    Chỉ thêm 3 chữ "giải thích lại" (không liên quan nội dung) là mất sạch kết quả. Người
    dùng gõ câu tự nhiên chứ không phải từ khoá, nên AND biến full-text thành vô dụng.

    Rỗng (`_tach_tu` không còn từ nào, vd query toàn dấu câu) -> `to_tsquery('simple', '')`
    trả tsquery rỗng, khớp KHÔNG fact nào — đã kiểm chứng thật, không lỗi cú pháp.

    OR không làm nhiễu vì `ts_rank` vẫn xếp fact khớp NHIỀU từ lên trước, và
    `_hybrid_postgres`/`_fallback_like` chỉ lấy `CANDIDATE_K` dòng đầu.
    """
    return " | ".join(_tach_tu(query))


@dataclass(frozen=True)
class RetrievedFact:
    id: uuid.UUID
    type: str
    content: str
    score: float
    confidence: float
    source_type: str
    source_id: uuid.UUID
    conversation_id: uuid.UUID | None
    owner_user_id: uuid.UUID | None
    due_date: Any


def dieu_kien_acl(
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
):
    """WHERE cho quyền xem fact — dùng trong mọi nhánh truy hồi (kể cả SQLite test).

    Gồm cả điều kiện Human-in-the-loop (`needs_review`) — về bản chất đây cũng là một dạng
    ACL: "ai được thấy fact này", chỉ khác là điều kiện áp dụng cho MỌI người thay vì riêng
    một user. Đặt chung một chỗ để không ai quên chặn khi thêm đường truy hồi mới (xem
    docs/architecture/18 §1.6 — lỗ hổng thật: chặn embedding không đủ, full-text vẫn lọt).

    `job_id` là chế độ "chat theo file" — chặt hơn hẳn so với ACL thường: KHÔNG hợp (or) với
    hội thoại/file khác của user, chỉ đúng MỘT file này. Loại trừ lẫn nhau với
    `conversation_id` (job_id có mặt thì bỏ qua conversation_id).
    """
    if job_id is not None:
        job_trong_hoi_thoai = (
            select(Message.audio_job_id)
            .join(
                ConversationMember,
                ConversationMember.conversation_id == Message.conversation_id,
            )
            .where(
                Message.audio_job_id == job_id,
                Message.deleted_at.is_(None),
                ConversationMember.user_id == user_id,
            )
        )
        job_duoc_xem = select(AudioJob.id).where(
            AudioJob.id == job_id,
            or_(
                AudioJob.user_id == user_id,
                AudioJob.id.in_(job_trong_hoi_thoai),
            ),
        )
        acl = and_(
            Fact.source_type == FactSourceType.AUDIO_JOB.value,
            Fact.source_id.in_(job_duoc_xem),
        )
        return and_(acl, Fact.needs_review.is_(False))

    hop_thanh_vien = select(ConversationMember.conversation_id).where(ConversationMember.user_id == user_id)
    job_cua_toi = select(AudioJob.id).where(AudioJob.user_id == user_id)
    acl = or_(
        Fact.conversation_id.in_(hop_thanh_vien),
        and_(
            Fact.source_type == FactSourceType.AUDIO_JOB.value,
            Fact.source_id.in_(job_cua_toi),
        ),
    )
    if job_id is not None:
        return and_(
            acl,
            Fact.source_type == FactSourceType.AUDIO_JOB.value,
            Fact.source_id == job_id,
        )
    if conversation_id is not None:
        # Chat bên cạnh chỉ được đọc fact đã đóng dấu đúng hội thoại. Fact audio upload
        # độc lập có conversation_id=NULL vẫn dùng được ở chat theo job_id, không được
        # rơi vào mọi hội thoại của cùng user.
        acl = and_(acl, Fact.conversation_id == conversation_id)
    # Human-in-the-loop (đầu file docstring): fact còn chờ duyệt KHÔNG được lọt vào RAG dù
    # qua nhánh nào — giữ điều kiện này ở LẦN RETURN CUỐI CÙNG của hàm, không phụ vào việc
    # `conversation_id` có được truyền hay không.
    return and_(acl, Fact.needs_review.is_(False))


def retrieve_facts(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    *,
    conversation_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    limit: int = FINAL_K,
) -> list[RetrievedFact]:
    """Hybrid trên Postgres; SQLite (test) = ILIKE + ACL vẫn nằm trong WHERE.

    `job_id`: chỉ fact của đúng file đó — chat cạnh tóm tắt, không lẫn file khác.
    """
    q = query.strip()
    if not q:
        return []

    if job_id is not None:
        return _facts_cua_job(db, user_id, job_id, q, limit)

    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else ""
    if dialect == "postgresql":
        hits = _hybrid_postgres(db, user_id, q, conversation_id, job_id, limit)
        if hits:
            return hits
        logger.info("Hybrid Postgres không ra hàng — fallback ILIKE (ACL vẫn trong SQL)")
    return _fallback_like(db, user_id, q, conversation_id, job_id, limit)


def _hybrid_postgres(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    conversation_id: uuid.UUID | None,
    job_id: uuid.UUID | None,
    limit: int,
) -> list[RetrievedFact]:
    # `embed_query` chứ không phải `embed_texts`: xem docstring của nó — nạp model local ở
    # tiến trình web là OOM kill trên Render, và OOM kill thì không có exception để bắt.
    qvec = embed_query(query)
    has_vec = qvec is not None
    vec_literal = _vector_literal(qvec) if qvec is not None else _vector_literal([0.0] * 1024)

    sql = text(
        """
        WITH allowed AS (
            SELECT f.id, f.type, f.content, f.confidence, f.created_at,
                   f.source_type, f.source_id, f.conversation_id,
                   f.owner_user_id, f.due_date, f.embedding, f.tsv
            FROM facts f
            WHERE (
                (
                    -- Chat theo file: job_id có mặt thì CHỈ đúng file này, không hợp (or)
                    -- với hội thoại/file khác — chặt hơn hẳn nhánh ACL thường bên dưới.
                    :job_id IS NOT NULL
                    AND f.source_type = 'audio_job'
                    AND f.source_id = CAST(:job_id AS uuid)
                    AND f.source_id IN (
                        SELECT id FROM audio_jobs WHERE user_id = :uid
                    )
                )
                OR (
                    :job_id IS NULL
                    AND (
                        f.conversation_id IN (
                            SELECT conversation_id FROM conversation_members
                            WHERE user_id = :uid
                        )
                        OR (
                            f.source_type = 'audio_job'
                            AND f.source_id IN (
                                SELECT id FROM audio_jobs WHERE user_id = :uid
                            )
                        )
                    )
                )
            )
            AND (
                :job_id IS NOT NULL
                OR :conv_id IS NULL
                OR f.conversation_id = :conv_id
            )
            -- Human-in-the-loop (docs/architecture/18 §1.6): fact còn chờ duyệt KHÔNG
            -- được lọt vào RAG dù qua nhánh vector hay full-text. Đặt trong CTE `allowed`
            -- (không phải sau JOIN) để loại NGAY từ nguồn, khớp quy ước "ACL trong SQL"
            -- ở docstring đầu file.
            AND NOT f.needs_review
        ),
        vec AS (
            SELECT id, ROW_NUMBER() OVER (
                ORDER BY embedding <=> CAST(:qvec AS vector)
            ) AS rank
            FROM allowed
            WHERE :has_vec AND embedding IS NOT NULL
            LIMIT :cand
        ),
        kw AS (
            SELECT id, ROW_NUMBER() OVER (
                ORDER BY ts_rank(
                    tsv, to_tsquery('simple', unaccent(:q_or))
                ) DESC
            ) AS rank
            FROM allowed
            WHERE tsv IS NOT NULL
              AND tsv @@ to_tsquery('simple', unaccent(:q_or))
            LIMIT :cand
        )
        SELECT a.id, a.type, a.content, a.confidence, a.source_type, a.source_id,
               a.conversation_id, a.owner_user_id, a.due_date,
               (COALESCE(1.0 / (:rrf + vec.rank), 0)
                + COALESCE(1.0 / (:rrf + kw.rank), 0))
               * exp(
                   - (EXTRACT(epoch FROM (now() - a.created_at)) / 86400.0)
                   / :decay
               ) AS score
        FROM allowed a
        LEFT JOIN vec ON vec.id = a.id
        LEFT JOIN kw ON kw.id = a.id
        WHERE vec.id IS NOT NULL OR kw.id IS NOT NULL
        ORDER BY score DESC
        LIMIT :k
        """
    )
    rows = (
        db.execute(
            sql,
            {
                "uid": str(user_id),
                "conv_id": str(conversation_id) if conversation_id else None,
                "job_id": str(job_id) if job_id else None,
                "qvec": vec_literal,
                "has_vec": has_vec,
                "q_or": _tsquery_hoac(query),
                "cand": CANDIDATE_K,
                "rrf": float(RRF_K),
                "decay": DECAY_DAYS,
                "k": limit,
            },
        )
        .mappings()
        .all()
    )
    return [_from_mapping(r) for r in rows]


def _facts_cua_job(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    query: str,
    limit: int,
) -> list[RetrievedFact]:
    """Toàn bộ fact của 1 file (đã ACL). File ngắn → đưa hết cho LLM, không lẫn job khác."""
    stmt = (
        select(Fact)
        .where(dieu_kien_acl(user_id, job_id=job_id))
        .order_by(Fact.created_at.desc())
        .limit(max(limit, CANDIDATE_K))
    )
    facts = list(db.scalars(stmt).all())
    if not facts:
        return []
    q_low = query.casefold()
    ranked: list[tuple[float, Fact]] = []
    for i, f in enumerate(facts):
        bonus = 2.0 if q_low and q_low in f.content.casefold() else 1.0
        ranked.append((bonus / (i + 1), f))
    ranked.sort(key=lambda x: x[0], reverse=True)
    return [_from_orm(f, score) for score, f in ranked]


def _fallback_like(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    conversation_id: uuid.UUID | None,
    job_id: uuid.UUID | None,
    limit: int,
) -> list[RetrievedFact]:
    """SQLite / khi Postgres chưa có tsv+embedding. ACL vẫn trong SQL WHERE.

    Khớp theo TỪNG TỪ (OR), không đòi cả câu là substring liền — cùng lý do đã sửa ở
    `_hybrid_postgres`/`_tsquery_hoac`: câu hỏi tự nhiên thêm vài chữ không liên quan
    ("giải thích lại...") là mất sạch kết quả nếu đòi khớp nguyên cụm.
    """
    tu_list = _tach_tu(query)
    if not tu_list:
        return []

    dieu_kien_tu = []

    for tu in tu_list:
        tu_escaped = _LIKE_META.sub(r"\\\1", tu)
        dieu_kien_tu.append(Fact.content.ilike(f"%{tu_escaped}%", escape="\\"))
    stmt = (
        select(Fact).where(dieu_kien_acl(user_id, conversation_id, job_id)).where(or_(*dieu_kien_tu)).limit(CANDIDATE_K)
    )
    facts = list(db.scalars(stmt).all())
    now = datetime.now(UTC)
    ranked: list[tuple[float, Fact]] = []
    q_low = query.casefold()
    tu_low = [tu.casefold() for tu in tu_list]
    for f in facts:
        content_low = f.content.casefold()
        created = f.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        days = max((now - created).total_seconds() / 86400.0, 0.0)
        # Tỉ lệ từ khớp (0..1) + thưởng riêng nếu khớp nguyên cụm — nhiều từ khớp thì
        # đứng trước, khớp nguyên cụm vẫn được ưu tiên hơn khớp rời rạc cùng số từ.
        ti_le_tu_khop = sum(1 for tu in tu_low if tu in content_low) / len(tu_low)
        thuong_nguyen_cau = 1.0 if q_low in content_low else 0.0
        score = (ti_le_tu_khop + thuong_nguyen_cau) * math.exp(-days / DECAY_DAYS)
        ranked.append((score, f))
    ranked.sort(key=lambda x: x[0], reverse=True)
    return [_from_orm(f, score) for score, f in ranked[:limit]]


def _from_orm(f: Fact, score: float) -> RetrievedFact:
    loai = f.type.value if hasattr(f.type, "value") else str(f.type)
    return RetrievedFact(
        id=f.id,
        type=loai,
        content=f.content,
        score=score,
        confidence=f.confidence,
        source_type=f.source_type,
        source_id=f.source_id,
        conversation_id=f.conversation_id,
        owner_user_id=f.owner_user_id,
        due_date=f.due_date,
    )


def _from_mapping(r: Any) -> RetrievedFact:
    loai = r["type"]
    if hasattr(loai, "value"):
        loai = loai.value
    return RetrievedFact(
        id=r["id"],
        type=str(loai),
        content=r["content"],
        score=float(r["score"] or 0),
        confidence=float(r["confidence"] or 1),
        source_type=r["source_type"],
        source_id=r["source_id"],
        conversation_id=r["conversation_id"],
        owner_user_id=r["owner_user_id"],
        due_date=r["due_date"],
    )


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in vec) + "]"
