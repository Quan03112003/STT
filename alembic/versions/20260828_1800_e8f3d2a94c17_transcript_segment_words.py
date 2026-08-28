"""Lưu từng từ kèm xác suất cho HITL #1 (tô đỏ đúng chữ nghe sai).

Trước đây worker STT tính `min()` xác suất các từ trong một turn, giữ lại đúng con số đó
(`transcript_segments.confidence`) rồi **vứt bỏ danh sách từ**. Hệ quả trên màn HITL: một
đoạn dài trung bình 87 từ (dài nhất 397 từ) chỉ được gắn một nhãn "0%", người dùng phải dò
bằng mắt xem từ nào sai.

Dữ liệu từng từ vốn ĐÃ đi từ Modal về backend (`modal_app.py` yield `words`,
`stt_modal.py` nhận ở `raw_words`), chỉ là không ai lưu xuống. Cột này lưu lại nó.

Kiểu JSONB chứ không phải bảng riêng: mảng từ luôn đọc/ghi trọn gói cùng một đoạn, không
bao giờ truy vấn riêng lẻ hay join, nên tách bảng chỉ thêm join mà không được gì. Một đoạn
~90 từ ≈ 6 KB JSON.

NULL = đoạn transcribe trước khi có cột này (hoặc nhánh fallback không có xác suất từ) —
KHÔNG backfill được vì dữ liệu gốc đã mất; frontend lùi về tô cả đoạn như cũ. Cùng triết lý
`confidence IS NULL`: thiếu tín hiệu thì bỏ qua, không suy diễn.

Revision ID: e8f3d2a94c17
Revises: f7a8b9c0d1e2
Create Date: 2026-08-28 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e8f3d2a94c17"
down_revision: str | Sequence[str] | None = "f7a8b9c0d1e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # JSONB trên Postgres; SQLite (test) không có JSONB nên lùi về JSON thường.
    op.add_column(
        "transcript_segments",
        sa.Column(
            "words",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("transcript_segments", "words")
