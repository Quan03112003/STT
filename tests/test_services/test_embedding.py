"""Embedding: pytest không gọi Modal; client kiểm tra số chiều."""

import sys
import types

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
