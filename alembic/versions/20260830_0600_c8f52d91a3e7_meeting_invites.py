"""Persist in-app meeting invitations used by the notification bell.

Revision ID: c8f52d91a3e7
Revises: b7e41c9a2f38
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c8f52d91a3e7"
down_revision: str | Sequence[str] | None = "b7e41c9a2f38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Một số database lịch sử từng có bảng này từ nhánh cũ bị mất migration. Không tạo đè.
    if sa.inspect(op.get_bind()).has_table("meeting_invites"):
        return
    op.create_table(
        "meeting_invites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invited_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["person_id"], ["persons.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meeting_id", "email", name="uq_meeting_invites_meeting_email"),
    )
    op.create_index(
        "ix_meeting_invites_email_created",
        "meeting_invites",
        ["email", "created_at"],
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("meeting_invites"):
        op.drop_table("meeting_invites")
