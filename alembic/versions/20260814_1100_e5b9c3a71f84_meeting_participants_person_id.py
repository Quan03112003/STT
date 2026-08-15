"""`meeting_participants.person_id` thay `user_id` làm khoá chính.

Trước đây meeting chỉ hỗ trợ user đã đăng nhập (`user_id`). Giờ Fact Extractor/voiceprint
(`voiceprint_service.py`) nhận diện được cả khách vãng lai qua file MP3 (không tài khoản, chỉ
có giọng nói) — `person_id` là định danh DUY NHẤT áp dụng cho cả hai trường hợp, `user_id` trở
thành optional (chỉ có khi person đó từng đăng nhập).

Phát hiện khi làm việc này: `meeting_participants.person_id` bị mất TRẮNG khỏi schema thật
trên Neon (chỉ còn PK cũ `(meeting_id, user_id)`), dù `src/db/models/meeting.py` đã khai báo
`person_id` là PK bắt buộc — nghĩa là tạo/tham gia cuộc họp đang lỗi `UndefinedColumn` cho tới
migration này (cùng lớp lỗi migration mất tích đã ghi lại ở `d3a8f5c19e42`).

84 dòng hiện tại trên Neon toàn user đã đăng nhập, đã kiểm chứng cả 6 `user_id` phân biệt đều
đã có `persons.user_id` khớp sẵn trước khi viết migration này — backfill vẫn viết nhánh
get-or-create phòng lệch dữ liệu ở môi trường khác (fresh DB, staging...).

Migration này cần kết nối DB thật (dùng `op.get_bind()`/`inspector` để backfill theo dữ liệu)
— KHÔNG chạy được ở chế độ offline `alembic upgrade --sql`.

Revision ID: e5b9c3a71f84
Revises: d3a8f5c19e42
Create Date: 2026-08-14 11:00:00.000000

"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5b9c3a71f84"
down_revision: str | Sequence[str] | None = "d3a8f5c19e42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ten_pk_that(bind: sa.engine.Connection, ten_bang: str) -> str | None:
    """Tên constraint PK THẬT đang phản chiếu được — None nếu chưa từng đặt tên (SQLite cũ)."""
    return sa.inspect(bind).get_pk_constraint(ten_bang)["name"]


def _ten_fk_that(bind: sa.engine.Connection, ten_bang: str, cot: str) -> str | None:
    """Tên constraint FK THẬT của đúng cột `cot` — None nếu chưa từng đặt tên."""
    for fk in sa.inspect(bind).get_foreign_keys(ten_bang):
        if cot in fk["constrained_columns"]:
            return fk["name"]
    return None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    mp_cols = {c["name"] for c in inspector.get_columns("meeting_participants")}
    if "person_id" in mp_cols:
        return  # đã chạy trước đó (idempotent) — Neon đã có sẵn từ lần chạy gộp ban đầu

    with op.batch_alter_table("meeting_participants") as batch:
        batch.add_column(sa.Column("person_id", sa.Uuid(), nullable=True))

    persons_t = sa.table(
        "persons",
        sa.column("id", sa.Uuid()),
        sa.column("full_name", sa.String()),
        sa.column("user_id", sa.Uuid()),
        sa.column("voiceprint_sample_count", sa.Integer()),
    )
    users_t = sa.table("users", sa.column("id", sa.Uuid()), sa.column("full_name", sa.String()))
    mp_t = sa.table(
        "meeting_participants",
        sa.column("meeting_id", sa.Uuid()),
        sa.column("user_id", sa.Uuid()),
        sa.column("person_id", sa.Uuid()),
    )

    # Get-or-create: user_id nào trong meeting_participants còn chưa có person tương ứng thì
    # tạo mới trước, lấy tên từ users.full_name — để bước UPDATE ngay sau luôn tìm thấy đủ.
    thieu_person = bind.execute(
        sa.select(mp_t.c.user_id)
        .distinct()
        .select_from(mp_t.outerjoin(persons_t, persons_t.c.user_id == mp_t.c.user_id))
        .where(mp_t.c.user_id.is_not(None), persons_t.c.id.is_(None))
    ).scalars().all()
    for user_id in thieu_person:
        ten = bind.execute(sa.select(users_t.c.full_name).where(users_t.c.id == user_id)).scalar_one()
        bind.execute(
            persons_t.insert().values(
                id=uuid.uuid4(), full_name=ten, user_id=user_id, voiceprint_sample_count=0
            )
        )

    bind.execute(
        mp_t.update().values(
            person_id=sa.select(persons_t.c.id)
            .where(persons_t.c.user_id == mp_t.c.user_id)
            .scalar_subquery()
        )
    )

    # Constraint cũ (từ migration lịch sử, dùng `sa.PrimaryKeyConstraint(...)` /
    # `sa.ForeignKeyConstraint(...)` KHÔNG đặt tên) phản chiếu trên SQLite với `name=None` —
    # batch mode không drop được constraint không tên. Tra tên THẬT trước (Postgres luôn có,
    # vì đã kiểm chứng trên Neon); nếu None (SQLite, lần đầu chạy từ chain gốc) thì dùng
    # `naming_convention` để batch mode tự gán tên xác định trước khi diff.
    pk_that = _ten_pk_that(bind, "meeting_participants")
    fk_that_user_id = _ten_fk_that(bind, "meeting_participants", "user_id")

    can_dat_ten = pk_that is None or fk_that_user_id is None
    batch_kwargs: dict = (
        {
            "recreate": "always",
            "naming_convention": {
                "pk": "pk_%(table_name)s",
                "fk": "fk_%(table_name)s_%(column_0_name)s",
            },
        }
        if can_dat_ten
        else {}
    )

    with op.batch_alter_table("meeting_participants", **batch_kwargs) as batch:
        # Postgres phát ALTER trực tiếp theo ĐÚNG thứ tự gọi (không rebuild bảng như SQLite) —
        # phải drop PK cũ TRƯỚC khi đổi nullable trên `user_id`, nếu không Postgres từ chối
        # với "column is in a primary key" (đã đo được thật khi chạy thử trên Neon).
        batch.drop_constraint(pk_that or "pk_meeting_participants", type_="primary")
        batch.drop_constraint(fk_that_user_id or "fk_meeting_participants_user_id", type_="foreignkey")
        batch.alter_column("person_id", existing_type=sa.Uuid(), nullable=False)
        batch.alter_column("user_id", existing_type=sa.Uuid(), nullable=True)
        batch.create_foreign_key(
            "fk_meeting_participants_user_id_users", "users", ["user_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_meeting_participants_person_id_persons",
            "persons",
            ["person_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_primary_key("meeting_participants_pkey", ["meeting_id", "person_id"])


def downgrade() -> None:
    # Lossy: participant không có user_id (khách vãng lai, nếu về sau có) sẽ mất khỏi PK cũ.
    # Chấp nhận được — downgrade là lưới an toàn cho dev/test, không phải nút "hoàn tác" production.
    mp_cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("meeting_participants")}
    if "person_id" not in mp_cols:
        return

    op.execute("DELETE FROM meeting_participants WHERE user_id IS NULL")
    with op.batch_alter_table("meeting_participants") as batch:
        batch.drop_constraint("meeting_participants_pkey", type_="primary")
        batch.drop_constraint("fk_meeting_participants_person_id_persons", type_="foreignkey")
        batch.drop_constraint("fk_meeting_participants_user_id_users", type_="foreignkey")
        batch.alter_column("user_id", existing_type=sa.Uuid(), nullable=False)
        batch.create_foreign_key(
            "meeting_participants_user_id_fkey", "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_primary_key("meeting_participants_pkey", ["meeting_id", "user_id"])
        batch.drop_column("person_id")
