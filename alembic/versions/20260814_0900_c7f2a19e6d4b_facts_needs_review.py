"""Human-in-the-loop cho Fact Extractor: `facts.needs_review` + `facts.review_fields`.

Bật khi Fact Extractor tự suy diễn một giá trị (vd `due_date` từ "quý hai năm 2027") mà
không có bằng chứng trực tiếp trong transcript — xem `src/agents/date_grounding.py` và
docs/architecture/18 §1.6. Fact vẫn được lưu, vẫn hiện giá trị suy diễn làm gợi ý, nhưng bị
chặn khỏi RAG (retrieval.py) tới khi người dùng duyệt qua `PATCH /facts/{id}`.

`review_fields` dùng kiểu JSON đa dialect (KHÔNG dùng `postgresql.ARRAY.with_variant(Text(),
"sqlite")` như `user_profiles.interests` — đã kiểm chứng bằng test thật: kiểu đó ném
`ProgrammingError: type 'list' is not supported` khi ghi trên SQLite, vì Postgres ARRAY
không có bản dịch nào sang SQLite ngoài lưu thành Text thô, không tự serialize list).

Revision ID: c7f2a19e6d4b
Revises: b4d7e9a18c53
Create Date: 2026-08-14 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7f2a19e6d4b"
down_revision: str | Sequence[str] | None = "b4d7e9a18c53"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "facts",
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "facts",
        sa.Column("review_fields", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("facts", "review_fields")
    op.drop_column("facts", "needs_review")
