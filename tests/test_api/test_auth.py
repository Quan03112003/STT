"""Test module Auth: đăng ký, đăng nhập, refresh rotation, logout, phân quyền."""

import pytest

from src.api.endpoints.auth import REFRESH_COOKIE_NAME
from src.db.enums import UserRole
from src.db.models import User

REGISTER_PAYLOAD = {
    "email": "An.Nguyen@Example.com",
    "password": "matkhau-rat-manh",
    "full_name": "Nguyễn Văn An",
}


async def _register(api, **overrides):
    payload = REGISTER_PAYLOAD | overrides
    return await api.post("/api/v1/auth/register", json=payload)


@pytest.mark.asyncio
async def test_register_tra_ve_token_va_set_cookie(api):
    resp = await _register(api)

    assert resp.status_code == 201
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["access_token"]
    # email được chuẩn hoá về chữ thường
    assert body["user"]["email"] == "an.nguyen@example.com"
    assert body["user"]["role"] == UserRole.USER.value
    # refresh token chỉ nằm trong cookie, KHÔNG lộ ra body
    assert "refresh_token" not in body
    assert REFRESH_COOKIE_NAME in resp.cookies

    cookie_header = resp.headers["set-cookie"]
    assert "HttpOnly" in cookie_header
    assert "Path=/api/v1/auth" in cookie_header


@pytest.mark.asyncio
async def test_khong_luu_mat_khau_dang_thuong(api, db_session):
    await _register(api)

    user = db_session.query(User).one()
    assert user.password_hash != REGISTER_PAYLOAD["password"]
    assert user.password_hash.startswith("$2b$")  # bcrypt


@pytest.mark.asyncio
async def test_dang_ky_trung_email_tra_409(api):
    await _register(api)
    resp = await _register(api, email="an.nguyen@example.com")

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"


@pytest.mark.asyncio
async def test_mat_khau_qua_ngan_bi_chan(api):
    resp = await _register(api, password="ngan")
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_login_dung_va_sai_mat_khau(api):
    await _register(api)

    ok = await api.post(
        "/api/v1/auth/login",
        json={"email": "an.nguyen@example.com", "password": REGISTER_PAYLOAD["password"]},
    )
    assert ok.status_code == 200
    assert ok.json()["access_token"]

    sai = await api.post(
        "/api/v1/auth/login",
        json={"email": "an.nguyen@example.com", "password": "sai-mat-khau"},
    )
    assert sai.status_code == 401
    assert sai.json()["error"]["code"] == "invalid_credentials"


