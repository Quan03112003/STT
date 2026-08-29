"""Stage-1 QueryRewriter (Qwen2.5-7B + LoRA, 4-bit) on Modal GPU.

    modal run    deploy/modal_query_rewriter.py     # smoke, ephemeral
    modal deploy deploy/modal_query_rewriter.py     # deploy

Chạy từ gốc repo P-034; workspace lấy theo `modal profile` đang hoạt động, cùng chỗ với
`p034-stt-gpu` / `p034-risk-assessor-v23`.

Sibling of `src/modal/modal_embed.py`; same workspace conventions, separate app because
this one needs a GPU and a 15 GB image.

WHAT THIS RETURNS AND WHY
-------------------------
`rewrite()` returns `{"query": str}` — deliberately the exact shape of
`RewrittenQuery` in `src/agents/nodes/query_rewriter.py`. Production gets its rewrite
through `get_structured_llm(RewrittenQuery)`, i.e. function calling, which a LoRA
adapter cannot produce; returning the schema's dict here means the call site needs a
thin wrapper rather than a new contract.

It also mirrors production's failure behaviour: any error returns the ORIGINAL query
instead of raising. A rewriter outage must degrade retrieval, never break chat.

THE ADAPTER IS PINNED BY HASH
-----------------------------
`stage1_adapter/adapter` is FROZEN (`configs/LOCKED.json`). The container verifies the
sha256 at startup and refuses to serve on mismatch: silently serving a different
adapter would invalidate every number in the Golden V2 benchmark that justified
deploying this one.

Stage-2 is NOT deployable here — it was rejected on that benchmark
(`docs/DEPLOYMENT_DECISION.md`).
"""

from __future__ import annotations

from pathlib import Path

import modal

APP_NAME = "p034-query-rewriter"
BASE_MODEL = "Qwen/Qwen2.5-7B-Instruct"
STAGE1_SHA256 = "7c9d4fb23102ac11c9a9369aa01a37074a4c340a72f9177c820a19c9e697bde0"

ADAPTER_REMOTE = "/adapter"
COMMON_REMOTE = "/contract/common.py"
MAX_NEW_TOKENS = 64

# Locked prompt contract lives in query_rewriter_finetune/common.py and is copied into
# the image rather than restated here — Stage-1 was trained on that exact SYSTEM_PROMPT,
# and a paraphrase at serving time is a silent distribution shift.
# Đường dẫn suy ra từ VỊ TRÍ FILE NÀY, không hardcode máy ai cả. Bản gốc trỏ tuyệt đối
# vào ~/Documents/FineTune-QueryRewriter — sau khi dời artifact vào P-034 thì đường đó
# vừa sai vừa chỉ chạy được trên đúng một máy.
_ROOT = Path(__file__).resolve().parents[1]
_FT = _ROOT / "Finetune/query_rewriter_finetune"


def _download_base() -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(BASE_MODEL, ignore_patterns=["*.pt", "*.bin", "original/*"])


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "torch==2.4.0",
        index_url="https://download.pytorch.org/whl/cu121",
    )
    .pip_install(
        "transformers>=4.44,<5",
        "peft>=0.11",
        "accelerate>=0.33",
        "bitsandbytes>=0.43",
        "safetensors>=0.4",
        "huggingface_hub>=0.24",
        "sentencepiece",
    )
    .run_function(_download_base)
    .add_local_dir(str(_FT / "stage1_adapter/adapter"), ADAPTER_REMOTE, copy=True)
    .add_local_file(str(_FT / "common.py"), COMMON_REMOTE, copy=True)
)

app = modal.App(APP_NAME, image=image)


