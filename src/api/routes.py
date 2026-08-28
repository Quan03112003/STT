"""Nơi GOM tất cả router con lại thành 1 router duy nhất cho `main.py`.

File này KHÔNG chứa endpoint nào. Thêm domain mới thì làm đúng 2 bước:

    1. Tạo `src/api/endpoints/<domain>.py` với biến `router`
    2. Thêm 2 dòng ở dưới: import + include_router

Nhờ vậy `main.py` không bao giờ phải sửa khi thêm API mới.
"""

from fastapi import APIRouter

from src.api.endpoints import (
    admin,
    auth,
    chat,
    contracts,
    dashboard,
    facts,
    health,
    meeting,
    meeting_stream,
    meeting_summary,
    persons,
    storage,
    voice,
)

router = APIRouter()

router.include_router(admin.router)
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(chat.router)
router.include_router(storage.router)
router.include_router(voice.router)
router.include_router(dashboard.router)
router.include_router(meeting.router)
router.include_router(meeting_stream.router)
router.include_router(meeting_summary.router)
router.include_router(facts.router)
router.include_router(persons.router)
router.include_router(contracts.router)
