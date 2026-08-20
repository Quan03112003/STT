"""Case long-term cá nhân (`user_profiles`) + không thay retrieval."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, SummaryItem, User
from src.models.memory_profile import UserProfileUpdateRequest
from src.services import chat_service
from src.services.memory_chat_service import handle_rag_chat_with_memory
from src.services.memory_profile import cap_nhat_ho_so, ghep_khoi_ho_so, lay_ho_so


def _user(db, email: str) -> User:
    user = User(email=email, full_name=email.split("@")[0], role=UserRole.USER, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def _mock_llm(monkeypatch):
    captured: dict = {}

    async def rw(msg: str, history: str = "") -> str:
        return msg

    async def tra_loi(query: str, facts_text: str, **kwargs) -> str:
        captured["ctx"] = kwargs.get("conversation_context", "")
        return "tra-loi-gia"

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "generate_rag_answer", tra_loi)
    return captured


def test_P1_ho_so_trong_khi_chua_cap_nhat(db_session):
    user = _user(db_session, "p1@example.com")
    out = lay_ho_so(db_session, user.id)
    assert out.role_note is None
    assert out.interests == []
    assert out.tone is None
    assert ghep_khoi_ho_so(out) == ""


def test_P2_cap_nhat_va_ghep_khoi(db_session):
    user = _user(db_session, "p2@example.com")
    cap_nhat_ho_so(
        db_session,
        user.id,
        UserProfileUpdateRequest(role_note="phụ trách STT", interests=["RAG"], tone="ngắn gọn"),
    )
    out = lay_ho_so(db_session, user.id)
    assert out.role_note == "phụ trách STT"
    assert "RAG" in out.interests
    assert out.tone == "ngắn gọn"
    khoi = ghep_khoi_ho_so(out)
    assert "HO SO NGUOI DUNG" in khoi
    assert "phụ trách STT" in khoi
    assert "ngắn gọn" in khoi


def test_P3_tone_sai_bi_chan():
    with pytest.raises(ValidationError):
        UserProfileUpdateRequest(tone="hài hước")


@pytest.mark.asyncio
async def test_P4_profile_khong_thay_khong_co_fact(db_session, _mock_llm):
    user = _user(db_session, "p4@example.com")
    cap_nhat_ho_so(
        db_session,
        user.id,
        UserProfileUpdateRequest(tone="chi tiết"),
    )
    result = await handle_rag_chat_with_memory(
        db_session,
        user.id,
        "tuần trước chốt gì?",
        conversation_id=None,
        job_id=None,
    )
    assert "Chưa có sự kiện" in result.response
    assert "profile=1" not in result.analysis
    assert "query" not in _mock_llm


@pytest.mark.asyncio
async def test_P5_hybrid_co_summary_moi_nhet_profile(db_session, _mock_llm):
    user = _user(db_session, "p5@example.com")
    job = AudioJob(
        user_id=user.id,
        title="j",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(
        SummaryItem(
            job_id=job.id,
            order_index=0,
            topic="IOT",
            content="Cảm biến nhiệt",
            confidence=1.0,
        )
    )
    db_session.commit()
    cap_nhat_ho_so(
        db_session,
        user.id,
        UserProfileUpdateRequest(role_note="thư ký", tone="ngắn gọn"),
    )

    result = await handle_rag_chat_with_memory(
        db_session,
        user.id,
        "tóm tắt file này",
        conversation_id=None,
        job_id=job.id,
    )
    assert result.response == "tra-loi-gia"
    assert "profile=1" in result.analysis
    assert "HO SO NGUOI DUNG" in _mock_llm["ctx"]
    assert "thư ký" in _mock_llm["ctx"]
    assert "TOM TAT CUOC HOP/FILE" in _mock_llm["ctx"]


@pytest.mark.asyncio
async def test_P6_api_get_patch_profile(api):
    from src.api.endpoints.chat import router as chat_router
    from src.services.memory_install import install_memory_hooks

    install_memory_hooks(chat_router)
    dang_ky = await api.post(
        "/api/v1/auth/register",
        json={"email": "p6-api@example.com", "password": "matkhau-rat-manh", "full_name": "P6"},
    )
    headers = {"Authorization": f"Bearer {dang_ky.json()['access_token']}"}
    trong = await api.get("/api/v1/chat/me/profile", headers=headers)
    assert trong.status_code == 200
    assert trong.json()["tone"] is None

    cap = await api.patch(
        "/api/v1/chat/me/profile",
        headers=headers,
        json={"role_note": "phụ trách STT", "tone": "ngắn gọn", "interests": ["họp"]},
    )
    assert cap.status_code == 200, cap.text
    assert cap.json()["tone"] == "ngắn gọn"
    assert cap.json()["role_note"] == "phụ trách STT"

    sai = await api.patch(
        "/api/v1/chat/me/profile",
        headers=headers,
        json={"tone": "hài hước"},
    )
    assert sai.status_code == 422
