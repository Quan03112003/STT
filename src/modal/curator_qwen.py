"""Modal GPU service cho Curator Qwen2.5-7B-Instruct + Stage-1 LoRA (chỉ inference).

Deploy:

    modal profile activate thangg05
    .venv/bin/python scripts/upload_curator_qwen_modal.py     # một lần
    modal deploy src/modal/curator_qwen.py

HỢP ĐỒNG PROMPT — BÁM ĐÚNG BỘ DỮ LIỆU HUẤN LUYỆN, KHÔNG DÙNG PROMPT PRODUCTION.

`agents/nodes/curator.py::CURATOR_PROMPT` là prompt 3 tầng rất dài kèm glossary, viết cho
DeepSeek. Adapter này KHÔNG hề thấy prompt đó lúc train: dữ liệu `curator_train_v1`
(scripts/build_curator_stage1_dataset.py) chỉ có một câu system ngắn + khối user thuần.
Nhồi prompt production vào đây là đẩy model ra ngoài phân bố huấn luyện — kết quả đối chiếu
sẽ đo nhầm "prompt lệch" thành "model kém". Vì vậy SYSTEM/USER dưới đây sao y bản train.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import modal

APP_NAME = "p034-curator-qwen"
BASE_MODEL = "Qwen/Qwen2.5-7B-Instruct"
VOLUME_NAME = "p034-curator-models"
MODEL_ROOT = Path("/models/curator_stage1")
ADAPTER_PATH = MODEL_ROOT / "adapter_model.safetensors"
# Qwen Curator candidate = Qwen2.5-7B-Instruct + IT85 checkpoint-22 (the immutable Curator
# fallback). Pinned by hash, verified at container start, fail-fast on mismatch: silently
# serving a different adapter is how a rejected experiment reaches production unnoticed.
ADAPTER_SHA256 = "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8"
ADAPTER_SOURCE = "Finetune/curator_finetune/runs/fallbacks/curator_stage1_it85_checkpoint22"

# Previous candidate ("curator_stage1_full", Finetune/Curator-Final/curator-stage1-full-t4).
# KEPT ON DISK for rollback - swap this value into ADAPTER_SHA256 and re-upload to revert.
# Not deleted, but no longer the served model.
ROLLBACK_ADAPTER_SHA256 = "27efca4d6a41246f3977f9c3efe8455c01ed7453001e1bb79063aa48c88b7f79"
ROLLBACK_ADAPTER_SOURCE = "Finetune/Curator-Final/curator-stage1-full-t4/curator_stage1_full/adapter"

# Adapters that must NEVER be served: rejected or superseded experiments. Checked explicitly
# so a wrong `modal volume put` fails loudly instead of quietly changing model behaviour.
FORBIDDEN_ADAPTER_SHA256 = {
    "9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574": "Repair V1",
    "16e1cd989f8383d93e0503b5ada11904d176bd14b87d8dcceb4a0ab89545747b": "Government V1",
    "76d473d459b478887e4bb40be164d70d483aa30ae5d13fe0ae4e932344fde7ef": "Government V2",
    "fe0d08806bec9737699cf8e1cf8b62823e1555b887fd33c6cfbf2a07ec5104da": "LR probe 3e-5",
    "7e3c293e96582728d3f7656be5fef91451894816294a69fc182f3e470459bd2d": "LR probe 1e-4",
}

# Đúng chuỗi trong scripts/build_curator_stage1_dataset.py — sửa một ký tự là lệch contract.
SYSTEM = (
    "Bạn là chuyên gia sửa transcript ASR tiếng Việt. Sửa lỗi nhận dạng, thuật ngữ kỹ "
    "thuật, dấu câu và viết hoa dựa trên ngữ cảnh. Giữ nguyên ý, từ đệm và lặp lại thực sự "
    "được nói. Không tóm tắt, không diễn giải, không thêm hoặc bớt nội dung. Không gộp/tách "
    'đoạn và phải giữ nguyên segment ID. Trả về JSON duy nhất dạng {"segments":[{"id":"S1",'
    '"text":"..."}]}.'
)
USER_HEADER = "=== CÁC ĐOẠN CẦN SỬA ==="

# checkpoint-22 train ở max_seq_length=2048 (kể cả phần đáp án) - xem
# runs/fallbacks/curator_stage1_it85_checkpoint22/training_config.json. Vượt ngưỡng này model
# chưa từng thấy, nên báo lên log thay vì âm thầm sinh bừa.
TRAIN_MAX_SEQ = 2048
MAX_NEW_TOKENS = 768  # train: longest_supervised=491 token; chừa biên cho lô 8 đoạn dài


def _download_base() -> None:
    from transformers import AutoModelForCausalLM, AutoTokenizer

    AutoTokenizer.from_pretrained(BASE_MODEL)
    AutoModelForCausalLM.from_pretrained(BASE_MODEL)


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "torch",
        "transformers>=4.51",
        "accelerate",
        "peft>=0.15",
        "bitsandbytes>=0.45",
    )
    .run_function(_download_base)
)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
app = modal.App(APP_NAME, image=image)


def _stamp(start_ms: int) -> str:
    """` | MM:SS` y hệt builder dữ liệu train.

    CHÚ Ý lệch có chủ đích với `formatting.ms_to_mmss`: quá 1 giờ thì hàm production đổi
    sang `H:MM:SS`, còn builder cứ cộng dồn phút (`75:30`). Ở đây theo builder vì đó là thứ
    model đã học.
    """
    return f" | {int(start_ms) // 60000:02d}:{int(start_ms) // 1000 % 60:02d}"


def build_messages(segments: list[dict]) -> list[dict]:
    """Dựng đúng cặp (system, user) mà adapter được huấn luyện."""
    lines = []
    for seg in segments:
        stamp = _stamp(seg["start_ms"]) if seg.get("start_ms") is not None else ""
        lines.append(f"[{seg['id']}{stamp}] {seg['text']}")
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": USER_HEADER + "\n" + "\n".join(lines)},
    ]


@app.cls(gpu="L4", volumes={"/models": volume}, timeout=600, scaledown_window=300)
class CuratorQwen:
    @modal.enter()
    def load(self) -> None:
        started = time.perf_counter()
        if not ADAPTER_PATH.exists() or not (MODEL_ROOT / "adapter_config.json").exists():
            raise RuntimeError(f"Thiếu adapter Curator trong {MODEL_ROOT}")

        import hashlib

        got = hashlib.sha256(ADAPTER_PATH.read_bytes()).hexdigest()
        if got in FORBIDDEN_ADAPTER_SHA256:
            raise RuntimeError(
                f"adapter bị cấm phục vụ: {FORBIDDEN_ADAPTER_SHA256[got]} (sha256={got}). "
                "Đây là adapter thí nghiệm đã bị loại, không được chạy production."
            )
        if got != ADAPTER_SHA256:
            raise RuntimeError(
                f"adapter sha256 lệch: cần {ADAPTER_SHA256} (checkpoint-22), có {got}. "
                "Upload lại bằng scripts/upload_curator_qwen_modal.py."
            )

        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        self.tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL)
        self.tokenizer.padding_side = "left"
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token

        base = AutoModelForCausalLM.from_pretrained(
            BASE_MODEL,
            device_map="auto",
            quantization_config=BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                # train dùng fp16 (training_config.compute_dtype=torch.float16)
                bnb_4bit_compute_dtype=torch.float16,
            ),
        )
        self.model = PeftModel.from_pretrained(base, str(MODEL_ROOT)).eval()
        print(f"[CURATOR-QWEN] model_ready elapsed_s={time.perf_counter() - started:.3f}")

    @modal.method()
    def health(self) -> dict:
        return {
            "ok": True,
            "app": APP_NAME,
            "base_model": BASE_MODEL,
            "adapter_sha256": ADAPTER_SHA256,
            "train_max_seq": TRAIN_MAX_SEQ,
        }

    @modal.method()
    def curate(self, segments: list[dict]) -> dict:
        """Làm sạch MỘT lô đoạn. Trả `{"segments":[{"id","text"}], "meta": {...}}`.

        KHÔNG tự sửa/điền đoạn thiếu ở đây — client (`services/modal_curator.py`) và node
        Curator mới là chỗ giữ bất biến 1-1. Modal chỉ trả đúng thứ model sinh ra, kèm
        `raw` khi parse hỏng để còn soi được lúc đối chiếu.
        """
        import torch

        for i, seg in enumerate(segments):
            if not str(seg.get("id") or "").strip():
                raise ValueError(f"segments[{i}] thiếu id")
            if "text" not in seg:
                raise ValueError(f"segments[{i}] thiếu text")

        started = time.perf_counter()
        messages = build_messages(segments)
        text = self.tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = self.tokenizer([text], return_tensors="pt")
        inputs = {k: v.to(self.model.device) for k, v in inputs.items()}
        prompt_tokens = int(inputs["input_ids"].shape[1])
        over_train_window = prompt_tokens > TRAIN_MAX_SEQ
        if over_train_window:
            print(
                f"[CURATOR-QWEN] WARN prompt_tokens={prompt_tokens} > train_max_seq="
                f"{TRAIN_MAX_SEQ} (ngoài phân bố huấn luyện)"
            )

        with torch.inference_mode():
            output = self.model.generate(
                **inputs,
                do_sample=False,
                max_new_tokens=MAX_NEW_TOKENS,
                pad_token_id=self.tokenizer.pad_token_id,
            )
        decoded = self.tokenizer.batch_decode(
            output[:, prompt_tokens:], skip_special_tokens=True
        )[0].strip()

        meta = {
            "prompt_tokens": prompt_tokens,
            "over_train_window": over_train_window,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

        try:
            payload = json.loads(decoded)
            rows = payload["segments"]
            out = [
                {"id": str(r["id"]).strip(), "text": str(r.get("text") or "").strip()}
                for r in rows
            ]
        except Exception as exc:
            print(f"[CURATOR-QWEN] parse_fail: {exc}")
            return {"segments": [], "meta": {**meta, "parse_error": str(exc)[:300], "raw": decoded[:2000]}}

        print(
            f"[CURATOR-QWEN] done in={len(segments)} out={len(out)} "
            f"prompt_tokens={prompt_tokens} elapsed_ms={meta['elapsed_ms']}"
        )
        return {"segments": out, "meta": meta}


@app.local_entrypoint()
def main() -> None:
    print(CuratorQwen().health.remote())
