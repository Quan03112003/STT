"""Business logic của domain "chat".

TẦNG SERVICE LÀ GÌ: nơi chứa logic nghiệp vụ, đứng giữa API và agent/DB.

Nguyên tắc:
- KHÔNG import `fastapi` ở đây (không `Request`, không `HTTPException`).
  Service không biết gì về HTTP → tái sử dụng được cho worker, CLI, test.
- Lỗi thì raise `AppError` trong `src/core/exceptions.py`.
- Endpoint gọi service, service gọi agent/DB/API ngoài — không nhảy cóc.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from io import BytesIO

from redis.exceptions import RedisError
from rq import Retry
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.agents.formatting import ms_to_mmss
from src.agents.graph import agent
from src.agents.nodes.query_rewriter import rewrite_query, rewrite_query_compare
from src.agents.nodes.rag_answer import KHONG_CO_FACT, KHONG_CO_FACT_FILE, generate_rag_answer
from src.config import get_settings
from src.core.exceptions import (
    BadRequestError,
    ConflictError,
    ExternalServiceError,
    ForbiddenError,
    NotFoundError,
)
from src.core.logging import get_logger
from src.db.enums import (
    AudioJobStatus,
    CitationSourceType,
    ClaimType,
    ConversationType,
    FactSourceType,
    MessageSenderRole,
    MessageType,
)
from src.db.models import (
    AudioJob,
    Citation,
    Conversation,
    ConversationMember,
    Meeting,
    MeetingParticipant,
    Message,
    SummaryItem,
    TranscriptSegment,
    User,
)
from src.models.chat import (
    ChatResponse,
    ChatTurnRequest,
    ConversationMembersResponse,
    ConversationParticipantResponse,
    ConversationSummaryResponse,
    FactHit,
    MessageResponse,
    RewriteVariantResponse,
    SendMessageRequest,
    SourceCard,
    VoiceMessageInsightResponse,
    VoiceSummaryItem,
)
from src.models.voice import CitationItem
from src.queue import get_queue
from src.security.prompt_guard import OUT_OF_SCOPE_RESPONSE
from src.services.agent_telemetry_service import agent_user_context
from src.services.retrieval import retrieve_facts
from src.services.storage_service import (
    StorageError,
    get_storage_service,
)

logger = get_logger(__name__)


async def handle_chat(
    message: str,
    *,
    db: Session | None = None,
    user_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    meeting_id: uuid.UUID | None = None,
    history: list[ChatTurnRequest] | None = None,
) -> ChatResponse:
    """Chat RAG trên bảng `facts`. Không có db/user thì giữ agent stub (test cũ)."""
    logger.info("Xử lý chat, độ dài message=%d", len(message))

    if db is not None and user_id is not None:
        with agent_user_context(user_id):
            return await _handle_rag_chat(
                db,
                user_id,
                message,
                conversation_id=conversation_id,
                job_id=job_id,
                meeting_id=meeting_id,
                history=history,
            )

    try:
        result = await agent.ainvoke({"query": message})
    except Exception as exc:
        raise ExternalServiceError(f"Agent xử lý thất bại: {exc}") from exc

    return ChatResponse(
        response=result.get("response", ""),
        analysis=result.get("analysis", ""),
    )


async def _handle_rag_chat(
    db: Session,
    user_id: uuid.UUID,
    message: str,
    *,
    conversation_id: uuid.UUID | None,
    job_id: uuid.UUID | None = None,
    meeting_id: uuid.UUID | None = None,
    history: list[ChatTurnRequest] | None = None,
) -> ChatResponse:
    """`job_id` (chat theo file) loại trừ `conversation_id`: KHÔNG bơm nội dung hội thoại
    vào prompt trả lời (đúng UX "chỉ hỏi file này").

    `history` là các lượt của CHÍNH khung chat AI, do client gửi lên — panel AI không lưu
    lượt của nó xuống DB nên server không có đường nào khác để biết. Nó chỉ đi vào
    QueryRewriter để giải đại từ; KHÔNG vào prompt trả lời và KHÔNG nới ACL, nên "chỉ hỏi
    file này" vẫn đúng nguyên.

    Trước đây nhánh `job_id` để `history = ""` cứng. Hệ quả đo được: hỏi "Nó hoạt động như
    thế nào" thì rewriter không có gì để giải "Nó" nên trả về nguyên văn, và retrieval đi
    tìm bằng đúng chữ "nó" — vô dụng. Đó là lý do có tham số này.
    """
    lich_su_client = _lich_su_tu_client(history)
    if meeting_id is not None:
        conversation_context = _noi_dung_cuoc_hop(db, user_id, meeting_id)
        lich_su = lich_su_client
    elif job_id is not None:
        lay_audio_job_trong_hoi_thoai(db, user_id, job_id)
        lich_su = lich_su_client
    elif conversation_id is not None:
        _get_conversation_for_user(db, user_id, conversation_id)
        # Lượt của chính panel AI sát ngữ cảnh hơn tin nhắn người-với-người, nên ưu tiên.
        # Client không gửi gì → rơi về hành vi cũ, không phá test/luồng cũ.
        lich_su = lich_su_client or _lich_su_ngan(db, conversation_id)
    else:
        lich_su = lich_su_client
    history = lich_su

    # Đường mặc định GIỮ NGUYÊN `rewrite_query` — vừa là hành vi production cũ, vừa là điểm
    # monkeypatch mà cả loạt test đang dựa vào. Chỉ khi bật QUERY_REWRITER_COMPARE mới đi
    # nhánh chạy hai backend song song; `rewritten` vẫn luôn là câu của backend chính, nên
    # bật so sánh KHÔNG đổi kết quả truy hồi, chỉ thêm dữ liệu cho UI đối chiếu.
    rewrite_variants: list[RewriteVariantResponse] = []
    if get_settings().query_rewriter_compare:
        rewritten, variants = await rewrite_query_compare(message, history)
        rewrite_variants = [RewriteVariantResponse(**asdict(v)) for v in variants]
    else:
        rewritten = await rewrite_query(message, history)
    hits = [] if meeting_id is not None else retrieve_facts(
        db,
        user_id,
        rewritten,
        conversation_id=conversation_id if job_id is None else None,
        job_id=job_id,
    )
    if meeting_id is not None:
        conversation_context = _noi_dung_cuoc_hop(db, user_id, meeting_id)
    elif job_id is not None:
        conversation_context = _noi_dung_voice_theo_job(db, job_id)
    elif conversation_id is not None:
        conversation_context = _noi_dung_hoi_thoai(db, conversation_id)
    else:
        conversation_context = ""

    mocs = _moc_audio_theo_fact(db, [h.id for h in hits])
    citation_theo_fact = _lay_citation_theo_fact(db, [h.id for h in hits])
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
    analysis = f"rewritten={rewritten}; facts={len(hits)}"
    if job_id is not None:
        analysis += f"; job={job_id}"
    elif conversation_id is not None:
        analysis += f"; conversation={conversation_id}"

    if not hits and not conversation_context:
        return ChatResponse(
            response=KHONG_CO_FACT_FILE if job_id is not None else KHONG_CO_FACT,
            analysis=analysis,
            citations=[],
            sources=[],
            rewrite_variants=rewrite_variants,
            rewrite_history=history,
        )

    lines = []
    for i, h in enumerate(hits, start=1):
        start_ms, _ = mocs.get(h.id, (None, None))
        moc = f" @{ms_to_mmss(start_ms)}" if start_ms is not None else ""
        lines.append(f"[F{i}] ({h.type}) {h.content}{moc}")
    try:
        response = await generate_rag_answer(
            rewritten,
            "\n".join(lines),
            chi_mot_file=job_id is not None or meeting_id is not None,
            conversation_context=conversation_context,
            chi_mot_hoi_thoai=conversation_id is not None and job_id is None,
        )
    except Exception as exc:
        raise ExternalServiceError(f"Agent xử lý thất bại: {exc}") from exc

    # Structured answer gate có thể từ chối một câu mơ hồ mà fail-fast chưa kết luận được.
    # Khi đó không trả nguồn retrieve vì chúng không hỗ trợ cho một refusal.
    if response == OUT_OF_SCOPE_RESPONSE:
        citations = []
        analysis += "; scope=out_of_scope"

    return ChatResponse(
        response=response,
        analysis=analysis,
        citations=citations,
        # `citations` giữ NGUYÊN đủ fact (RAG vẫn dùng F1/F2/F3); `sources` là cùng bằng
        # chứng đó đã gom lại để hiển thị, không có fact nào bị bỏ đi.
        sources=(
            []
            if response == OUT_OF_SCOPE_RESPONSE
            else gom_nguon_bang_chung(citations, citation_theo_fact)
        ),
        rewrite_variants=rewrite_variants,
        rewrite_history=history,
    )


def _noi_dung_hoi_thoai(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    max_messages: int = 40,
    max_chars: int = 20_000,
) -> str:
    """Bounded evidence from exactly one conversation, including processed voice."""
    rows = list(
        db.scalars(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.deleted_at.is_(None),
            )
            .order_by(Message.created_at.desc())
            .limit(max_messages)
        ).all()
    )
    rows.reverse()
    lines: list[str] = []
    used = 0
    for index, message in enumerate(rows, start=1):
        if message.type == MessageType.VOICE:
            job = db.get(AudioJob, message.audio_job_id) if message.audio_job_id else None
            parts = []
            if job is not None and job.summary_text:
                parts.append(f"Tóm tắt voice: {job.summary_text.strip()}")
            if message.content:
                parts.append(f"Phiên âm voice: {message.content.strip()}")
            content = " | ".join(parts)
        else:
            content = (message.content or "").strip()
        if not content:
            continue
        sender = "người dùng" if message.sender_role == MessageSenderRole.USER else "AI"
        line = f"[M{index}] {sender}: {content}"
        remaining = max_chars - used
        if remaining <= 0:
            break
        if len(line) > remaining:
            line = line[:remaining].rstrip() + "…"
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def _noi_dung_cuoc_hop(
    db: Session,
    user_id: uuid.UUID,
    meeting_id: uuid.UUID,
    *,
    max_chars: int = 20_000,
) -> str:
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise NotFoundError("Không tìm thấy cuộc họp")
    is_member = db.scalar(
        select(MeetingParticipant.id).where(
            MeetingParticipant.meeting_id == meeting_id,
            MeetingParticipant.user_id == user_id,
        )
    )
    if meeting.host_id != user_id and is_member is None:
        raise ForbiddenError("Bạn không có quyền hỏi về cuộc họp này")
    rows = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting_id)
            .order_by(TranscriptSegment.start_ms, TranscriptSegment.chunk_index)
        ).all()
    )
    parts = []
    if meeting.overview:
        parts.append(f"Tóm tắt cuộc họp: {meeting.overview.strip()}")
    parts.extend(
        f"[{ms_to_mmss(row.start_ms)}] {row.speaker_label or 'Người nói'}: "
        f"{(row.text_cleaned or row.text_raw).strip()}"
        for row in rows
        if (row.text_cleaned or row.text_raw or "").strip()
    )
    content = "\n".join(parts)
    return content if len(content) <= max_chars else content[:max_chars].rstrip() + "…"


def _noi_dung_voice_theo_job(
    db: Session,
    job_id: uuid.UUID,
    *,
    max_chars: int = 20_000,
) -> str:
    """Bằng chứng giới hạn từ đúng voice message; job độc lập không đi qua nhánh này."""
    message = db.scalar(
        select(Message).where(
            Message.audio_job_id == job_id,
            Message.type == MessageType.VOICE,
            Message.deleted_at.is_(None),
        )
    )
    if message is None:
        return ""

    job = db.get(AudioJob, job_id)
    parts: list[str] = []
    if job is not None and job.summary_text:
        parts.append(f"Tóm tắt voice: {job.summary_text.strip()}")
    if message.content:
        parts.append(f"Phiên âm voice: {message.content.strip()}")
    content = "\n".join(parts)
    if len(content) > max_chars:
        return content[:max_chars].rstrip() + "…"
    return content


MAX_LUOT_CLIENT = 6
MAX_KY_TU_LICH_SU = 6000


def _lich_su_tu_client(turns: list[ChatTurnRequest] | None) -> str:
    """Dựng chuỗi lịch sử từ các lượt client gửi lên, ĐÚNG format của `_lich_su_ngan`.

    Cùng một format cho cả hai nguồn là bắt buộc: QueryRewriter (nhất là Qwen Stage-1) được
    huấn luyện trên nhãn `user:`/`ai:`, đổi nhãn là lệch khỏi phân bố lúc train.

    Nhãn do SERVER dựng từ enum `role`, không lấy chuỗi client gửi — client không được tự
    viết nhãn vào prompt. Cắt còn `MAX_LUOT_CLIENT` lượt cuối và chặn tổng độ dài để một
    khung chat dài không đẩy prompt rewriter phình vô hạn.
    """
    if not turns:
        return ""

    lines = []
    for turn in turns[-MAX_LUOT_CLIENT:]:
        noi_dung = (turn.content or "").strip()
        if not noi_dung:
            continue
        lines.append(f"{turn.role}: {noi_dung}")

    text = "\n".join(lines)
    if len(text) > MAX_KY_TU_LICH_SU:
        # Cắt từ ĐẦU: lượt gần nhất mới là thứ chứa tiền tố cho đại từ ở câu hiện tại.
        text = text[-MAX_KY_TU_LICH_SU:]
    return text


def _lich_su_ngan(db: Session, conversation_id: uuid.UUID, so_tin: int = 6) -> str:
    rows = db.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.deleted_at.is_(None),
            Message.type == MessageType.TEXT,
            Message.content.is_not(None),
        )
        .order_by(Message.created_at.desc())
        .limit(so_tin)
    ).all()
    if not rows:
        return ""
    lines = []
    for m in reversed(list(rows)):
        vai = "user" if m.sender_role == MessageSenderRole.USER else "ai"
        lines.append(f"{vai}: {m.content}")
    return "\n".join(lines)


def list_conversations_for_user(db: Session, user_id: uuid.UUID) -> list[ConversationSummaryResponse]:
    """Danh sách các cuộc trò chuyện của user, mới nhất trước."""
    conversation_ids: set[uuid.UUID] = set()

    member_ids_stmt = (
        select(Conversation.id)
        .join(Conversation.members)
        .where(ConversationMember.user_id == user_id, Conversation.deleted_at.is_(None))
        .distinct()
    )
    conversation_ids.update(
        conversation_id for conversation_id in db.scalars(member_ids_stmt).all() if conversation_id is not None
    )

    message_ids_stmt = (
        select(Message.conversation_id).where(Message.sender_id == user_id, Message.deleted_at.is_(None)).distinct()
    )
    conversation_ids.update(
        conversation_id for conversation_id in db.scalars(message_ids_stmt).all() if conversation_id is not None
    )

    created_ids_stmt = (
        select(Conversation.id).where(Conversation.created_by == user_id, Conversation.deleted_at.is_(None)).distinct()
    )
    conversation_ids.update(
        conversation_id for conversation_id in db.scalars(created_ids_stmt).all() if conversation_id is not None
    )

    conversations = [db.get(Conversation, conversation_id) for conversation_id in conversation_ids]
    conversations = [conversation for conversation in conversations if conversation is not None]
    conversations.sort(key=lambda conversation: conversation.created_at, reverse=True)

    results: list[ConversationSummaryResponse] = []
    for conversation in conversations:
        participant_user = None
        if conversation.type == ConversationType.DIRECT:
            other_member_id = next(
                (member.user_id for member in conversation.members if member.user_id != user_id), None
            )
            participant_user = db.get(User, other_member_id) if other_member_id is not None else None

        last_message = (
            db.scalar(
                select(Message)
                .where(Message.conversation_id == conversation.id, Message.deleted_at.is_(None))
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            if conversation.id is not None
            else None
        )

        latest_activity_at = max(
            [conversation.created_at, *([last_message.created_at] if last_message is not None else [])],
            default=conversation.created_at,
        )

        results.append(
            ConversationSummaryResponse(
                id=conversation.id,
                type=conversation.type.value,
                name=conversation.name,
                created_at=conversation.created_at,
                updated_at=latest_activity_at,
                partner=_to_participant(participant_user),
                last_message=(
                    "🎤 Tin nhắn thoại"
                    if (last_message is not None and last_message.type == MessageType.VOICE)
                    else (last_message.content if last_message is not None else None)
                ),
            )
        )

    results.sort(key=lambda item: item.updated_at, reverse=True)
    return results


def get_or_create_direct_conversation(
    db: Session, user_id: uuid.UUID, participant_id: uuid.UUID
) -> ConversationSummaryResponse:
    """Tạo hoặc lấy cuộc chat 1-1 giữa 2 user."""
    if user_id == participant_id:
        raise BadRequestError("Không thể bắt đầu chat với chính mình")

    participant = db.get(User, participant_id)
    if participant is None or not participant.is_active:
        raise NotFoundError("Không tìm thấy người dùng để chat")

    existing_conversation = _find_direct_conversation_for_users(db, user_id, participant_id)
    if existing_conversation is not None:
        return ConversationSummaryResponse(
            id=existing_conversation.id,
            type=existing_conversation.type.value,
            name=existing_conversation.name,
            created_at=existing_conversation.created_at,
            updated_at=_get_latest_activity_at(db, existing_conversation.id, existing_conversation.created_at),
            partner=_to_participant(db.get(User, participant_id)),
            last_message=_get_last_message_content(db, existing_conversation.id),
        )

    conversation = Conversation(type=ConversationType.DIRECT, created_by=user_id)
    db.add(conversation)
    db.flush()

    db.add(ConversationMember(conversation_id=conversation.id, user_id=user_id, joined_at=datetime.now(UTC)))
    db.add(ConversationMember(conversation_id=conversation.id, user_id=participant_id, joined_at=datetime.now(UTC)))
    db.commit()
    db.refresh(conversation)

    return ConversationSummaryResponse(
        id=conversation.id,
        type=conversation.type.value,
        name=conversation.name,
        created_at=conversation.created_at,
        updated_at=conversation.created_at,
        partner=_to_participant(participant),
        last_message=None,
    )


def create_group_conversation(
    db: Session, user_id: uuid.UUID, member_ids: list[uuid.UUID], name: str | None = None
) -> ConversationSummaryResponse:
    """Tạo cuộc chat nhóm với danh sách thành viên."""
    if not member_ids or len(member_ids) < 2:
        raise BadRequestError("Chọn ít nhất 2 người để tạo nhóm chat")

    user_ids = set(member_ids)
    user_ids.add(user_id)

    participants = db.scalars(select(User).where(User.id.in_(list(user_ids)), User.is_active.is_(True))).all()
    if len(participants) != len(user_ids):
        raise NotFoundError("Có người dùng không tồn tại hoặc đã bị vô hiệu hóa")

    if name is None or name.strip() == "":
        participant_names = [user.full_name for user in participants if user.id != user_id]
        if len(participant_names) == 2:
            name = f"Nhóm {participant_names[0]} & {participant_names[1]}"
        elif len(participant_names) > 2:
            name = f"Nhóm {participant_names[0]}, {participant_names[1]} và {len(participant_names) - 2} người khác"
        else:
            name = "Nhóm chat"

    conversation = Conversation(type=ConversationType.GROUP, name=name, created_by=user_id)
    db.add(conversation)
    db.flush()

    now = datetime.now(UTC)
    for member_id in user_ids:
        db.add(ConversationMember(conversation_id=conversation.id, user_id=member_id, joined_at=now))

    db.commit()
    db.refresh(conversation)

    return ConversationSummaryResponse(
        id=conversation.id,
        type=conversation.type.value,
        name=conversation.name,
        created_at=conversation.created_at,
        updated_at=conversation.created_at,
        partner=None,
        last_message=None,
    )


def get_group_members(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> ConversationMembersResponse:
    conversation = _get_group_conversation_for_user(db, user_id, conversation_id)
    return _to_members_response(db, conversation, user_id)


def add_group_member(
    db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, member_id: uuid.UUID
) -> ConversationMembersResponse:
    conversation = _get_group_conversation_for_user(db, user_id, conversation_id)
    _ensure_can_manage_members(conversation, user_id)

    member = db.get(User, member_id)
    if member is None or not member.is_active:
        raise NotFoundError("Không tìm thấy người dùng để thêm vào nhóm")
    if any(existing.user_id == member_id for existing in conversation.members):
        raise ConflictError("Người dùng này đã là thành viên của nhóm")

    db.add(ConversationMember(conversation_id=conversation.id, user_id=member_id, joined_at=datetime.now(UTC)))
    db.commit()
    db.refresh(conversation)
    return _to_members_response(db, conversation, user_id)


def remove_group_member(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, member_id: uuid.UUID) -> None:
    conversation = _get_group_conversation_for_user(db, user_id, conversation_id)
    _ensure_can_manage_members(conversation, user_id)
    if member_id == user_id:
        raise BadRequestError("Người tạo nhóm không thể tự xóa mình")

    membership = next((member for member in conversation.members if member.user_id == member_id), None)
    if membership is None:
        raise NotFoundError("Người dùng không phải thành viên của nhóm")

    db.delete(membership)
    db.commit()


def get_messages_for_conversation(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> list[MessageResponse]:
    """Lấy lịch sử tin nhắn của 1 cuộc trò chuyện."""
    conversation = _get_conversation_for_user(db, user_id, conversation_id)
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.deleted_at.is_(None))
        .order_by(Message.created_at.asc())
    ).all()

    return [_to_message_response(db, message) for message in messages]


def create_message(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: SendMessageRequest,
) -> MessageResponse:
    """Lưu tin nhắn text mới vào database."""

    conversation = _get_conversation_for_user(
        db,
        user_id,
        conversation_id,
    )

    if payload.type.lower() != MessageType.TEXT.value:
        raise BadRequestError("Endpoint này chỉ dùng để gửi tin nhắn văn bản")

    content = payload.content.strip()

    if not content:
        raise BadRequestError("Nội dung tin nhắn không được để trống")

    message = Message(
        conversation_id=conversation.id,
        sender_id=user_id,
        sender_role=MessageSenderRole.USER,
        type=MessageType.TEXT,
        content=content,
    )

    db.add(message)
    db.commit()
    db.refresh(message)

    return _to_message_response(db, message)


def _sanitize_voice_filename(name: str) -> str:
    """Làm sạch tên người dùng để dùng làm tên file trên R2."""

    cleaned = name.strip()

    cleaned = re.sub(
        r"[^\w\-]+",
        "_",
        cleaned,
        flags=re.UNICODE,
    )

    cleaned = cleaned.strip("_")

    if not cleaned:
        return "user"

    return cleaned[:100]


def create_voice_message(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    audio_data: bytes,
    content_type: str,
    duration_sec: int,
) -> MessageResponse:
    """Upload voice lên R2 và lưu metadata message vào database.

    R2 object key:
    mesvoice/{user_id}/{conversation_id}/{message_id}/{username}.{extension}
    """

    conversation = _get_conversation_for_user(
        db,
        user_id,
        conversation_id,
    )

    if not audio_data:
        raise BadRequestError("File ghi âm rỗng")

    allowed_content_types = {
        "audio/webm": "webm",
        "audio/webm;codecs=opus": "webm",
        "audio/mp4": "m4a",
        "audio/mpeg": "mp3",
        "audio/ogg": "ogg",
        "audio/ogg;codecs=opus": "ogg",
    }

    normalized_content_type = (content_type or "").lower().strip()

    extension = allowed_content_types.get(normalized_content_type)

    if extension is None:
        base_content_type = normalized_content_type.split(";", 1)[0]

        extension = allowed_content_types.get(base_content_type)

        normalized_content_type = base_content_type

    if extension is None:
        raise BadRequestError("Định dạng âm thanh không được hỗ trợ")

    if duration_sec < 1:
        raise BadRequestError("Thời lượng ghi âm phải lớn hơn 0 giây")

    if duration_sec > 300:
        raise BadRequestError("Tin nhắn thoại không được dài quá 5 phút")

    # Lấy thông tin người gửi.
    sender = db.get(
        User,
        user_id,
    )

    if sender is None:
        raise NotFoundError("Không tìm thấy người gửi")

    sender_name = sender.full_name or sender.email.split("@")[0] or "user"

    safe_sender_name = _sanitize_voice_filename(sender_name)

    # Sinh trước message ID để dùng đồng thời
    # cho database và đường dẫn R2.
    message_id = uuid.uuid4()

    object_key = f"mesvoice/{user_id}/{conversation.id}/{message_id}/{safe_sender_name}.{extension}"

    storage = get_storage_service()

    uploaded = False

    try:
        storage.upload_file(
            file_obj=BytesIO(audio_data),
            object_key=object_key,
            content_type=(normalized_content_type or "application/octet-stream"),
        )

        uploaded = True

        audio_job = AudioJob(
            user_id=user_id,
            title=f"Voice chat - {sender_name}"[:255],
            status=AudioJobStatus.PENDING,
            source_object_key=object_key,
            file_size_bytes=len(audio_data),
            duration_sec=duration_sec,
            progress_stage="đang chờ trong hàng đợi",
        )
        db.add(audio_job)
        db.flush()

        message = Message(
            id=message_id,
            conversation_id=conversation.id,
            sender_id=user_id,
            sender_role=MessageSenderRole.USER,
            type=MessageType.VOICE,
            content=None,
            audio_object_key=object_key,
            audio_duration_sec=duration_sec,
            audio_job_id=audio_job.id,
        )

        db.add(message)
        db.commit()

    except StorageError as exc:
        db.rollback()

        raise ExternalServiceError("Không thể upload file ghi âm lên Cloudflare R2") from exc

    except Exception:
        db.rollback()

        if uploaded:
            try:
                storage.delete_file(object_key)

            except StorageError:
                logger.exception(
                    "Không thể xóa file R2 sau khi lưu database thất bại: %s",
                    object_key,
                )

        raise

    # Từ đây message + AudioJob đã commit. Queue lỗi không được xoá file R2 hay làm mất
    # tin nhắn người dùng vừa gửi; helper sẽ đánh dấu job=error để frontend hiển thị.
    _enqueue_voice_audio_job(db, audio_job)
    db.refresh(message)
    return _to_message_response(db, message)


def _enqueue_voice_audio_job(db: Session, job: AudioJob) -> None:
    """Queue the shared STT + summary pipeline without making message delivery fail."""
    from src.services.audio_pipeline_service import process_audio_job

    settings = get_settings()
    try:
        rq_job = get_queue().enqueue(
            process_audio_job,
            job.id,
            retry=Retry(max=settings.rq_max_retry, interval=[30, 120]),
        )
    except RedisError as exc:
        logger.exception("Không thể enqueue voice message audio_job %s", job.id)
        job.status = AudioJobStatus.ERROR
        job.progress_stage = None
        job.error_message = f"Hàng đợi xử lý chưa sẵn sàng: {exc}"[:2000]
        db.commit()
        return

    job.rq_job_id = rq_job.id
    job.status = AudioJobStatus.PROCESSING
    job.progress_stage = "đang chờ trong hàng đợi"
    job.error_message = None
    db.commit()


def _find_direct_conversation_for_users(
    db: Session, user_id: uuid.UUID, participant_id: uuid.UUID
) -> Conversation | None:
    """Tìm cuộc chat 1-1 giữa 2 user, tránh tạo trùng khi người dùng đã có hội thoại với nhau."""
    matching_ids_stmt = (
        select(Conversation.id)
        .join(Conversation.members)
        .where(
            Conversation.type == ConversationType.DIRECT,
            Conversation.deleted_at.is_(None),
            ConversationMember.user_id.in_([user_id, participant_id]),
        )
        .group_by(Conversation.id)
        .having(func.count(func.distinct(ConversationMember.user_id)) == 2)
    )

    conversation_id = db.scalar(matching_ids_stmt)
    if conversation_id is None:
        return None
    return db.get(Conversation, conversation_id)


def _get_last_message_content(
    db: Session,
    conversation_id: uuid.UUID | None,
) -> str | None:
    if conversation_id is None:
        return None

    last_message = _get_last_message(
        db,
        conversation_id,
    )

    if last_message is None:
        return None

    if last_message.type == MessageType.VOICE:
        return "🎤 Tin nhắn thoại"

    return last_message.content


def _get_latest_activity_at(db: Session, conversation_id: uuid.UUID | None, fallback: datetime) -> datetime:
    if conversation_id is None:
        return fallback
    last_message = _get_last_message(db, conversation_id)
    if last_message is None:
        return fallback
    return max(fallback, last_message.created_at)


def _get_last_message(db: Session, conversation_id: uuid.UUID | None) -> Message | None:
    if conversation_id is None:
        return None
    return db.scalar(
        select(Message)
        .where(Message.conversation_id == conversation_id, Message.deleted_at.is_(None))
        .order_by(Message.created_at.desc())
        .limit(1)
    )


def _moc_audio_theo_fact(db: Session, fact_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int | None, int | None]]:
    """Mốc audio sớm nhất của mỗi fact — trích nguồn cho UI chat."""
    if not fact_ids:
        return {}
    rows = db.scalars(
        select(Citation)
        .where(
            Citation.claim_type == ClaimType.FACT,
            Citation.claim_id.in_(fact_ids),
        )
        .order_by(Citation.start_ms)
    ).all()
    mocs: dict[uuid.UUID, tuple[int | None, int | None]] = {}
    for row in rows:
        if row.claim_id in mocs or row.start_ms is None:
            continue
        mocs[row.claim_id] = (row.start_ms, row.end_ms)
    return mocs


def _get_conversation_for_user(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation:
    stmt = (
        select(Conversation)
        .join(Conversation.members)
        .where(Conversation.id == conversation_id, ConversationMember.user_id == user_id)
    )
    conversation = db.scalar(stmt)
    if conversation is None:
        raise NotFoundError("Không tìm thấy cuộc trò chuyện")
    return conversation


def _get_audio_job_for_user(db: Session, user_id: uuid.UUID, job_id: uuid.UUID) -> AudioJob:
    """404 (không phải 403) nếu file không thuộc user — cùng lý do đã dùng ở
    `voice_service._lay_job_cua_toi`/`fact_service.lay_fact_cua_toi`."""
    job = db.get(AudioJob, job_id)
    if job is None or job.user_id != user_id:
        raise NotFoundError("Không tìm thấy file")
    return job


def lay_audio_job_trong_hoi_thoai(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> AudioJob:
    """Cho chủ job hoặc thành viên hội thoại chứa voice message xem; ngoài ra trả 404."""
    job = db.get(AudioJob, job_id)
    if job is None:
        raise NotFoundError("Không tìm thấy file")
    if job.user_id == user_id:
        return job

    linked_message = db.scalar(
        select(Message.id)
        .join(
            ConversationMember,
            ConversationMember.conversation_id == Message.conversation_id,
        )
        .where(
            Message.audio_job_id == job_id,
            Message.deleted_at.is_(None),
            ConversationMember.user_id == user_id,
        )
        .limit(1)
    )
    if linked_message is None:
        raise NotFoundError("Không tìm thấy file")
    return job


def _lay_voice_message(db: Session, message_id: uuid.UUID) -> Message:
    message = db.get(Message, message_id)
    if message is None:
        raise NotFoundError("Không tìm thấy tin nhắn voice")
    if message.type != MessageType.VOICE or message.audio_job_id is None:
        raise BadRequestError("Tin nhắn này không phải tin nhắn voice đã xử lý")
    return message


def _voice_insight_response(
    db: Session,
    message: Message,
    job: AudioJob,
) -> VoiceMessageInsightResponse:
    items = list(
        db.scalars(select(SummaryItem).where(SummaryItem.job_id == job.id).order_by(SummaryItem.order_index)).all()
    )
    item_ids = [item.id for item in items]
    citations_by_item: dict[uuid.UUID, list[CitationItem]] = {}
    if item_ids:
        citation_rows = list(
            db.scalars(
                select(Citation)
                .where(
                    Citation.claim_type == ClaimType.SUMMARY_ITEM,
                    Citation.claim_id.in_(item_ids),
                )
                .order_by(Citation.created_at, Citation.id)
            ).all()
        )
        segment_ids = {
            row.source_id for row in citation_rows if row.source_type == CitationSourceType.TRANSCRIPT_SEGMENT
        }
        raw_by_segment = {
            segment_id: text_raw
            for segment_id, text_raw in db.execute(
                select(TranscriptSegment.id, TranscriptSegment.text_raw).where(TranscriptSegment.id.in_(segment_ids))
            ).all()
        }
        for row in citation_rows:
            citations_by_item.setdefault(row.claim_id, []).append(
                CitationItem(
                    quote=row.quote,
                    text_raw=raw_by_segment.get(row.source_id),
                    start_ms=row.start_ms,
                    end_ms=row.end_ms,
                )
            )

    summary_items = [
        VoiceSummaryItem(
            order_index=item.order_index,
            topic=item.topic,
            content=item.content,
            confidence=item.confidence,
            citations=citations_by_item.get(item.id, []),
        )
        for item in items
    ]
    status_value = job.status.value if hasattr(job.status, "value") else str(job.status)
    return VoiceMessageInsightResponse(
        message_id=message.id,
        audio_job_id=job.id,
        status=status_value,
        progress_stage=job.progress_stage,
        transcript=message.content,
        summary=job.summary_text,
        summary_items=summary_items,
        error=job.error_message,
        can_ask=bool((message.content or "").strip() or (job.summary_text or "").strip()),
    )


def get_voice_message_insight(
    db: Session,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
) -> VoiceMessageInsightResponse:
    message = _lay_voice_message(db, message_id)
    job = lay_audio_job_trong_hoi_thoai(db, user_id, message.audio_job_id)
    return _voice_insight_response(db, message, job)


def _enqueue_voice_insight_job(
    db: Session,
    job: AudioJob,
    worker: Callable[[uuid.UUID], None],
) -> None:
    """Enqueue trước rồi mới ghi trạng thái để tránh job kẹt processing khi Redis lỗi."""
    settings = get_settings()
    try:
        rq_job = get_queue().enqueue(
            worker,
            job.id,
            retry=Retry(max=settings.rq_max_retry, interval=[30, 120]),
        )
    except RedisError as exc:
        raise ExternalServiceError("Hàng đợi xử lý chưa sẵn sàng. Khởi động Redis rồi thử lại.") from exc

    job.rq_job_id = rq_job.id
    job.status = AudioJobStatus.PROCESSING
    job.progress_stage = "đang chờ trong hàng đợi"
    job.error_message = None
    db.commit()


def request_voice_message_insight(
    db: Session,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    force: bool = False,
) -> VoiceMessageInsightResponse:
    message = _lay_voice_message(db, message_id)
    job = lay_audio_job_trong_hoi_thoai(db, user_id, message.audio_job_id)

    has_summary = (
        job.summary_text is not None
        or db.scalar(select(SummaryItem.id).where(SummaryItem.job_id == job.id).limit(1)) is not None
    )
    if has_summary and not force:
        return _voice_insight_response(db, message, job)
    if job.status == AudioJobStatus.PROCESSING:
        return _voice_insight_response(db, message, job)

    has_transcript = (
        db.scalar(select(TranscriptSegment.id).where(TranscriptSegment.job_id == job.id).limit(1)) is not None
    )
    if has_transcript or force:
        from src.services.audio_pipeline_service import summarize_job

        worker = summarize_job
    else:
        from src.services.audio_pipeline_service import process_audio_job

        worker = process_audio_job

    _enqueue_voice_insight_job(db, job, worker)
    return _voice_insight_response(db, message, job)


def _lay_citation_theo_fact(db: Session, fact_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[CitationItem]]:
    """Gom bằng chứng (quote + start_ms/end_ms để nghe lại audio gốc) của nhiều fact trong
    1 query — tránh N+1, giống hệt cách `voice_service.get_summary()` đã làm cho
    `SummaryItem`. FE dùng `start_ms`/`end_ms` này với `audio_job_id` trên `FactHit` để phát
    đúng đoạn qua `GET /voice/jobs/{id}/audio-url`."""
    if not fact_ids:
        return {}

    rows = db.scalars(
        select(Citation)
        .where(Citation.claim_type == ClaimType.FACT, Citation.claim_id.in_(fact_ids))
        .order_by(Citation.start_ms)
    ).all()

    id_doan = {r.source_id for r in rows if r.source_type == CitationSourceType.TRANSCRIPT_SEGMENT and r.source_id}
    goc_theo_doan: dict[uuid.UUID, str | None] = {}
    if id_doan:
        goc_theo_doan = {
            sid: raw
            for sid, raw in db.execute(
                select(TranscriptSegment.id, TranscriptSegment.text_raw).where(TranscriptSegment.id.in_(id_doan))
            ).all()
        }

    ket_qua: dict[uuid.UUID, list[CitationItem]] = {}
    for row in rows:
        ket_qua.setdefault(row.claim_id, []).append(
            CitationItem(
                quote=row.quote,
                text_raw=goc_theo_doan.get(row.source_id),
                start_ms=row.start_ms,
                end_ms=row.end_ms,
                source_type=row.source_type,
                source_id=row.source_id,
            )
        )
    return ket_qua


def gom_nguon_bang_chung(hits, citation_theo_fact: dict[uuid.UUID, list[CitationItem]]) -> list[SourceCard]:
    """Gom citation của NHIỀU fact thành danh sách vị trí bằng chứng DUY NHẤT.

    Khoá gom là `(source_type, source_id)` — danh tính bản ghi nguồn. Cố ý KHÔNG dùng:

    - nội dung/độ giống nhau của text: hai lượt nói khác nhau có thể trùng chữ;
    - mốc hiển thị MM:SS: 06:13,050 và 06:13,850 cùng hiện "06:13" nhưng là hai đoạn khác.

    Citation không có `source_id` (bản ghi cũ) được giữ RIÊNG từng cái thay vì gộp chung vào
    một rổ — thà hiện thừa thẻ còn hơn nhập nhằng hai bằng chứng thật thành một.
    """
    theo_nguon: dict[tuple, dict] = {}
    for thu_tu, hit in enumerate(hits):
        for vi_tri, citation in enumerate(citation_theo_fact.get(hit.id, [])):
            if citation.source_id is not None:
                khoa = (citation.source_type, citation.source_id)
            else:
                khoa = ("__khong_co_nguon__", hit.id, vi_tri)

            nhom = theo_nguon.get(khoa)
            if nhom is None:
                theo_nguon[khoa] = {
                    "source_type": citation.source_type,
                    "source_id": citation.source_id,
                    "type": hit.type,
                    "quote": citation.quote,
                    "text_raw": citation.text_raw,
                    "start_ms": citation.start_ms,
                    "end_ms": citation.end_ms,
                    "audio_job_id": getattr(hit, "audio_job_id", None),
                    "fact_ids": [hit.id],
                    "thu_tu": thu_tu,
                }
                continue

            # Cùng một nguồn nhưng các fact trích khoảng lệch nhau đôi chút -> lấy HỢP tối
            # thiểu, đủ nghe trọn bằng chứng mà không phát lan sang đoạn khác.
            nhom["start_ms"] = min(nhom["start_ms"], citation.start_ms)
            nhom["end_ms"] = max(nhom["end_ms"], citation.end_ms)
            if nhom["text_raw"] is None:
                nhom["text_raw"] = citation.text_raw
            if hit.id not in nhom["fact_ids"]:
                nhom["fact_ids"].append(hit.id)
            if nhom["audio_job_id"] is None:
                nhom["audio_job_id"] = getattr(hit, "audio_job_id", None)

    return [
        SourceCard(
            source_type=nhom["source_type"],
            source_id=nhom["source_id"],
            type=nhom["type"],
            # Ưu tiên lời nói GỐC: thẻ này đại diện cho NGUỒN, không phải cho câu fact do LLM
            # diễn đạt lại. Không có text gốc thì mới lùi về `quote`.
            quote=(nhom["text_raw"] or nhom["quote"]),
            text_raw=nhom["text_raw"],
            start_ms=nhom["start_ms"],
            end_ms=nhom["end_ms"],
            audio_job_id=nhom["audio_job_id"],
            fact_ids=nhom["fact_ids"],
        )
        for nhom in sorted(
            theo_nguon.values(),
            key=lambda n: (n["start_ms"], n["end_ms"], n["thu_tu"]),
        )
    ]


def _get_group_conversation_for_user(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation:
    conversation = _get_conversation_for_user(db, user_id, conversation_id)
    if conversation.type != ConversationType.GROUP:
        raise BadRequestError("Chỉ có thể quản lý thành viên của nhóm chat")
    return conversation


def _ensure_can_manage_members(conversation: Conversation, user_id: uuid.UUID) -> None:
    if conversation.created_by != user_id:
        raise ForbiddenError("Chỉ người tạo nhóm mới có thể quản lý thành viên")


def _to_members_response(db: Session, conversation: Conversation, user_id: uuid.UUID) -> ConversationMembersResponse:
    members = [
        participant
        for participant in (_to_participant(db.get(User, membership.user_id)) for membership in conversation.members)
        if participant is not None
    ]
    members.sort(key=lambda member: member.full_name.casefold())
    return ConversationMembersResponse(
        members=members,
        can_manage_members=conversation.created_by == user_id,
        manager_id=conversation.created_by,
    )


def _to_participant(user: User | None) -> ConversationParticipantResponse | None:
    if user is None:
        return None
    return ConversationParticipantResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        avatar_url=user.avatar_url,
        role=user.role.value,
    )


def _to_message_response(
    db: Session,
    message: Message,
) -> MessageResponse:
    sender_user = db.get(User, message.sender_id) if message.sender_id is not None else None

    audio_url: str | None = None

    if message.type == MessageType.VOICE and message.audio_object_key:
        try:
            storage = get_storage_service()
            audio_url = storage.create_download_url(message.audio_object_key)
        except StorageError as exc:
            logger.exception(
                "Không thể tạo presigned URL cho voice message %s",
                message.id,
            )

            raise ExternalServiceError("Không thể tạo đường dẫn phát file ghi âm") from exc

    audio_job = db.get(AudioJob, message.audio_job_id) if message.audio_job_id else None

    return MessageResponse(
        id=message.id,
        conversation_id=message.conversation_id,
        sender_id=message.sender_id,
        sender_role=message.sender_role.value,
        type=message.type.value,
        content=message.content,
        audio_url=audio_url,
        audio_duration_sec=message.audio_duration_sec,
        audio_job_id=message.audio_job_id,
        voice_processing_status=(audio_job.status.value if audio_job is not None else None),
        voice_summary=(audio_job.summary_text if audio_job is not None else None),
        voice_error=(audio_job.error_message if audio_job is not None else None),
        created_at=message.created_at,
        sender_name=(sender_user.full_name if sender_user is not None else None),
    )
