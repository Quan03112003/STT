"""HITL #1 cho tính năng hợp đồng: `transcript_segments.confidence`/`needs_review`,
`audio_jobs.for_contract`.

Đoạn STT dưới ngưỡng tin cậy (`src/services/confidence_scorer.py`) được đánh dấu
`needs_review=True` — chỉ CHẶN THẬT (409 ở `POST /voice/jobs/{id}/summarize`) khi job đó có
`for_contract=True`. Job thường không đổi hành vi. Xem
docs/planning/contract_autofill_plan.md §1/§3.1.

`confidence` NULL-able có chủ đích, cùng lý do `facts.embedding` NULL-able: job transcribe
trước khi có cột này vẫn đọc được, chỉ là không có badge độ tin cậy trên FE — không cần backfill.

Revision ID: f1a2b3c4d5e6
Revises: e5b9c3a71f84
Create Date: 2026-08-15 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: str | Sequence[str] | None = "e5b9c3a71f84"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transcript_segments",
        sa.Column("confidence", sa.Float(), nullable=True),
    )
    op.add_column(
        "transcript_segments",
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "audio_jobs",
        sa.Column("for_contract", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("audio_jobs", "for_contract")
    op.drop_column("transcript_segments", "needs_review")
    op.drop_column("transcript_segments", "confidence")
