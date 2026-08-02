"""Tầng database: engine/session + ORM model (xem `database.md`).

Lưu ý ranh giới tầng: ORM model ở `src/db/` KHÁC Pydantic schema ở `src/models/`.
Endpoint không import trực tiếp ORM — đi qua `src/services/`.

    from src.db import get_db
    from src.db.models import User
"""

from src.db.session import Base, SessionLocal, engine, get_db

__all__ = ["Base", "SessionLocal", "engine", "get_db"]
