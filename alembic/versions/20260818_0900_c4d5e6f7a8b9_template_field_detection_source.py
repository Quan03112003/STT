"""Track whether template fields came from Jinja or heuristic detection.

Revision ID: c4d5e6f7a8b9
Revises: b3c4d5e6f7a8
Create Date: 2026-08-18 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c4d5e6f7a8b9"
down_revision: str | Sequence[str] | None = "b3c4d5e6f7a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("template_fields") as batch_op:
        batch_op.add_column(
            sa.Column(
                "detected_by",
                sa.String(length=16),
                server_default="jinja",
                nullable=False,
            )
        )
        batch_op.create_check_constraint(
            "ck_template_fields_detected_by",
            "detected_by IN ('jinja', 'heuristic')",
        )


def downgrade() -> None:
    with op.batch_alter_table("template_fields") as batch_op:
        batch_op.drop_constraint(
            "ck_template_fields_detected_by",
            type_="check",
        )
        batch_op.drop_column("detected_by")
