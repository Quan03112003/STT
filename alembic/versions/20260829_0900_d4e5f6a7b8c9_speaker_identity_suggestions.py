"""Persist voiceprint suggestions separately from confirmed speaker identity.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-08-29 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: str | Sequence[str] | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("transcript_segments") as batch:
        batch.add_column(sa.Column("speaker_suggested_person_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("speaker_match_confidence", sa.Float(), nullable=True))
        batch.create_foreign_key(
            "fk_transcript_segments_speaker_suggested_person_id_persons",
            "persons",
            ["speaker_suggested_person_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("transcript_segments") as batch:
        batch.drop_constraint(
            "fk_transcript_segments_speaker_suggested_person_id_persons",
            type_="foreignkey",
        )
        batch.drop_column("speaker_match_confidence")
        batch.drop_column("speaker_suggested_person_id")
