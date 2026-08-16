"""PR2 tính năng hợp đồng: `contract_templates` + `template_fields`.

Mẫu `.docx` người dùng upload (Jinja2 `{{field_key}}`, xem `TemplateFieldParser`) + các biến
đã nhận diện được trong mẫu đó. Xem docs/planning/contract_autofill_plan.md §0/§3.

`filled_documents`/`filled_document_fields`/`filled_document_field_candidates` (điền giá trị,
Top-5 gợi ý, xuất file) thuộc PR3 — CHƯA tạo ở migration này.

Revision ID: a1b2c3d4e5f6
Revises: f1a2b3c4d5e6
Create Date: 2026-08-15 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# `sa.Enum` (dialect-agnostic, đúng cách các migration trước dùng — vd 8a9d1cf05581) chứ
# không phải `postgresql.ENUM`: bản Postgres-riêng sẽ lỗi khi test chạy trên SQLite.
# Định nghĩa 1 lần, dùng lại ở cả upgrade/downgrade — tránh gõ lại danh sách giá trị 2 nơi.
#
# BÀI HỌC THẬT (đã vỡ 2 lần trên Neon, SQLite không bắt được vì không có ENUM type gốc để
# đụng độ) — ĐỪNG gọi `.create(bind, checkfirst=True)` cho type dùng trong cột của
# `op.create_table()`: bản thân `create_table()` ĐÃ TỰ TẠO type đó (mặc định
# `create_type=True`), gọi tay trước là THỪA và gây `CREATE TYPE` chạy 2 lần -> collision.
# Đã thử vá bằng `create_type=False` trên cột — KHÔNG ăn thua, vì cờ đó không truyền qua
# được bước SQLAlchemy tự "adapt" `sa.Enum` (dialect-agnostic) sang `postgresql.ENUM` (native)
# lúc build DDL thật (đọc source `named_types.py::adapt_emulated_to_native` xác nhận). Cách
# ĐÚNG — cũng là cách `8a9d1cf05581` (migration đầu tiên của repo) đã làm cho
# `user_role`/`audio_job_status`/...: không gọi `.create()` tay ở đâu cả, để nguyên
# `sa.Enum(...)` trong cột, `create_table()` tự lo hết trong 1 bước.
_TEMPLATE_STATUS = sa.Enum(
    "uploaded", "parsed", "failed", name="contract_template_status"
)
_FIELD_TYPE = sa.Enum(
    "text", "date", "currency", "number", name="template_field_type"
)


def upgrade() -> None:
    op.create_table(
        "contract_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_object_key", sa.Text(), nullable=False),
        sa.Column(
            "status",
            _TEMPLATE_STATUS,
            nullable=False,
            server_default="uploaded",
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_contract_templates_user_created",
        "contract_templates",
        ["user_id", "created_at"],
    )

    op.create_table(
        "template_fields",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("field_key", sa.String(length=255), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column(
            "field_type",
            _FIELD_TYPE,
            nullable=False,
            server_default="text",
        ),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["template_id"], ["contract_templates.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "template_id", "field_key", name="uq_template_fields_key"
        ),
    )


def downgrade() -> None:
    op.drop_table("template_fields")
    op.drop_index(
        "ix_contract_templates_user_created", table_name="contract_templates"
    )
    op.drop_table("contract_templates")

    bind = op.get_bind()
    _FIELD_TYPE.drop(bind, checkfirst=True)
    _TEMPLATE_STATUS.drop(bind, checkfirst=True)
