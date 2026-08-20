"""Long-term cá nhân — đọc/ghi `user_profiles`. Không đưa vào điểm retrieval."""

from __future__ import annotations

import json
import uuid

from sqlalchemy.orm import Session

from src.db.models import UserProfile
from src.models.memory_profile import UserProfileResponse, UserProfileUpdateRequest

PROFILE_MAX_CHARS = 400


def _doc_interests(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed if str(x).strip()]
        except json.JSONDecodeError:
            return [p.strip() for p in raw.split(",") if p.strip()]
    return []


def _ghi_interests(db: Session, values: list[str] | None):
    if values is None:
        return None
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else ""
    if dialect == "postgresql":
        return values
    return json.dumps(values, ensure_ascii=False)


def lay_ho_so(db: Session, user_id: uuid.UUID) -> UserProfileResponse:
    row = db.get(UserProfile, user_id)
    if row is None:
        return UserProfileResponse()
    return UserProfileResponse(
        role_note=row.role_note,
        interests=_doc_interests(row.interests),
        tone=row.tone,
    )


def cap_nhat_ho_so(
    db: Session,
    user_id: uuid.UUID,
    body: UserProfileUpdateRequest,
) -> UserProfileResponse:
    row = db.get(UserProfile, user_id)
    if row is None:
        row = UserProfile(user_id=user_id)
        db.add(row)
    if "role_note" in body.model_fields_set:
        row.role_note = (body.role_note or "").strip() or None
    if "interests" in body.model_fields_set:
        row.interests = _ghi_interests(db, body.interests or [])
    if "tone" in body.model_fields_set:
        row.tone = body.tone
    db.commit()
    db.refresh(row)
    return UserProfileResponse(
        role_note=row.role_note,
        interests=_doc_interests(row.interests),
        tone=row.tone,
    )


def ghep_khoi_ho_so(profile: UserProfileResponse) -> str:
    """Khối 6 doc 19 — 1–3 câu, không phải evidence. Rỗng nếu chưa có hồ sơ."""
    lines: list[str] = []
    if profile.role_note:
        lines.append(f"vai tro: {profile.role_note.strip()}")
    if profile.interests:
        lines.append("so thich: " + ", ".join(profile.interests[:8]))
    if profile.tone:
        lines.append(f"giong: {profile.tone}")
    if not lines:
        return ""
    text = "HO SO NGUOI DUNG\n" + "\n".join(lines)
    if len(text) > PROFILE_MAX_CHARS:
        text = text[: PROFILE_MAX_CHARS - 1].rstrip() + "…"
    return text
