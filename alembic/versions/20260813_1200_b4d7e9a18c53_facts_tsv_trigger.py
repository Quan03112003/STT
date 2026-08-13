"""Trigger `facts.tsv` — full-text tiếng Việt (simple + unaccent).

Cột `tsv` đã có từ migration c5d8f2b16e07 nhưng chưa được điền. RAG hybrid cần trigger
này để INSERT/UPDATE `content` tự cập nhật tsvector.

Revision ID: b4d7e9a18c53
Revises: a8c3e5f17d42
Create Date: 2026-08-13 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "b4d7e9a18c53"
down_revision: str | Sequence[str] | None = "a8c3e5f17d42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_postgres() -> bool:
    return op.get_context().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute(
        """
        CREATE OR REPLACE FUNCTION facts_tsv_update() RETURNS trigger AS $$
        BEGIN
            NEW.tsv := to_tsvector('simple', unaccent(coalesce(NEW.content, '')));
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_facts_tsv ON facts")
    op.execute(
        """
        CREATE TRIGGER trg_facts_tsv
        BEFORE INSERT OR UPDATE OF content ON facts
        FOR EACH ROW EXECUTE PROCEDURE facts_tsv_update()
        """
    )
    # Điền lại các dòng đã có
    op.execute("UPDATE facts SET content = content")


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute("DROP TRIGGER IF EXISTS trg_facts_tsv ON facts")
    op.execute("DROP FUNCTION IF EXISTS facts_tsv_update()")
