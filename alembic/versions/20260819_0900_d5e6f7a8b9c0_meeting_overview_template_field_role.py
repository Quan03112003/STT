"""Persist meeting overview and heuristic template-field role suggestions.

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-08-19 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d5e6f7a8b9c0"
down_revision: str | Sequence[str] | None = "c4d5e6f7a8b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("meetings") as batch_op:
        batch_op.add_column(sa.Column("overview", sa.Text(), nullable=True))
    with op.batch_alter_table("template_fields") as batch_op:
        batch_op.add_column(
            sa.Column("vai_goi_y", sa.String(length=40), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("template_fields") as batch_op:
        batch_op.drop_column("vai_goi_y")
    with op.batch_alter_table("meetings") as batch_op:
        batch_op.drop_column("overview")