@app.cls(
    # T4, not L4. Qwen2.5-7B in 4-bit nf4 needs ~5 GB, so it fits T4's 16 GB with room to
    # spare, and the load path below already falls back to fp16 on pre-Ampere cards.
    # Cost reasoning: this class generates at most MAX_NEW_TOKENS=64, so wall time per call
    # is dominated by the 5-minute idle window, not by throughput. Idle is billed at the
    # GPU's hourly rate either way, so the cheaper card wins even though it is slower.
    gpu="T4",
    # Scales to zero between meetings; a cold start pays the 4-bit load, not a download,
    # because the base model is baked into the image.
    scaledown_window=300,
    timeout=300,
    max_containers=2,
)
class QueryRewriter:
    @modal.enter()
    def load(self) -> None:
        import hashlib
        import importlib.util
        import os
        import sys

        import torch
        from peft import PeftModel
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            BitsAndBytesConfig,
        )

        weights = os.path.join(ADAPTER_REMOTE, "adapter_model.safetensors")
        digest = hashlib.sha256()
        with open(weights, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        actual = digest.hexdigest()
        if actual != STAGE1_SHA256:
            raise RuntimeError(
                "STAGE-1 ADAPTER INTEGRITY CHECK FAILED\n"
                f"  expected {STAGE1_SHA256}\n  actual   {actual}\n"
                "Refusing to serve: this is not the adapter the Golden V2 benchmark "
                "measured."
            )
        print(f"[stage1] adapter sha256 verified {actual[:16]}...")

        spec = importlib.util.spec_from_file_location("_contract", COMMON_REMOTE)
        contract = importlib.util.module_from_spec(spec)
        sys.modules["_contract"] = contract
        spec.loader.exec_module(contract)
        self.contract = contract

        self.tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL, trust_remote_code=True)
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token
        self.tokenizer.padding_side = "left"

        major, _ = torch.cuda.get_device_capability()
        compute_dtype = torch.bfloat16 if major >= 8 else torch.float16
        bnb = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=compute_dtype,
        )
        base = AutoModelForCausalLM.from_pretrained(
            BASE_MODEL,
            quantization_config=bnb,
            device_map={"": 0},
            trust_remote_code=True,
            attn_implementation="sdpa",
        )
        base.config.use_cache = True
        self.model = PeftModel.from_pretrained(base, ADAPTER_REMOTE)
        self.model.eval()
        print(f"[stage1] ready on {torch.cuda.get_device_name(0)} ({compute_dtype})")

    def _render_history(self, history) -> str:
        """Accepts production's pre-rendered string or a message list."""
        c = self.contract
        if isinstance(history, str):
            return history.strip() or c.EMPTY_HISTORY
        if not history:
            return c.EMPTY_HISTORY
        label = {"user": c.USER_LABEL, "assistant": c.AI_LABEL}
        lines = [
            f"{label.get(m['role'], c.USER_LABEL)}: {c.collapse_ws(m['content'])}"
            for m in history
        ]
        return "\n".join(lines[-2 * c.MAX_HISTORY_TURNS :])

    @modal.method()
    def rewrite(self, message: str, history=None) -> dict:
        """`{"query": str}` — same shape as production's RewrittenQuery."""
        import torch

        text = (message or "").strip()
        if not text:
            return {"query": ""}
        try:
            c = self.contract
            messages = [
                {"role": "system", "content": c.SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": c.build_user_content(self._render_history(history), text),
                },
            ]
            prompt = self.tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            ids = self.tokenizer(prompt, return_tensors="pt").to("cuda")
            with torch.no_grad():
                out = self.model.generate(
                    **ids,
                    max_new_tokens=MAX_NEW_TOKENS,
                    do_sample=False,
                    pad_token_id=self.tokenizer.pad_token_id,
                )
            gen = self.tokenizer.decode(
                out[0][ids["input_ids"].shape[1] :], skip_special_tokens=True
            ).strip()
            gen = gen.splitlines()[0].strip() if gen else ""
            return {"query": gen or text}
        except Exception as exc:  # mirrors production: degrade, never break chat
            print(f"[stage1] rewrite failed, returning original: {exc}")
            return {"query": text}

    @modal.method()
    def health(self) -> dict:
        return {
            "app": APP_NAME,
            "base_model": BASE_MODEL,
            "adapter_sha256": STAGE1_SHA256,
            "stage": "stage1_general_viwiki (LOCKED)",
        }


@app.local_entrypoint()
def main() -> None:
    """Smoke: the coreference case from the Golden V2 report."""
    rewriter = QueryRewriter()
    print(rewriter.health.remote())

    cases = [
        (
            "Nó có giới hạn gì không?",
            [
                {"role": "user", "content": "Nhóm mình chốt dùng Neo4j cho phần graph chưa?"},
                {"role": "assistant", "content": "Rồi, team đã chốt Neo4j."},
            ],
        ),
        ("Neo4j là gì?", []),
        ("", []),
    ]
    for message, history in cases:
        print(f"  {message!r:45} -> {rewriter.rewrite.remote(message, history)}")
