"""Attach user and token usage to agent invocation telemetry.

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f7
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: str | None = "a1b2c3d4e5f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_invocations",
        sa.Column("user_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "agent_invocations",
        sa.Column(
            "input_tokens",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "agent_invocations",
        sa.Column(
            "output_tokens",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "fk_agent_invocations_user_id_users",
        "agent_invocations",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_agent_invocations_user_agent_created",
        "agent_invocations",
        ["user_id", "agent_key", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_agent_invocations_user_agent_created",
        table_name="agent_invocations",
    )
    op.drop_constraint(
        "fk_agent_invocations_user_id_users",
        "agent_invocations",
        type_="foreignkey",
    )
    op.drop_column("agent_invocations", "output_tokens")
    op.drop_column("agent_invocations", "input_tokens")
    op.drop_column("agent_invocations", "user_id")
