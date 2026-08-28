"""Schema (DTO) của domain "chat".

QUY ƯỚC:
- Mỗi domain 1 file: `chat.py`, `user.py`, `voice.py`... KHÔNG dồn hết vào 1 file.
- Tên class: `<Việc>Request` cho input, `<Việc>Response` cho output.
- Luôn có `Field(..., description=...)` — mô tả này hiện thẳng lên Swagger UI (/docs).
- File trong `models/` KHÔNG được import từ `api/` hay `services/` (tránh import vòng).
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from src.models.voice import CitationItem


class ChatTurnRequest(BaseModel):
    """Một lượt trong khung chat AI ở phía client.

    Panel AI (`AICompanion`, `FileJobChat`) KHÔNG lưu lượt hỏi/đáp của chính nó xuống DB —
    chúng chỉ sống trong state React. Nên nếu không gửi kèm lên đây thì server không có cách
    nào biết lượt trước nói gì, và QueryRewriter mất sạch ngữ cảnh để giải đại từ.

    `role` là enum đóng chứ không phải chuỗi tự do: server tự dựng nhãn `user:`/`ai:`, client
    không được tự viết nhãn vào prompt.
    """

    role: Literal["user", "ai"] = Field(..., description="user | ai")
    content: str = Field(..., max_length=4000, description="Nội dung lượt nói")


class ChatRequest(BaseModel):
    message: str = Field(
        ...,
        min_length=1,
        max_length=5000,
        description="Tin nhắn từ user",
    )
    history: list[ChatTurnRequest] = Field(
        default_factory=list,
        max_length=20,
        description=(
            "Các lượt gần nhất của CHÍNH khung chat AI này, cũ trước mới sau. Chỉ dùng làm "
            "ngữ cảnh cho QueryRewriter giải đại từ; không đưa vào prompt trả lời và không "
            "nới quyền đọc fact. Trống = giữ hành vi cũ (lấy lịch sử từ DB nếu có)."
        ),
    )
    conversation_id: uuid.UUID | None = Field(
        default=None,
        description="Phạm vi hội thoại để lọc fact (ACL). Trống = toàn bộ fact user được xem.",
    )
    job_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Chat theo file (voice job) — CHỈ dùng fact trích từ đúng file này, bỏ qua "
            "conversation_id nếu cả hai cùng gửi. Trống = không giới hạn theo file."
        ),
    )
    meeting_id: uuid.UUID | None = Field(
        default=None,
        description="Chat theo đúng transcript/tóm tắt của một cuộc họp.",
    )


class FactHit(BaseModel):
    id: uuid.UUID = Field(..., description="ID dòng facts")
    type: str = Field(..., description="decision | commitment | open_question | risk | info")
    content: str = Field(..., description="Nội dung sự kiện")
    audio_job_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "ID file MP3 gốc chứa fact này (source_id khi source_type=audio_job) — FE dùng "
            "để gọi GET /voice/jobs/{id}/audio-url rồi phát đúng đoạn theo citations bên dưới. "
            "None khi fact đến từ nguồn khác (tin nhắn...), chưa có audio để nghe lại."
        ),
    )
    citations: list[CitationItem] = Field(
        default_factory=list,
        description="Bằng chứng gốc (quote + mốc thời gian) — có thể nhiều đoạn cho 1 fact.",
    )


class SourceCard(BaseModel):
    """MỘT vị trí bằng chứng duy nhất trong file — nguyên liệu cho panel "Nguồn trong file".

    Vì sao tách khỏi `FactHit`: fact và bằng chứng KHÔNG phải một. Ba fact độc lập
    ("đề nghị rà soát...", "kiến nghị tăng hỗ trợ...", "đề xuất năm 2026...") có thể cùng
    trích một đoạn transcript ở 06:13. Hiển thị theo fact thì người dùng thấy đúng một đoạn
    ghi âm lặp lại ba lần với ba nút "Nghe" giống hệt nhau.

    Gom theo `(source_type, source_id)` — danh tính bản ghi, KHÔNG theo nội dung hay theo mốc
    thời gian hiển thị: 06:13,050 và 06:13,850 cùng hiện "06:13" nhưng có thể là hai bằng
    chứng khác nhau thật.
    """

    source_type: str | None = Field(default=None, description="Loại nguồn bằng chứng")
    source_id: uuid.UUID | None = Field(default=None, description="ID bản ghi nguồn")
    type: str = Field(..., description="Loại của fact đầu tiên trích đoạn này (badge INFO...)")
    quote: str = Field(..., description="Trích đoạn bằng chứng để hiển thị trên thẻ")
    text_raw: str | None = Field(default=None, description="Lời nói gốc PhoWhisper của đoạn")
    start_ms: int = Field(..., description="Mốc bắt đầu để phát lại")
    end_ms: int = Field(..., description="Mốc kết thúc để phát lại")
    audio_job_id: uuid.UUID | None = Field(
        default=None,
        description="File MP3 chứa đoạn này; None thì không có gì để nghe lại.",
    )
    fact_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description=(
            "Các fact cùng dựa trên bằng chứng này. GIỮ NGUYÊN quan hệ nhiều-fact-một-nguồn "
            "để FE hiện được 'N dữ kiện'; KHÔNG có fact nào bị xoá khi gom thẻ."
        ),
    )


class RewriteVariantResponse(BaseModel):
    """Câu viết lại của MỘT backend QueryRewriter.

    Đúng một phần tử có `used=True`: câu thật sự đem đi retrieval.

    Chỉ có nhiều hơn 1 phần tử ở hai trường hợp: bật `QUERY_REWRITER_COMPARE` (phần tử kia
    chạy để đối chiếu, không đổi kết quả), hoặc backend chính lỗi và
    `QUERY_REWRITER_FALLBACK` đã đỡ thay (khi đó `used` nằm ở backend dự phòng).

    KHÔNG còn UI nào hiển thị field này — nó ở lại làm đầu ra máy đọc được cho chế độ so
    sánh và để soi lỗi khi rewriter rơi dự phòng. Bỏ hẳn được, nhưng chỉ khi cũng bỏ chế độ
    so sánh.
    """

    backend: str = Field(..., description="deepseek | modal")
    model: str = Field(..., description="Tên model để hiển thị")
    query: str = Field(..., description="Câu viết lại; backend lỗi thì đây là câu gốc")
    latency_ms: int = Field(..., description="Thời gian gọi model, mili-giây")
    ok: bool = Field(..., description="False = backend lỗi, `query` là câu gốc")
    error: str | None = Field(default=None, description="Lý do lỗi nếu ok=False")
    used: bool = Field(..., description="True = câu này được dùng để truy hồi fact")


class ChatResponse(BaseModel):
    response: str = Field(..., description="Phản hồi từ agent")
    analysis: str = Field(default="", description="Phân tích nội bộ")
    citations: list[FactHit] = Field(
        default_factory=list,
        description="Fact dùng để trả lời, đúng thứ tự [F1], [F2], ...",
    )
    sources: list[SourceCard] = Field(
        default_factory=list,
        description=(
            "Các VỊ TRÍ BẰNG CHỨNG duy nhất, đã gom từ `citations` và sắp theo `start_ms`. "
            "Đây là thứ panel 'Nguồn trong file' nên hiển thị. `citations` ở trên vẫn giữ "
            "nguyên đủ fact cho RAG và cho client cũ."
        ),
    )
    rewrite_variants: list[RewriteVariantResponse] = Field(
        default_factory=list,
        description="Các câu viết lại của từng backend QueryRewriter (chế độ so sánh)",
    )
    rewrite_history: str = Field(
        default="",
        description=(
            "Đúng chuỗi lịch sử đã đưa vào QueryRewriter. Trống nghĩa là rewriter KHÔNG có "
            "ngữ cảnh nào để giải đại từ — đây là lý do phổ biến nhất khiến câu follow-up "
            "bị trả về nguyên văn."
        ),
    )


class ConversationParticipantResponse(BaseModel):
    id: uuid.UUID = Field(..., description="ID người tham gia")
    email: str = Field(..., description="Email người tham gia")
    full_name: str = Field(..., description="Tên hiển thị")
    avatar_url: str | None = Field(
        default=None,
        description="Ảnh đại diện",
    )
    role: str = Field(
        default="user",
        description="Vai trò hệ thống",
    )


class ConversationSummaryResponse(BaseModel):
    id: uuid.UUID = Field(..., description="ID cuộc trò chuyện")
    type: str = Field(
        ...,
        description="Loại hội thoại: direct/group/assistant",
    )
    name: str | None = Field(
        default=None,
        description="Tên nhóm khi có",
    )
    created_at: datetime = Field(..., description="Thời điểm tạo")
    updated_at: datetime = Field(
        ...,
        description="Thời điểm hoạt động gần nhất",
    )
    partner: ConversationParticipantResponse | None = Field(
        default=None,
        description="Người liên hệ trong chat 1-1",
    )
    last_message: str | None = Field(
        default=None,
        description="Tin nhắn gần nhất",
    )


class ConversationMembersResponse(BaseModel):
    members: list[ConversationParticipantResponse] = Field(
        ...,
        description="Danh sách thành viên nhóm",
    )
    can_manage_members: bool = Field(
        ...,
        description="Người gọi có quyền thêm hoặc xóa thành viên",
    )
    manager_id: uuid.UUID | None = Field(
        default=None,
        description="ID người tạo nhóm",
    )


class AddConversationMemberRequest(BaseModel):
    user_id: uuid.UUID = Field(
        ...,
        description="ID người dùng cần thêm vào nhóm",
    )


class CreateConversationRequest(BaseModel):
    participant_id: uuid.UUID | None = Field(
        default=None,
        description="ID người dùng muốn bắt đầu chat riêng",
    )
    member_ids: list[uuid.UUID] | None = Field(
        default=None,
        description="Danh sách thành viên để tạo chat nhóm",
    )
    name: str | None = Field(
        default=None,
        description="Tên nhóm chat khi tạo nhóm",
    )

    @model_validator(mode="after")
    def validate_payload(self) -> "CreateConversationRequest":
        if self.participant_id is None and not self.member_ids:
            raise ValueError("Cần cung cấp participant_id cho chat riêng hoặc member_ids để tạo nhóm")

        return self


class SendMessageRequest(BaseModel):
    content: str = Field(
        ...,
        min_length=1,
        max_length=10000,
        description="Nội dung tin nhắn",
    )
    type: str = Field(
        default="text",
        description="Loại tin nhắn: text",
    )


class MessageResponse(BaseModel):
    id: uuid.UUID = Field(..., description="ID tin nhắn")
    conversation_id: uuid.UUID = Field(
        ...,
        description="ID cuộc trò chuyện",
    )
    sender_id: uuid.UUID | None = Field(
        default=None,
        description="ID người gửi",
    )
    sender_role: str = Field(
        ...,
        description="Vai trò người gửi",
    )
    type: str = Field(
        ...,
        description="Loại tin nhắn: text hoặc voice",
    )
    content: str | None = Field(
        default=None,
        description="Nội dung văn bản hoặc transcript",
    )

    audio_url: str | None = Field(
        default=None,
        description="Presigned URL tạm thời để phát file voice từ R2",
    )
    audio_duration_sec: int | None = Field(
        default=None,
        description="Thời lượng voice tính bằng giây",
    )
    audio_job_id: uuid.UUID | None = Field(
        default=None,
        description="Audio job chạy PhoWhisper/tóm tắt cho voice message",
    )
    voice_processing_status: str | None = Field(
        default=None,
        description="pending | processing | done | error; NULL với tin nhắn text",
    )
    voice_summary: str | None = Field(
        default=None,
        description="Tóm tắt của voice sau khi pipeline hoàn tất",
    )
    voice_error: str | None = Field(
        default=None,
        description="Lỗi xử lý PhoWhisper/tóm tắt nếu có",
    )

    created_at: datetime = Field(
        ...,
        description="Thời điểm gửi",
    )
    sender_name: str | None = Field(
        default=None,
        description="Tên hiển thị người gửi",
    )


class VoiceInsightRequest(BaseModel):
    force: bool = Field(
        default=False,
        description="Chạy lại phần tóm tắt dù kết quả cũ đã tồn tại",
    )


class VoiceSummaryItem(BaseModel):
    order_index: int = Field(..., description="Thứ tự ý trong bản tóm tắt")
    topic: str | None = Field(default=None, description="Chủ đề của ý tóm tắt")
    content: str = Field(..., description="Nội dung ý tóm tắt")
    confidence: float = Field(..., description="Độ tin cậy sau bước Critic")
    citations: list[CitationItem] = Field(
        default_factory=list,
        description="Bằng chứng transcript của ý tóm tắt",
    )


class VoiceMessageInsightResponse(BaseModel):
    message_id: uuid.UUID = Field(..., description="ID tin nhắn voice")
    audio_job_id: uuid.UUID = Field(..., description="Audio job xử lý tin nhắn voice")
    status: str = Field(..., description="pending | processing | done | error")
    progress_stage: str | None = Field(default=None, description="Bước xử lý hiện tại")
    transcript: str | None = Field(default=None, description="Bản ghi được lưu trong tin nhắn")
    summary: str | None = Field(default=None, description="Tóm tắt tổng quan của voice")
    summary_items: list[VoiceSummaryItem] = Field(
        default_factory=list,
        description="Các ý tóm tắt theo thứ tự",
    )
    error: str | None = Field(default=None, description="Lỗi xử lý nếu có")
    can_ask: bool = Field(
        ...,
        description="Có transcript hoặc tóm tắt để hỏi đáp theo đúng voice này",
    )
