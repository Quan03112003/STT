"""Tạo toàn bộ bảng thẳng từ ORM model bằng SQLAlchemy (`Base.metadata.create_all`).

Dùng khi muốn dựng nhanh schema để mở xem trong DBeaver mà không qua Alembic.

    python scripts/init_db.py          # tạo bảng còn thiếu (an toàn, không đụng bảng đã có)
    python scripts/init_db.py --drop   # XOÁ SẠCH rồi tạo lại — chỉ dùng trên DB dev!

⚠️ Khác nhau với Alembic:
- `create_all` chỉ TẠO bảng còn thiếu, KHÔNG sửa bảng đã có (thêm/xoá cột, đổi kiểu) và
  không ghi lại lịch sử thay đổi. Khi đã có dữ liệu thật → luôn dùng `alembic upgrade head`.
- Script này tự bật extension `vector` giống migration đầu tiên.
"""

import argparse
import sys

from sqlalchemy import inspect, text

from src.config import get_settings
from src.db import Base, engine, models  # noqa: F401  — import `models` để nạp bảng vào Base.metadata


def main() -> int:
    parser = argparse.ArgumentParser(description="Tạo bảng từ ORM model bằng SQLAlchemy.")
    parser.add_argument("--drop", action="store_true", help="Xoá toàn bộ bảng trước khi tạo lại (DB dev)")
    args = parser.parse_args()

    url = get_settings().database_url
    print(f"DB đích: {_mask(url)}")

    is_postgres = engine.dialect.name == "postgresql"

    if args.drop:
        answer = input("XOÁ SẠCH toàn bộ bảng ở DB trên? Gõ 'xoa' để xác nhận: ")
        if answer.strip().lower() != "xoa":
            print("Đã huỷ.")
            return 1
        Base.metadata.drop_all(engine)
        print("Đã xoá toàn bộ bảng.")

    if is_postgres:
        # pgvector: bật sẵn ở Phase 1, chưa embedding dữ liệu (xem database.md §9)
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        print("Extension `vector` đã sẵn sàng.")

    before = set(inspect(engine).get_table_names())
    Base.metadata.create_all(engine)
    after = set(inspect(engine).get_table_names())

    created = sorted(after - before)
    print(f"\nTạo mới {len(created)} bảng: {', '.join(created) if created else '(không có — đã tồn tại sẵn)'}")
    print(f"Tổng cộng {len(after)} bảng trong DB:")
    for name in sorted(after):
        print(f"  - {name}")
    print("\nMở DBeaver → refresh connection để thấy các bảng này.")
    return 0


def _mask(url: str) -> str:
    """Che mật khẩu trước khi in ra terminal."""
    if "://" not in url or "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    creds, host = rest.rsplit("@", 1)
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:***@{host}"


if __name__ == "__main__":
    sys.exit(main())
