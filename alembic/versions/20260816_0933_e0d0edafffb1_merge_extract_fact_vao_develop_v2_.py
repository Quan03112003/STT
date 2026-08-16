"""merge Extract-Fact vao develop-v2 (hotwords + minutes)

Revision ID: e0d0edafffb1
Revises: d2a6f8b91e40, c7d8e9f0a1b2
Create Date: 2026-08-16 09:33:07.068171

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = 'e0d0edafffb1'
down_revision: str | Sequence[str] | None = ('d2a6f8b91e40', 'c7d8e9f0a1b2')
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
