"""Merge offline-meeting and agent-telemetry migration branches.

Revision ID: c3d4e5f6a7b8
Revises: offline_meeting_mode, b2c3d4e5f6a7
"""

from collections.abc import Sequence

revision: str = "c3d4e5f6a7b8"
down_revision: str | Sequence[str] | None = (
    "offline_meeting_mode",
    "b2c3d4e5f6a7",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
