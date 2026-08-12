"""Bộ nhớ AI: `summary_items`, `citations`, `facts`, `user_profiles` + `audio_jobs.progress_stage`.

Xem `docs/architecture/06-luu-tru-va-schema.md`.

Ghi chú:
- `facts.embedding` để NULL được → chạy RAG bằng full-text thuần trước, bật vector sau.
- Index HNSW cho pgvector và extension `unaccent` chỉ tạo trên Postgres.
- Trigger cập nhật `facts.tsv` KHÔNG tạo ở đây — dựng ở bước làm RAG full-text.

Revision ID: c5d8f2b16e07
Revises: b3c7e1a94f22
Create Date: 2026-08-06 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5d8f2b16e07"
down_revision: str | Sequence[str] | None = "b3c7e1a94f22"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMBEDDING_DIM = 1024

FACT_TYPE = sa.Enum(
    "decision",
    "commitment",
    "open_question",
    "risk",
    "info",
    name="fact_type",
)


def _is_postgres() -> bool:
    """Dùng `get_context()` (không phải `get_bind()`) để chạy được cả chế độ offline `--sql`."""
    return op.get_context().dialect.name == "postgresql"


def upgrade() -> None:
    pg = _is_postgres()

    if pg:
        # `unaccent` cho full-text tiếng Việt (bỏ dấu khi so khớp)
        op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ---- audio_jobs: mô tả bước đang chạy cho FE hiện tiến trình thật ----
    op.add_column("audio_jobs", sa.Column("progress_stage", sa.Text(), nullable=True))

    # ---- ① summary_items — từng ý trong bản tóm tắt ----
    op.create_table(
        "summary_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("topic", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["job_id"], ["audio_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_summary_items_job_order", "summary_items", ["job_id", "order_index"])

    # ---- ② citations — nối claim về nguồn (đa hình, không FK cứng) ----
    op.create_table(
        "citations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("claim_type", sa.String(length=32), nullable=False),
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=True),
        sa.Column("end_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_citations_claim", "citations", ["claim_type", "claim_id"])
    op.create_index("ix_citations_source", "citations", ["source_type", "source_id"])

    # ---- ③ facts — bộ nhớ dạng sự kiện, nền của RAG ----
    op.create_table(
        "facts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("type", FACT_TYPE, nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("embedding", Vector(EMBEDDING_DIM) if pg else sa.Text(), nullable=True),
        sa.Column("tsv", postgresql.TSVECTOR() if pg else sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_facts_conversation_created", "facts", ["conversation_id", "created_at"])
    op.create_index("ix_facts_owner_due", "facts", ["owner_user_id", "due_date"])
    op.create_index("ix_facts_source", "facts", ["source_type", "source_id"])

    if pg:
        # HNSW cho vector search (cosine) + GIN cho full-text
        op.execute("CREATE INDEX ix_facts_embedding_hnsw ON facts USING hnsw (embedding vector_cosine_ops)")
        op.execute("CREATE INDEX ix_facts_tsv ON facts USING gin (tsv)")

    # ---- ④ user_profiles — hồ sơ cá nhân hoá ----
    op.create_table(
        "user_profiles",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role_note", sa.Text(), nullable=True),
        sa.Column("interests", postgresql.ARRAY(sa.Text()) if pg else sa.Text(), nullable=True),
        sa.Column("tone", sa.String(length=32), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    pg = _is_postgres()

    op.drop_table("user_profiles")

    if pg:
        op.execute("DROP INDEX IF EXISTS ix_facts_tsv")
        op.execute("DROP INDEX IF EXISTS ix_facts_embedding_hnsw")
    op.drop_index("ix_facts_source", table_name="facts")
    op.drop_index("ix_facts_owner_due", table_name="facts")
    op.drop_index("ix_facts_conversation_created", table_name="facts")
    op.drop_table("facts")
    if pg:
        FACT_TYPE.drop(op.get_bind(), checkfirst=True)

    op.drop_index("ix_citations_source", table_name="citations")
    op.drop_index("ix_citations_claim", table_name="citations")
    op.drop_table("citations")

    op.drop_index("ix_summary_items_job_order", table_name="summary_items")
    op.drop_table("summary_items")

    op.drop_column("audio_jobs", "progress_stage")
