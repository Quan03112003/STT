"""Persist meeting agent results and reserve meeting queue progress fields.

Revision ID: b3c4d5e6f7a8
Revises: a9b8c7d6e5f4
Create Date: 2026-08-17 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b3c4d5e6f7a8"
down_revision: str | Sequence[str] | None = "a9b8c7d6e5f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("summary_items") as batch_op:
        batch_op.add_column(sa.Column("meeting_id", sa.Uuid(), nullable=True))
        batch_op.alter_column(
            "job_id",
            existing_type=sa.Uuid(),
            nullable=True,
        )
        batch_op.create_foreign_key(
            "fk_summary_items_meeting_id_meetings",
            "meetings",
            ["meeting_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_check_constraint(
            "ck_summary_items_one_source",
            "(job_id IS NOT NULL) <> (meeting_id IS NOT NULL)",
        )
        batch_op.create_index(
            "ix_summary_items_meeting_order",
            ["meeting_id", "order_index"],
        )

    with op.batch_alter_table("meetings") as batch_op:
        batch_op.add_column(sa.Column("rq_job_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("progress_stage", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("progress_pct", sa.Integer(), nullable=True))


def downgrade() -> None:
    # Citations use a polymorphic claim_id, so remove meeting claims explicitly before
    # restoring summary_items.job_id to NOT NULL.
    op.execute(
        sa.text(
            """
            DELETE FROM citations
            WHERE claim_type = 'summary_item'
              AND claim_id IN (
                  SELECT id FROM summary_items WHERE meeting_id IS NOT NULL
              )
            """
        )
    )
    op.execute(sa.text("DELETE FROM summary_items WHERE meeting_id IS NOT NULL"))

    with op.batch_alter_table("meetings") as batch_op:
        batch_op.drop_column("progress_pct")
        batch_op.drop_column("progress_stage")
        batch_op.drop_column("rq_job_id")

    with op.batch_alter_table("summary_items") as batch_op:
        batch_op.drop_index("ix_summary_items_meeting_order")
        batch_op.drop_constraint("ck_summary_items_one_source", type_="check")
        batch_op.drop_constraint(
            "fk_summary_items_meeting_id_meetings",
            type_="foreignkey",
        )
        batch_op.drop_column("meeting_id")
        batch_op.alter_column(
            "job_id",
            existing_type=sa.Uuid(),
            nullable=False,
        )
