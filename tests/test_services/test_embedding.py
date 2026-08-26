"""Embedding: pytest không gọi Modal; client kiểm tra số chiều."""

import sys
import types

import pytest

from src.config import get_settings
from src.services import embedding as emb


def test_embed_texts_trong_pytest_khong_goi_modal(monkeypatch):
    goi: list[int] = []

    def fake_modal(_texts):
        goi.append(1)
        return [[0.0] * 1024]

    monkeypatch.setattr(emb, "_embed_modal", fake_modal)
    monkeypatch.setattr(emb, "_embed_local", lambda _t: None)
    assert emb.embed_texts(["Nhóm chốt DeepSeek"]) is None
    assert goi == []


def test_embed_modal_kiem_so_chieu(monkeypatch):
    class _Encode:
        def remote(self, texts):
            return [[0.1] * 1024 for _ in texts]

    class _Fake:
        encode = _Encode()

    class _Lop:
        def __call__(self):
            return _Fake()

    monkeypatch.setattr(
        emb,
        "get_settings",
        lambda: type(
            "S",
            (),
            {
                "modal_embed_app_name": "p034-embed",
                "modal_embed_class_name": "VietnameseEmbedder",
                "modal_environment": "main",
            },
        )(),
    )
    fake_modal = types.ModuleType("modal")

    class _Cls:
        @staticmethod
        def from_name(app, name, environment_name=None):
            assert environment_name == "main"
            return _Lop()

    fake_modal.Cls = _Cls
    monkeypatch.setitem(sys.modules, "modal", fake_modal)
    vecs = emb._embed_modal(["a", "b"])
    assert len(vecs) == 2
    assert len(vecs[0]) == 1024


# ---- embed_query: đường truy hồi ở tiến trình web, KHÔNG được nạp model ----


@pytest.fixture
def backend_local(monkeypatch):
    """`.env` của máy dev đang để `modal`; test này nói về nhánh local nên phải ghim lại."""
    monkeypatch.setenv("EMBEDDING_BACKEND", "local")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_embed_query_khong_nap_model_local(monkeypatch, backend_local):
    """Bất biến chống OOM: chưa có model trong RAM thì trả None, tuyệt đối không nạp.

    Đây là hàm chạy trên `POST /api/v1/chat` trong tiến trình web. Nạp
    `SentenceTransformer` (~1GB) ở đó là bị kernel giết trên Render 512MB — mà OOM kill
    không phải exception, nên không có `try/except` nào cứu được. Test này canh đúng chỗ đó.
    """
    monkeypatch.setattr(emb, "_model", None)
    monkeypatch.setattr(
        emb, "_tai_model", lambda: pytest.fail("embed_query KHÔNG được nạp model")
    )
    assert emb.embed_query("nhóm chốt gì?") is None


def test_embed_query_dung_model_neu_da_co_san(monkeypatch, backend_local):
    """Model đã nằm sẵn trong RAM (worker, hoặc dev máy khoẻ) thì vẫn dùng bình thường."""
    monkeypatch.setattr(emb, "_model", object())
    monkeypatch.setattr(emb, "_embed_local", lambda _t: [[0.5] * 1024])
    assert emb.embed_query("nhóm chốt gì?") == [0.5] * 1024


def test_embed_query_modal_loi_thi_ve_none(monkeypatch):
    """Modal chết → truy hồi chạy full-text, KHÔNG rơi xuống model local (đúng chính sách
    đã chốt ở commit "Khong fallback local khi Modal embedding loi - tranh OOM lan 2")."""
    monkeypatch.setenv("EMBEDDING_BACKEND", "modal")
    get_settings.cache_clear()
    monkeypatch.setattr(
        emb, "_embed_modal", lambda _t: (_ for _ in ()).throw(RuntimeError("Modal sập"))
    )
    monkeypatch.setattr(
        emb, "_embed_local", lambda _t: pytest.fail("không được rơi xuống local")
    )
    try:
        assert emb.embed_query("nhóm chốt gì?") is None
    finally:
        get_settings.cache_clear()


def test_embed_query_rong_thi_khong_lam_gi(monkeypatch, backend_local):
    monkeypatch.setattr(
        emb, "_embed_modal", lambda _t: pytest.fail("câu rỗng không được gọi backend")
    )
    assert emb.embed_query("   ") is None
