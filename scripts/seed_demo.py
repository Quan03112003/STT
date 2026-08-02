"""Tạo 2 tài khoản mẫu để chạy demo: 1 admin và 1 user thường.

    python scripts/seed_demo.py

Chạy lại nhiều lần cũng không sao — tài khoản đã tồn tại thì bỏ qua, không ghi đè.
Chỉ dùng trên DB dev; mật khẩu ở đây cố tình để dễ nhớ nên đừng seed lên production.
"""

import sys

from src.core.security import hash_password
from src.db.enums import UserRole
from src.db.models import User
from src.db.session import SessionLocal

DEMO_PASSWORD = "matkhau12345"  # noqa: S105 — mật khẩu demo, không phải secret thật
DEMO_ACCOUNTS = [
    ("admin@p034.vn", "Quản trị viên", UserRole.ADMIN),
    ("user@p034.vn", "Nguyễn Văn Demo", UserRole.USER),
]


def main() -> int:
    with SessionLocal() as db:
        for email, full_name, role in DEMO_ACCOUNTS:
            existing = db.query(User).filter(User.email == email).one_or_none()
            if existing is not None:
                print(f"  đã có   {email:<18} role={existing.role.value}")
                continue
            db.add(User(email=email, full_name=full_name, role=role, password_hash=hash_password(DEMO_PASSWORD)))
            print(f"  tạo mới {email:<18} role={role.value}")
        db.commit()

    print(f"\nMật khẩu chung: {DEMO_PASSWORD}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
