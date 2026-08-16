"""Biên bản cuộc họp: `contract_templates.document_type` + giá trị `list` cho
`template_field_type`.

Xem docs/planning/minutes_autofill_plan.md §3.

HAI CẢNH BÁO VỀ `downgrade()` — đọc trước khi rollback:

1. `ALTER TYPE ... ADD VALUE` KHÔNG THỂ HOÀN TÁC. Postgres không có `DROP VALUE`; cách duy
   nhất là tạo type mới rồi đổi kiểu cột — thao tác nặng, khoá bảng, và sẽ VỠ nếu còn hàng
   nào đang mang giá trị `'list'`. Vì vậy `downgrade()` chỉ gỡ cột `document_type` và ghi log
   cảnh báo, CỐ Ý để lại giá trị `'list'` trong ENUM. Để lại một giá trị thừa trong ENUM là
   vô hại (không code nào sinh ra nó sau khi rollback); ép gỡ mới là thứ gây mất dữ liệu.

2. `ALTER TYPE ... ADD VALUE` KHÔNG chạy được trong transaction block của Alembic. Bắt buộc
   bọc `op.get_context().autocommit_block()`, nếu không sẽ nhận:
   "ALTER TYPE ... cannot run inside a transaction block".

SQLite (dùng trong test) không có ENUM type gốc: `sa.Enum` ở đó chỉ là `VARCHAR`, và từ
SQLAlchemy 1.4 `create_constraint` mặc định `False` nên KHÔNG có CHECK constraint nào chặn
giá trị mới. Do đó bước ALTER TYPE được bỏ qua hẳn trên SQLite — không phải "chưa hỗ trợ" mà
là không có việc gì để làm.

Revision ID: c7d8e9f0a1b2
Revises: b6c7d8e9f0a1
Create Date: 2026-08-16 09:00:00.000000

"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: str | Sequence[str] | None = "b6c7d8e9f0a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    # server_default='contract' (KHÔNG phải 'minutes'): mẫu đã upload trước tính năng này đều
    # là mẫu hợp đồng, phải tiếp tục chạy qua `FieldMapper` y như cũ. Mặc định 'minutes' chỉ
    # áp cho mẫu TẠO MỚI, và đặt ở tầng Python (`ContractTemplate.document_type`), không ở DB.
    op.add_column(
        "contract_templates",
        sa.Column(
            "document_type",
            sa.String(length=32),
            nullable=False,
            server_default="contract",
        ),
    )

    if op.get_bind().dialect.name != "postgresql":
        return

    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE template_field_type ADD VALUE IF NOT EXISTS 'list'")


def downgrade() -> None:
    op.drop_column("contract_templates", "document_type")

    if op.get_bind().dialect.name == "postgresql":
        logger.warning(
            "downgrade c7d8e9f0a1b2: giá trị 'list' vẫn còn trong ENUM template_field_type — "
            "Postgres không hỗ trợ gỡ giá trị ENUM. Vô hại: sau rollback không code nào sinh "
            "ra giá trị này nữa. Nếu THẬT SỰ cần gỡ, phải tạo type mới + đổi kiểu cột thủ công "
            "và bảo đảm không hàng nào đang mang giá trị 'list'."
        )