@pytest.mark.asyncio
async def test_login_email_khong_ton_tai_bao_loi_giong_sai_mat_khau(api):
    """Không được để lộ email nào đã đăng ký."""
    resp = await api.post(
        "/api/v1/auth/login",
        json={"email": "khong-ton-tai@example.com", "password": "gi-do-cung-duoc"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"


@pytest.mark.asyncio
async def test_me_can_access_token(api):
    resp = await _register(api)
    token = resp.json()["access_token"]

    khong_token = await api.get("/api/v1/auth/me")
    assert khong_token.status_code == 401
    assert khong_token.json()["error"]["code"] == "missing_token"

    token_bay = await api.get("/api/v1/auth/me", headers={"Authorization": "Bearer khong-phai-jwt"})
    assert token_bay.status_code == 401
    assert token_bay.json()["error"]["code"] == "invalid_token"

    ok = await api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    assert ok.json()["email"] == "an.nguyen@example.com"
    assert "password_hash" not in ok.json()


@pytest.mark.asyncio
async def test_refresh_xoay_token_va_thu_hoi_token_cu(api):
    await _register(api)
    cu = api.cookies.get(REFRESH_COOKIE_NAME)

    moi = await api.post("/api/v1/auth/refresh")
    assert moi.status_code == 200
    assert moi.json()["access_token"]

    token_moi = api.cookies.get(REFRESH_COOKIE_NAME)
    assert token_moi != cu  # rotation: mỗi lần refresh ra token khác

    # dùng lại token cũ phải bị từ chối
    api.cookies.set(REFRESH_COOKIE_NAME, cu)
    dung_lai = await api.post("/api/v1/auth/refresh")
    assert dung_lai.status_code == 401
    assert dung_lai.json()["error"]["code"] == "token_revoked"


@pytest.mark.asyncio
async def test_refresh_khong_co_cookie(api):
    resp = await api.post("/api/v1/auth/refresh")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "missing_token"


@pytest.mark.asyncio
async def test_logout_thu_hoi_refresh_token(api):
    await _register(api)

    resp = await api.post("/api/v1/auth/logout")
    assert resp.status_code == 204

    lai = await api.post("/api/v1/auth/refresh")
    assert lai.status_code == 401


@pytest.mark.asyncio
async def test_tai_khoan_bi_khoa_khong_dung_duoc_token(api, db_session):
    resp = await _register(api)
    token = resp.json()["access_token"]

    user = db_session.query(User).one()
    user.is_active = False
    db_session.commit()

    me = await api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 401
    assert me.json()["error"]["code"] == "account_disabled"


@pytest.mark.asyncio
async def test_endpoint_admin_chan_user_thuong(api, db_session):
    resp = await _register(api)
    token = resp.json()["access_token"]

    bi_chan = await api.get("/api/v1/auth/users", headers={"Authorization": f"Bearer {token}"})
    assert bi_chan.status_code == 403
    assert bi_chan.json()["error"]["code"] == "forbidden"

    # nâng quyền lên admin rồi thử lại
    user = db_session.query(User).one()
    user.role = UserRole.ADMIN
    db_session.commit()

    ok = await api.get("/api/v1/auth/users", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    assert len(ok.json()) == 1


@pytest.mark.asyncio
async def test_contacts_tra_ve_cac_user_khac(api):
    first = await _register(api, email="first@example.com", full_name="User First")
    token = first.json()["access_token"]

    await _register(api, email="second@example.com", full_name="User Second")

    resp = await api.get("/api/v1/auth/contacts", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["email"] == "second@example.com"
    assert body[0]["full_name"] == "User Second"


@pytest.mark.asyncio
async def test_chat_direct_message_duoc_luu_va_tra_ve(api):
    first = await _register(api, email="first@example.com", full_name="User First")
    first_token = first.json()["access_token"]

    second = await _register(api, email="second@example.com", full_name="User Second")
    second_id = second.json()["user"]["id"]

    create_conv = await api.post(
        "/api/v1/chat/conversations",
        headers={"Authorization": f"Bearer {first_token}"},
        json={"participant_id": second_id},
    )
    assert create_conv.status_code == 200
    conversation_id = create_conv.json()["id"]

    send = await api.post(
        f"/api/v1/chat/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {first_token}"},
        json={"content": "Xin chào"},
    )

    assert send.status_code == 200
    assert send.json()["content"] == "Xin chào"

    history = await api.get(
        f"/api/v1/chat/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {first_token}"},
    )
    assert history.status_code == 200
    assert len(history.json()) == 1


@pytest.mark.asyncio
async def test_google_login_redirect_sang_google(api, monkeypatch):
    from src.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fake-client-id.apps.googleusercontent.com")

    try:
        resp = await api.get("/api/v1/auth/google/login", follow_redirects=False)

        assert resp.status_code == 307
        location = resp.headers["location"]
        assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
        assert "client_id=fake-client-id" in location
        assert "response_type=code" in location
        assert "state=" in location
        assert "oauth_state" in resp.cookies
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_google_callback_sai_state_bi_chan(api):
    api.cookies.set("oauth_state", "state-that")
    resp = await api.get(
        "/api/v1/auth/google/callback",
        params={"code": "fake-code", "state": "state-gia-mao"},
        follow_redirects=False,
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_state"
