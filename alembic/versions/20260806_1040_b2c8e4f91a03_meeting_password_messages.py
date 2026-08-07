"""Migration: password phong hop + trang thai mic/cam + bang meeting_messages.

Revision ID: b2c8e4f91a03
Revises: 8a9d1cf05581
Create Date: 2026-08-06 10:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b2c8e4f91a03"
down_revision: str | Sequence[str] | None = "8a9d1cf05581"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("meetings", sa.Column("password_hash", sa.Text(), nullable=True))
    op.add_column(
        "meeting_participants",
        sa.Column("is_muted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "meeting_participants",
        sa.Column("is_camera_off", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "meeting_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("sender_id", sa.Uuid(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sender_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_meeting_messages_meeting_created",
        "meeting_messages",
        ["meeting_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_meeting_messages_meeting_created", table_name="meeting_messages")
    op.drop_table("meeting_messages")
    op.drop_column("meeting_participants", "is_camera_off")
    op.drop_column("meeting_participants", "is_muted")
    op.drop_column("meetings", "password_hash")
