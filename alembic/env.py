"""Cấu hình Alembic — lấy URL từ `DATABASE_URL` và metadata từ `src.db`.

Lệnh hay dùng:
    alembic revision --autogenerate -m "mô tả"   # sinh file mới trong alembic/versions/
    alembic upgrade head                          # áp lên DB
    alembic downgrade -1                          # lùi 1 bước
    alembic upgrade head --sql                    # chỉ in SQL, KHÔNG kết nối DB
"""

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from src.config import get_settings
from src.db import Base, models  # noqa: F401  — import `models` để nạp toàn bộ bảng vào Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Không hardcode URL trong alembic.ini — luôn đọc từ .env qua Settings
config.set_main_option("sqlalchemy.url", get_settings().database_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Sinh SQL ra stdout, không cần kết nối DB (`alembic upgrade head --sql`)."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Kết nối DB thật rồi áp migration."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            # so sánh cả server_default để autogenerate không bỏ sót thay đổi default
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
