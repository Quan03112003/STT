"""Schema (DTO) của domain "person" — gộp thủ công 2 person trùng (lưới an toàn voiceprint)."""

import uuid

from pydantic import BaseModel, ConfigDict, Field


class PersonMergeRequest(BaseModel):
    """Payload `POST /persons/merge`. `primary_person_id` là bản giữ lại, `duplicate_person_id`
    bị xoá sau khi gộp — xem `PersonMergeService.gop`."""

    primary_person_id: uuid.UUID = Field(..., description="Person giữ lại sau khi gộp")
    duplicate_person_id: uuid.UUID = Field(..., description="Person bị gộp vào rồi xoá")


class PersonResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    voiceprint_sample_count: int
