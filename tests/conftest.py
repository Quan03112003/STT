from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.config import get_settings
from src.db import Base, models  # noqa: F401  — import `models` để nạp bảng vào Base.metadata
from src.db.session import get_db
from src.main import app
from src.services import agent_telemetry_service


@pytest.fixture(autouse=True)
def tat_risk_router(monkeypatch):
    """Ghim `CURATOR_RISK_ROUTER_ENABLED=false` cho MỌI test — cùng lý do như fixture dưới.

    Nguy hiểm hơn cờ rewriter một bậc: bật router ở `.env` (đúng việc phải làm khi test tay
    trên máy) khiến `curate_segments` gọi THẬT lên Modal GPU trong lúc chạy pytest. Hậu quả
    đo được: 6 test định tuyến đỏ vì nhận xác suất thật thay vì luật confidence mà chúng
    đang kiểm — và mỗi lần chạy suite là một lần đốt GPU trả tiền.

    Test nào CẦN router thì tự bật lại (xem `tests/test_agents/test_risk_router_curator.py`),
    và luôn stub ở ranh giới Modal chứ không gọi ra ngoài.
    """
    monkeypatch.setenv("CURATOR_RISK_ROUTER_ENABLED", "false")
    get_settings.cache_clear()
    from src.services import risk_assessor_router

    risk_assessor_router.reset_cache()
    risk_assessor_router.reset_prewarm_state()
    yield
    get_settings.cache_clear()
    risk_assessor_router.reset_cache()
    risk_assessor_router.reset_prewarm_state()


@pytest.fixture(autouse=True)
def tat_doi_chieu_rewriter(monkeypatch):
    """Ghim `QUERY_REWRITER_COMPARE=false` cho MỌI test.

    `Settings` đọc `.env` thật của máy dev. Ai bật cờ đối chiếu ở `.env` để so sánh
    DeepSeek vs Qwen là lập tức có một loạt test đỏ mà không đụng dòng code nào: nhánh
    compare không đi qua `chat_service.rewrite_query` nên các monkeypatch đang stub hàm đó
    bị vượt mặt, và test gọi thẳng LLM thật.

    Ghim luôn backend về `deepseek` và tắt dự phòng: production giờ chạy `modal`, mà test
    nào lỡ gọi `rewrite_query` không qua monkeypatch sẽ đánh thức nguyên một container GPU
    trên Modal — chậm, tốn tiền, và đỏ ngay khi CI không có credential Modal. Còn để nguyên
    `QUERY_REWRITER_FALLBACK=deepseek` thì một backend giả ném lỗi trong test sẽ lặng lẽ kéo
    theo lượt gọi thứ hai mà bài test không hề dựng — hỏng ở chỗ khó lần ra nhất.

    Test nào cần khác thì tự `monkeypatch.setenv` rồi `get_settings.cache_clear()`.
    """
    monkeypatch.setenv("QUERY_REWRITER_COMPARE", "false")
    monkeypatch.setenv("QUERY_REWRITER_BACKEND", "deepseek")
    monkeypatch.setenv("QUERY_REWRITER_FALLBACK", "none")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def tat_ghi_agent_telemetry(monkeypatch):
    """Unit test không được ghi telemetry vào database cấu hình thật của máy dev."""
    monkeypatch.setattr(
        agent_telemetry_service,
        "record_agent_invocation",
        lambda _agent_key, _success, **_details: None,
    )


@pytest_asyncio.fixture
async def client():
    """Async HTTP client for testing API endpoints."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def db_session():
    """DB SQLite in-memory riêng cho từng test — KHÔNG đụng tới Neon.

    StaticPool giữ đúng 1 connection nên mọi session dùng chung 1 DB trong bộ nhớ.
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest_asyncio.fixture
async def api(db_session: Session):
    """Client đã trỏ `get_db` sang DB test — dùng cho các endpoint cần database."""

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
def mock_llm():
    """Mock LLM to avoid calling OpenAI during tests.

    Usage in test:
        def test_something(mock_llm):
            # LLM calls will return mock response instead of hitting OpenAI
            ...
    """
    mock = AsyncMock()
    mock.ainvoke.return_value = AsyncMock(content="Mocked LLM response")
    return mock
