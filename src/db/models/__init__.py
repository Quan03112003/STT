"""Re-export toàn bộ ORM model.

QUAN TRỌNG: Alembic `--autogenerate` chỉ thấy bảng nào đã được import vào `Base.metadata`.
Thêm model mới → nhớ khai báo ở đây.
"""

from src.db.models.agent_telemetry import AgentInvocation
from src.db.models.ai_memory import Citation, Fact, SummaryItem, UserProfile
from src.db.models.audio import (
    TEXT_CLEANED_BY_CURATOR,
    TEXT_CLEANED_BY_HUMAN,
    AudioHighlight,
    AudioJob,
    TranscriptSegment,
)
from src.db.models.chat import Conversation, ConversationMember, Message, MessageSummary
from src.db.models.contract import (
    ContractTemplate,
    FilledDocument,
    FilledDocumentField,
    FilledDocumentFieldCandidate,
    TemplateField,
)
from src.db.models.meeting import Meeting, MeetingInvite, MeetingMessage, MeetingNote, MeetingParticipant
from src.db.models.person import Person
from src.db.models.usage import UsageLog
from src.db.models.user import OAuthAccount, RefreshToken, User

__all__ = [
    # Auth
    "User",
    "OAuthAccount",
    "RefreshToken",
    # Nhắn tin
    "Conversation",
    "ConversationMember",
    "Message",
    "MessageSummary",
    # Tóm tắt MP3
    "AudioJob",
    "TranscriptSegment",
    "TEXT_CLEANED_BY_CURATOR",
    "TEXT_CLEANED_BY_HUMAN",
    "AudioHighlight",
    "SummaryItem",
    # Bộ nhớ AI (trích dẫn + RAG)
    "Citation",
    "Fact",
    "UserProfile",
    # Hợp đồng/biên bản tự động điền
    "ContractTemplate",
    "TemplateField",
    "FilledDocument",
    "FilledDocumentField",
    "FilledDocumentFieldCandidate",
    # Meeting
    "Meeting",
    "MeetingInvite",
    "MeetingParticipant",
    "MeetingNote",
    "MeetingMessage",
    # Danh tính người nói
    "Person",
    # Vận hành
    "UsageLog",
    "AgentInvocation",
]
