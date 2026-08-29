"""Embedding tiếng Việt (CPU) trên Modal — workspace concainit452005 / environment main.

    # lần đầu (nếu máy chưa có token của workspace này):
    modal token new --profile concainit452005
    modal profile activate concainit452005
    modal deploy modal_embed.py
    modal run modal_embed.py

Tách khỏi `modal_app.py` (GPU PhoWhisper): image này chỉ có sentence-transformers.
"""

from __future__ import annotations

import modal

MODEL = "AITeamVN/Vietnamese_Embedding"
DIM = 1024


def _tai_model() -> None:
    from sentence_transformers import SentenceTransformer

    SentenceTransformer(MODEL)


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch", index_url="https://download.pytorch.org/whl/cpu")
    .pip_install("sentence-transformers>=3.0.0")
    .run_function(_tai_model)
)

app = modal.App("p034-embed", image=image)


@app.cls(cpu=2, memory=4096, scaledown_window=300, timeout=300)
class VietnameseEmbedder:
    @modal.enter()
    def nap(self) -> None:
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(MODEL)

    @modal.method()
    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vecs = self.model.encode(list(texts), normalize_embeddings=True)
        out: list[list[float]] = []
        for v in vecs:
            row = v.tolist() if hasattr(v, "tolist") else list(v)
            if len(row) != DIM:
                raise RuntimeError(f"embedding {len(row)} chiều, schema chờ {DIM}")
            out.append(row)
        return out


@app.local_entrypoint()
def main() -> None:
    vecs = VietnameseEmbedder().encode.remote(["Nhóm chốt dùng DeepSeek cho P-034"])
    print(f"ok {len(vecs)} vector × {len(vecs[0])} chiều")
