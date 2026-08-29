"""Add person_id to legacy meeting_invites tables.

Revision ID: d9a63e20f4b1
Revises: c8f52d91a3e7
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9a63e20f4b1"
down_revision: str | Sequence[str] | None = "c8f52d91a3e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Repair databases whose legacy invite table predates ``person_id``."""
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("meeting_invites"):
        return
    if "person_id" in {column["name"] for column in inspector.get_columns("meeting_invites")}:
        return

    with op.batch_alter_table("meeting_invites") as batch_op:
        batch_op.add_column(sa.Column("person_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "meeting_invites_person_id_fkey",
            "persons",
            ["person_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("meeting_invites"):
        return
    if "person_id" not in {column["name"] for column in inspector.get_columns("meeting_invites")}:
        return

    foreign_keys = inspector.get_foreign_keys("meeting_invites")
    person_foreign_key = next(
        (
            foreign_key["name"]
            for foreign_key in foreign_keys
            if foreign_key.get("constrained_columns") == ["person_id"]
        ),
        None,
    )
    with op.batch_alter_table("meeting_invites") as batch_op:
        if person_foreign_key:
            batch_op.drop_constraint(person_foreign_key, type_="foreignkey")
        batch_op.drop_column("person_id")
