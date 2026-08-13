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
from src.db.models import AudioJob, ConversationMember, Fact
from src.services.embedding import embed_texts

logger = logging.getLogger(__name__)

RRF_K = 60
CANDIDATE_K = 30
FINAL_K = 8
DECAY_DAYS = 30.0

_LIKE_META = re.compile(r"([%_\\])")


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
    """WHERE cho quyền xem fact — dùng trong mọi nhánh truy hồi (kể cả SQLite test)."""
    hop_thanh_vien = select(ConversationMember.conversation_id).where(
        ConversationMember.user_id == user_id
    )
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
        # Fact audio_job chưa gắn conversation_id — vẫn được xem trong hội thoại của chính user.
        acl = and_(
            acl,
            or_(
                Fact.conversation_id == conversation_id,
                and_(
                    Fact.source_type == FactSourceType.AUDIO_JOB.value,
                    Fact.conversation_id.is_(None),
                ),
            ),
        )
    return acl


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
        hits = _hybrid_postgres(db, user_id, q, conversation_id, limit)
        if hits:
            return hits
        logger.info("Hybrid Postgres không ra hàng — fallback ILIKE (ACL vẫn trong SQL)")
    return _fallback_like(db, user_id, q, conversation_id, limit)


def _hybrid_postgres(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    conversation_id: uuid.UUID | None,
    limit: int,
) -> list[RetrievedFact]:
    qvec = embed_texts([query])
    has_vec = bool(qvec)
    vec_literal = _vector_literal(qvec[0]) if qvec else _vector_literal([0.0] * 1024)

    sql = text(
        """
        WITH allowed AS (
            SELECT f.id, f.type, f.content, f.confidence, f.created_at,
                   f.source_type, f.source_id, f.conversation_id,
                   f.owner_user_id, f.due_date, f.embedding, f.tsv
            FROM facts f
            WHERE (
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
            AND (
                :conv_id IS NULL
                OR f.conversation_id = :conv_id
                OR (
                    f.source_type = 'audio_job'
                    AND f.conversation_id IS NULL
                )
            )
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
                    tsv, plainto_tsquery('simple', unaccent(:q))
                ) DESC
            ) AS rank
            FROM allowed
            WHERE tsv IS NOT NULL
              AND tsv @@ plainto_tsquery('simple', unaccent(:q))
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
    rows = db.execute(
        sql,
        {
            "uid": str(user_id),
            "conv_id": str(conversation_id) if conversation_id else None,
            "qvec": vec_literal,
            "has_vec": has_vec,
            "q": query,
            "cand": CANDIDATE_K,
            "rrf": float(RRF_K),
            "decay": DECAY_DAYS,
            "k": limit,
        },
    ).mappings().all()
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
    limit: int,
) -> list[RetrievedFact]:
    """SQLite / khi Postgres chưa có tsv+embedding. ACL vẫn trong SQL WHERE."""
    escaped = _LIKE_META.sub(r"\\\1", query)
    stmt = (
        select(Fact)
        .where(dieu_kien_acl(user_id, conversation_id))
        .where(Fact.content.ilike(f"%{escaped}%", escape="\\"))
        .limit(CANDIDATE_K)
    )
    facts = list(db.scalars(stmt).all())
    now = datetime.now(UTC)
    ranked: list[tuple[float, Fact]] = []
    q_low = query.casefold()
    for i, f in enumerate(facts):
        created = f.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        days = max((now - created).total_seconds() / 86400.0, 0.0)
        like_rank = i + 1
        bonus = 1.0 if q_low in f.content.casefold() else 0.5
        score = (bonus / (RRF_K + like_rank)) * math.exp(-days / DECAY_DAYS)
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
