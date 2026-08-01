"""Endpoints kiểm tra tình trạng hệ thống → nằm dưới `/api/v1`.

Lưu ý: `/health` (liveness probe cho Docker/Render) được khai báo ở `src/main.py`
vì nó phải nằm ở gốc, KHÔNG có prefix version.
"""

from fastapi import APIRouter

from src.models.common import StatusResponse

router = APIRouter(tags=["Health"])


@router.get("/status", response_model=StatusResponse, summary="Trạng thái agent")
async def agent_status() -> StatusResponse:
    return StatusResponse(status="ready", detail="LangGraph Agent v1.0")
