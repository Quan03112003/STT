"""Endpoints cho User Dashboard."""

from fastapi import APIRouter

from src.api.deps import (
    CurrentUser,
    DbSession,
)
from src.models.dashboard import (
    DashboardOverviewResponse,
)
from src.services import (
    dashboard_service,
)

router = APIRouter(
    prefix="/dashboard",
    tags=["Dashboard"],
)


@router.get(
    "/overview",
    response_model=DashboardOverviewResponse,
    summary="Lấy dữ liệu tổng quan Dashboard",
)
def get_dashboard_overview(
    db: DbSession,
    user: CurrentUser,
) -> DashboardOverviewResponse:
    return (
        dashboard_service
        .get_dashboard_overview(
            db,
            user,
        )
    )
