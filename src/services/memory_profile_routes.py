"""GET/PATCH hồ sơ — gắn vào router chat sẵn có, không sửa routes.py."""

from __future__ import annotations

from fastapi import APIRouter

from src.api.deps import CurrentUser, DbSession
from src.models.common import ErrorResponse
from src.models.memory_profile import UserProfileResponse, UserProfileUpdateRequest
from src.services.memory_profile import cap_nhat_ho_so, lay_ho_so


def bind_profile_routes(router: APIRouter) -> None:
    @router.get(
        "/me/profile",
        response_model=UserProfileResponse,
        summary="Hồ sơ long-term cá nhân (tone / vai trò)",
        responses={401: {"model": ErrorResponse}},
    )
    def get_my_profile(db: DbSession, user: CurrentUser) -> UserProfileResponse:
        return lay_ho_so(db, user.id)

    @router.patch(
        "/me/profile",
        response_model=UserProfileResponse,
        summary="Cập nhật hồ sơ — chỉ ảnh hưởng cách viết câu trả lời, không đổi retrieval",
        responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}},
    )
    def patch_my_profile(
        body: UserProfileUpdateRequest,
        db: DbSession,
        user: CurrentUser,
    ) -> UserProfileResponse:
        return cap_nhat_ho_so(db, user.id, body)
