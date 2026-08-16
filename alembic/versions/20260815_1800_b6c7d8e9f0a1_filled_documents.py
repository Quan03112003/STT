"""PR3 tính năng hợp đồng: `filled_documents`, `filled_document_fields`,
`filled_document_field_candidates`.

Xem docs/planning/contract_autofill_plan.md §3/§5.3. `status`/`source_type` là `String` THUẦN
(KHÔNG `sa.Enum`/`pg_enum`) — quyết định có chủ đích, xem docstring đầu
`src/db/models/contract.py`: migration PR2 (`a1b2c3d4e5f6`) đã vỡ 2 lần thật trên Neon vì
`op.create_table()` tự tạo lại type ENUM đã tồn tại. Không dùng ENUM ở đây thì không có lớp
lỗi đó để mà vỡ — validate giá trị hợp lệ ở tầng Pydantic (`src/models/contract.py`)/service,
đúng cách `Fact.source_type`/`Citation.claim_type` đã làm từ trước.

Revision ID: b6c7d8e9f0a1
Revises: a1b2c3d4e5f6
Create Date: 2026-08-15 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b6c7d8e9f0a1"
down_revision: str | Sequence[str] | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "filled_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="processing",
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("exported_object_key", sa.Text(), nullable=True),
        sa.Column("exported_format", sa.String(length=10), nullable=True),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["template_id"], ["contract_templates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_filled_documents_user_created",
        "filled_documents",
        ["user_id", "created_at"],
    )

    op.create_table(
        "filled_document_fields",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("filled_document_id", sa.Uuid(), nullable=False),
        sa.Column("template_field_id", sa.Uuid(), nullable=False),
        sa.Column("value", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("edited_by_user", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source_fact_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["filled_document_id"], ["filled_documents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["template_field_id"], ["template_fields.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "filled_document_id", "template_field_id", name="uq_filled_document_fields_field"
        ),
    )

    op.create_table(
        "filled_document_field_candidates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("filled_document_field_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_value", sa.Text(), nullable=False),
        sa.Column("plausibility", sa.Float(), nullable=False),
        sa.Column("source_fact_id", sa.Uuid(), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["filled_document_field_id"], ["filled_document_fields.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "filled_document_field_id", "rank", name="uq_filled_document_field_candidates_rank"
        ),
    )


def downgrade() -> None:
    op.drop_table("filled_document_field_candidates")
    op.drop_table("filled_document_fields")
    op.drop_index("ix_filled_documents_user_created", table_name="filled_documents")
    op.drop_table("filled_documents")
