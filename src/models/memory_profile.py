"""DTO hồ sơ long-term cá nhân — file mới, không sửa `src/models/chat.py`."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

TONE_CHO_PHEP = frozenset({"ngắn gọn", "chi tiết"})


class UserProfileResponse(BaseModel):
    role_note: str | None = Field(default=None, description="Vai trò / phụ trách, vd phụ trách STT")
    interests: list[str] = Field(default_factory=list, description="Chủ đề quan tâm")
    tone: str | None = Field(default=None, description="ngắn gọn | chi tiết")


class UserProfileUpdateRequest(BaseModel):
    role_note: str | None = Field(default=None, max_length=200)
    interests: list[str] | None = Field(default=None, max_length=8)
    tone: str | None = Field(default=None, max_length=32)

    @field_validator("tone")
    @classmethod
    def _tone_hop_le(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if value not in TONE_CHO_PHEP:
            raise ValueError("tone chỉ nhận: ngắn gọn | chi tiết")
        return value

    @field_validator("interests")
    @classmethod
    def _cat_interest(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        out: list[str] = []
        for item in value:
            s = (item or "").strip()
            if s:
                out.append(s[:40])
            if len(out) >= 8:
                break
        return out
