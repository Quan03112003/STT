"""Ghi rõ AI hay NGƯỜI viết `transcript_segments.text_cleaned`.

VÌ SAO CẦN CỘT NÀY
Curator (`agents/nodes/curator.py`) và người dùng sửa tay
(`voice_service.update_transcript`) ghi vào CÙNG một cột `text_cleaned`. Sau khi ghi xong,
hệ thống không còn cách nào phân biệt hai tác giả: bằng chứng duy nhất là
`text_raw != text_cleaned`, mà điều kiện đó ĐÚNG với cả hai.

Hệ quả cụ thể trên màn duyệt transcript: người dùng sửa một chữ, tải lại trang, và chính
chữ họ vừa gõ hiện lên màu VÀNG kèm chú thích "Đã được Curator sửa từ ...". UI nói dối về
tác giả, và người duyệt mất niềm tin vào toàn bộ màu vàng.

Màu VÀNG phải có nghĩa chính xác một điều: **AI Curator đã đổi chữ này**.

GIÁ TRỊ
    NULL       — chưa có bản sạch, hoặc dòng cũ không biết tác giả (xem bên dưới)
    "curator"  — Curator (DeepSeek) sinh ra bản sạch này
    "human"    — người dùng tự sửa và lưu

KHÔNG BACKFILL. Dòng lịch sử có `text_cleaned` nhưng ta KHÔNG biết ai viết: có dòng do
Curator, có dòng người dùng đã sửa đè lên, và không có dấu vết nào tách được hai loại.
Đoán bừa "cứ coi là curator" sẽ biến đúng cái bug này thành dữ liệu vĩnh viễn. Để NULL, và
tầng hiển thị coi NULL là "không rõ tác giả -> không tô vàng". Text cũ vẫn hiện bình thường.

Cùng triết lý `confidence IS NULL` / `words IS NULL` của bảng này: thiếu tín hiệu thì bỏ
qua, không suy diễn.

HẠ CẤP: vì đây là merge point, `alembic downgrade -1` báo "Ambiguous walk" (revision này có
HAI cha). Lệnh đúng là nêu tên một trong hai cha — đã kiểm trên SQLite:

    alembic downgrade e8f3d2a94c17

nó chạy `downgrade()` bên dưới (bỏ cột) rồi trả lại đúng hai head như trước.

ĐÂY CŨNG LÀ MERGE POINT. Nhánh migration trước đó đang có HAI head (`e8f3d2a94c17` từ
tính năng word-confidence và `d4e5f6a7b8c9` từ voiceprint suggestions), nên `alembic
upgrade head` không chạy được. Gộp cả hai vào đây để lại đúng MỘT head — không sửa một
dòng nào của hai migration cũ.

Revision ID: b7e41c9a2f38
Revises: e8f3d2a94c17, d4e5f6a7b8c9
Create Date: 2026-08-29 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b7e41c9a2f38"
down_revision: str | Sequence[str] | None = ("e8f3d2a94c17", "d4e5f6a7b8c9")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable, không server_default: NULL mang nghĩa thật ("không rõ / chưa có"), không
    # phải chỗ trống chờ điền. `batch_alter_table` để SQLite (dev/test) cũng chạy được.
    with op.batch_alter_table("transcript_segments") as batch:
        batch.add_column(sa.Column("text_cleaned_by", sa.String(length=16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("transcript_segments") as batch:
        batch.drop_column("text_cleaned_by")
