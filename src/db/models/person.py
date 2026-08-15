"""Module Person — `persons`: danh tính người nói + vân giọng của họ.

`persons` là "ai đã từng được đánh nhãn giọng nói", TÁCH KHỎI `users` ("ai đăng nhập được
web") — nên không có FK bắt buộc sang `users`: người nói trong file MP3 thường là khách,
chưa từng có tài khoản.

CỐ Ý ĐƠN GIẢN — vân giọng nằm THẲNG trên `persons.embedding`, KHÔNG tách bảng
`speaker_voiceprints` riêng, và KHÔNG có `organizations`/`departments`/
`person_organization_memberships`/`resource_shares`. Hệ quả có chủ đích:

- Mỗi person có ĐÚNG 1 vân giọng → thư ký sửa tên chỉ là UPDATE 1 dòng, không phải dọn
  dòng cũ trong bảng phụ.
- So khớp giọng chạy TOÀN CỤC trên mọi person, không thu hẹp theo tổ chức/phòng ban.
  Đánh đổi: 2 người khác công ty giọng giống nhau CÓ THỂ bị nhận nhầm — chấp nhận được ở
  quy mô hiện tại, và thư ký vẫn sửa tay được. Muốn chặt chẽ hơn thì xem nhánh
  `feature/rbac-organizations-persons` (bản đầy đủ theo docs/architecture/15).
"""

import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from src.db.session import Base, TimestampMixin, uuid_pk

# Speaker embedding — 512 chiều, đúng model đang cấu hình ở
# `settings.diarization_embedding_model`
# (models/diarization/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx,
# ERes2Net-base/3D-Speaker) — verify bằng onnxruntime: output "embedding": [*, 512].
# KHÁC HẲN EMBEDDING_DIM = 1024 của `facts.embedding` (BGE-M3, ai_memory.py) — hai loại
# vector khác nhau hoàn toàn, không dùng chung cột/bảng/index.
SPEAKER_EMBEDDING_DIM = 512
_SpeakerVector = Vector(SPEAKER_EMBEDDING_DIM).with_variant(Text(), "sqlite")


class Person(TimestampMixin, Base):
    __tablename__ = "persons"
    __table_args__ = (Index("ix_persons_full_name", "full_name"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)

    # Nối danh tính giọng nói với tài khoản web. NULL khi người nói là khách chưa từng đăng
    # nhập — đúng lý do `persons` tách khỏi `users` ngay từ đầu. `unique` vì 1 user chỉ ứng
    # với tối đa 1 person.
    #
    # Cột này KHÔNG kéo `organizations`/`departments` quay lại (những bảng đã cố ý bỏ) — nó
    # chỉ là một liên kết 1-1. Module Meeting (`meeting_service._person_id_for_user`) bắt
    # buộc phải có nó để biết tài khoản đăng nhập ứng với person nào khi vào phòng họp.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, unique=True
    )

    # NULL khi person được tạo lúc trích vân giọng thất bại (mạng R2 hỏng, đoạn audio quá
    # ngắn...). Vẫn giữ person để thư ký gán tên được, chỉ là chưa nhận lại được ở file sau.
    embedding: Mapped[list[float] | None] = mapped_column(_SpeakerVector, nullable=True)

    # Số lần `embedding` đã được cộng dồn trung bình chạy (running average) — cần để
    # VoiceprintMatcher._cap_nhat_trung_binh_dong tính đúng trọng số lần cập nhật kế tiếp,
    # KHÔNG dùng để hiển thị UI. 0 = person mới tạo, chưa có embedding hoặc trích thất bại.
    voiceprint_sample_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    # CỐ Ý KHÔNG có `source_segment_id` trỏ ngược sang `transcript_segments`: sẽ tạo vòng
    # khoá ngoại 2 chiều (transcript_segments.speaker_person_id -> persons.id và ngược lại),
    # khiến `create_all`/migration phải dùng `use_alter`. Không cần thiết — muốn biết "slot
    # người nói này trước đó gán cho ai" thì đọc thẳng `TranscriptSegment.speaker_person_id`
    # của chính các dòng đó TRƯỚC khi ghi đè (xem `voiceprint_service`).
