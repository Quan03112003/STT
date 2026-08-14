"""Vá lại lịch sử migration bị mất khi merge Rag (commit c606ef5): `persons` + `speaker_person_id`.

BỐI CẢNH — vì sao migration này khác thường:
9 file migration của nhánh RBAC-org-dept-persons-voiceprint cũ (`a4d1e6f83c17` .. `b1d4c7e29f83`)
đã biến mất khỏi `alembic/versions/` sau merge (chỉ còn `.pyc` cache), nhưng vật lý trên Neon vẫn
còn nguyên hậu quả của chúng: bảng `persons` (đầy đủ `user_id`, `embedding`) và cột
`transcript_segments.speaker_person_id` ĐÃ TỒN TẠI THẬT, dù không migration nào trong repo hiện
tại còn chứng minh được điều đó — đã kiểm chứng trực tiếp bằng SQL introspection trên Neon trước
khi viết file này (không đoán), đúng kỷ luật đã dùng 2 lần trước với `alembic_version` ma.

Vì vậy mọi bước dưới đây đều IDEMPOTENT (kiểm tồn tại trước khi tạo) để chạy đúng trên CẢ HAI:
  - DB mới tinh (SQLite test, môi trường deploy mới)  -> tạo persons từ đầu
  - Neon (đã có persons/speaker_person_id, thiếu đúng phần mới)　-> chỉ vá phần thiếu

`voiceprint_sample_count` là cột MỚI thật sự (không tồn tại trước) — trọng số cho trung bình
chạy khi `voiceprint_service.VoiceprintMatcher` cập nhật embedding của một person đã biết.

Migration này cần kết nối DB thật (dùng `op.get_bind()`/`inspector` để kiểm tồn tại) — KHÔNG
chạy được ở chế độ offline `alembic upgrade --sql`.

Revision ID: d3a8f5c19e42
Revises: c7f2a19e6d4b
Create Date: 2026-08-14 10:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from alembic import op

revision: str = "d3a8f5c19e42"
down_revision: str | Sequence[str] | None = "c7f2a19e6d4b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SPEAKER_EMBEDDING_DIM = 512


def _is_postgres() -> bool:
    return op.get_context().dialect.name == "postgresql"


def upgrade() -> None:
    pg = _is_postgres()
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # ---- ① persons: tạo nếu chưa có (DB mới), vá cột nếu đã có (Neon) ----
    if not inspector.has_table("persons"):
        op.create_table(
            "persons",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("full_name", sa.String(length=255), nullable=False),
            sa.Column("embedding", Vector(SPEAKER_EMBEDDING_DIM) if pg else sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("user_id", sa.Uuid(), nullable=True),
            sa.Column("voiceprint_sample_count", sa.Integer(), nullable=False, server_default="0"),
            sa.ForeignKeyConstraint(
                ["user_id"], ["users.id"], ondelete="SET NULL", name="fk_persons_user_id_users"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("user_id", name="uq_persons_user_id"),
        )
        op.create_index("ix_persons_full_name", "persons", ["full_name"])
    else:
        persons_cols = {c["name"] for c in inspector.get_columns("persons")}
        if "voiceprint_sample_count" not in persons_cols:
            op.add_column(
                "persons",
                sa.Column("voiceprint_sample_count", sa.Integer(), nullable=False, server_default="0"),
            )

    # ---- ② transcript_segments.speaker_person_id: vá nếu chưa có ----
    ts_cols = {c["name"] for c in inspector.get_columns("transcript_segments")}
    if "speaker_person_id" not in ts_cols:
        with op.batch_alter_table("transcript_segments") as batch:
            batch.add_column(sa.Column("speaker_person_id", sa.Uuid(), nullable=True))
            batch.create_foreign_key(
                "fk_transcript_segments_speaker_person_id_persons",
                "persons",
                ["speaker_person_id"],
                ["id"],
                ondelete="SET NULL",
            )


def downgrade() -> None:
    ts_cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("transcript_segments")}
    if "speaker_person_id" in ts_cols:
        with op.batch_alter_table("transcript_segments") as batch:
            batch.drop_constraint("fk_transcript_segments_speaker_person_id_persons", type_="foreignkey")
            batch.drop_column("speaker_person_id")

    persons_cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("persons")}
    if "voiceprint_sample_count" in persons_cols:
        op.drop_column("persons", "voiceprint_sample_count")
