import pytest


@pytest.mark.asyncio
async def test_health(client):
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"


@pytest.mark.asyncio
async def test_chat_empty_message(client):
    response = await client.post("/api/v1/chat", json={"message": ""})
    assert response.status_code == 401  # RAG chat bắt buộc đăng nhập


@pytest.mark.asyncio
async def test_agent_status(client):
    response = await client.get("/api/v1/status")
    assert response.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/admin/dashboard",
        "/api/v1/admin/users",
        "/api/v1/admin/files",
        "/api/v1/admin/jobs",
    ],
)
async def test_admin_routes_are_registered(client, path):
    response = await client.get(path)
    assert response.status_code == 401
