"""A-móc — RAG chat + khối episodic. Không sửa ruột `_handle_rag_chat`.

Gọi lại helper qua `chat_service.*` để monkeypatch / prompt_guard cũ vẫn ăn.
Khối nhật ký nhét vào `conversation_context` (ô MESSAGES), không sửa `rag_answer.py`.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict

from sqlalchemy.orm import Session

from src.agents.formatting import ms_to_mmss
from src.core.exceptions import ExternalServiceError
from src.db.enums import FactSourceType
from src.models.chat import ChatResponse, ChatTurnRequest, FactHit, RewriteVariantResponse
from src.services import chat_service
from src.services.memory_profile import ghep_khoi_ho_so, lay_ho_so
from src.services.memory_rerank import LAY_TRUOC_RERANK, rerank_facts
from src.services.memory_router import (
    can_lay_episodic,
    ghep_khoi_episodic,
    lay_cua_so_segment,
    lay_tom_tat_episodic,
    phan_loai_ngu_canh,
)


async def handle_rag_chat_with_memory(
    db: Session,
    user_id: uuid.UUID,
    message: str,
    *,
    conversation_id: uuid.UUID | None,
    job_id: uuid.UUID | None = None,
    meeting_id: uuid.UUID | None = None,
    history: list[ChatTurnRequest] | None = None,
) -> ChatResponse:
    """Cùng chữ ký `_handle_rag_chat`. `job_id` vẫn loại trừ lịch sử hội thoại."""
    # Hook này THAY THẾ `_handle_rag_chat` lúc runtime (memory_install), nên mọi thứ
    # `_handle_rag_chat` làm cho QueryRewriter đều phải lặp lại đúng ở đây — nếu không thì
    # bản chạy thật im lặng mất tính năng trong khi bản gốc trông vẫn đúng.
    lich_su_client = chat_service._lich_su_tu_client(history)
    if meeting_id is not None:
        conversation_context = chat_service._noi_dung_cuoc_hop(db, user_id, meeting_id)
        lich_su = lich_su_client
    elif job_id is not None:
        chat_service.lay_audio_job_trong_hoi_thoai(db, user_id, job_id)
        lich_su = lich_su_client
    elif conversation_id is not None:
        chat_service._get_conversation_for_user(db, user_id, conversation_id)
        lich_su = lich_su_client or chat_service._lich_su_ngan(db, conversation_id)
    else:
        lich_su = lich_su_client

    rewrite_variants: list[RewriteVariantResponse] = []
    if chat_service.get_settings().query_rewriter_compare:
        rewritten, variants = await chat_service.rewrite_query_compare(message, lich_su)
        rewrite_variants = [RewriteVariantResponse(**asdict(v)) for v in variants]
    else:
        rewritten = await chat_service.rewrite_query(message, lich_su)
    kind = phan_loai_ngu_canh(
        rewritten or message,
        job_id=job_id,
        conversation_id=conversation_id if job_id is None else None,
    )

    hits = [] if meeting_id is not None else chat_service.retrieve_facts(
        db,
        user_id,
        rewritten,
        conversation_id=conversation_id if job_id is None else None,
        job_id=job_id,
        limit=LAY_TRUOC_RERANK,
    )
    hits, nguon_rerank = rerank_facts(rewritten or message, hits)
    if meeting_id is not None:
        conversation_context = chat_service._noi_dung_cuoc_hop(db, user_id, meeting_id)
    elif job_id is not None:
        conversation_context = chat_service._noi_dung_voice_theo_job(db, job_id)
    elif conversation_id is not None:
        conversation_context = chat_service._noi_dung_hoi_thoai(db, conversation_id)
    else:
        conversation_context = ""

    khoi_epi = ""
    if meeting_id is None and can_lay_episodic(kind):
        tom = lay_tom_tat_episodic(db, user_id, job_id=job_id)
        cua = lay_cua_so_segment(
            db,
            user_id,
            job_id=job_id,
            query=rewritten or message,
        )
        khoi_epi = ghep_khoi_episodic(tom, cua)
        if khoi_epi:
            conversation_context = f"{conversation_context}\n\n{khoi_epi}" if conversation_context else khoi_epi

    mocs = chat_service._moc_audio_theo_fact(db, [h.id for h in hits])
    citation_theo_fact = chat_service._lay_citation_theo_fact(db, [h.id for h in hits])
    citations = [
        FactHit(
            id=h.id,
            type=h.type,
            content=h.content,
            audio_job_id=h.source_id if h.source_type == FactSourceType.AUDIO_JOB.value else None,
            citations=citation_theo_fact.get(h.id, []),
        )
        for h in hits
    ]
    analysis = f"rewritten={rewritten}; facts={len(hits)}; memory={kind}; rerank={nguon_rerank}"
    if job_id is not None:
        analysis += f"; job={job_id}"
    elif conversation_id is not None:
        analysis += f"; conversation={conversation_id}"

    if not hits and not conversation_context:
        return ChatResponse(
            response=(chat_service.KHONG_CO_FACT_FILE if job_id is not None else chat_service.KHONG_CO_FACT),
            analysis=analysis,
            citations=[],
            rewrite_variants=rewrite_variants,
            rewrite_history=lich_su,
        )

    khoi_ho_so = ghep_khoi_ho_so(lay_ho_so(db, user_id))
    if khoi_ho_so:
        conversation_context = f"{conversation_context}\n\n{khoi_ho_so}" if conversation_context else khoi_ho_so
        analysis += "; profile=1"

    lines = []
    for i, h in enumerate(hits, start=1):
        start_ms, _ = mocs.get(h.id, (None, None))
        moc = f" @{ms_to_mmss(start_ms)}" if start_ms is not None else ""
        lines.append(f"[F{i}] ({h.type}) {h.content}{moc}")
    try:
        response = await chat_service.generate_rag_answer(
            rewritten,
            "\n".join(lines),
            chi_mot_file=job_id is not None or meeting_id is not None,
            conversation_context=conversation_context,
            chi_mot_hoi_thoai=conversation_id is not None and job_id is None,
        )
    except Exception as exc:
        raise ExternalServiceError(f"Agent xử lý thất bại: {exc}") from exc

    return ChatResponse(
        response=response,
        analysis=analysis,
        citations=citations,
        rewrite_variants=rewrite_variants,
        rewrite_history=lich_su,
    )
