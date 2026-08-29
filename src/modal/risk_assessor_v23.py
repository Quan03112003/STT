"""Modal GPU service cho Risk Assessor V2.3 — router sản xuất (chỉ inference).

Deploy (workspace `chirio2tien` — do chủ dự án chỉ định, cùng chỗ với p034-stt-gpu và
p034-query-rewriter đang chạy):

    modal profile activate chirio2tien
    .venv/bin/python scripts/upload_risk_assessor_v23_modal.py   # một lần: lora/ + heads.pt + tokenizer/
    modal deploy src/modal/risk_assessor_v23.py

HỢP ĐỒNG ĐẦU VÀO — SAO Y BẢN TRAIN, KHÔNG PHẢI PROMPT PRODUCTION.
`build_prompt` dưới đây sao nguyên văn `scripts/risk_assessor_model.py` (đúng file đã dùng để
train trên Kaggle). Model chỉ thấy PhoWhisper RAW + hàng xóm + confidence — không bao giờ
thấy Gold hay bản DeepSeek. Sửa một ký tự trong chuỗi này là lệch phân bố huấn luyện và
ngưỡng 0.29 đã đóng băng không còn đúng nữa.

CHI TIẾT SỐ HỌC PHẢI GIỮ (xem output_v23/train_risk_assessor_qwen.py):
  * RIGHT padding — heads đọc `attention_mask.sum(1) - 1`; padding trái là đọc nhầm ô pad.
  * `max_length=384`, truncation — đúng `max_len` lúc train.
  * `P(Need-Curator) = softmax(logits["need_curator"])[:, 1]`.
  * heads fp32 trên backbone 4-bit — chính là chỗ đọc ra ngưỡng định tuyến.
"""

from __future__ import annotations

import time
from pathlib import Path

import modal

APP_NAME = "p034-risk-assessor-v23"
BASE_MODEL = "Qwen/Qwen2.5-3B-Instruct"
VOLUME_NAME = "p034-risk-assessor-models"
MODEL_ROOT = Path("/models/risk_assessor_v23")
LORA_PATH = MODEL_ROOT / "lora"
HEADS_PATH = MODEL_ROOT / "heads.pt"
TOKENIZER_PATH = MODEL_ROOT / "tokenizer"

# Nguồn artifact trong repo (upload lên volume bằng script ở docstring).
ARTIFACT_SOURCE = "Finetune/curator_finetune/kaggle_risk_assessor/output_v23/risk_assessor_qwen3b"

# Chốt sha256 ĐÚNG bộ trọng số mà ngưỡng 0.29 được đóng băng trên đó. Phục vụ một checkpoint
# khác mà không ai biết = ngưỡng mất hết ý nghĩa, và benchmark V2.3 không còn mô tả hệ thống
# đang chạy. Kiểm ngay lúc container khởi động, lệch là fail-fast.
ADAPTER_SHA256 = "039182071b7373a2d7abb133c6ffea533bf2d10c841aa83691003a13bb2b43d3"
HEADS_SHA256 = "fc184deeecdffdaf2d6ceb341ef1aeeee16c9756863fa6fca9123bc2532ba69c"

TRAIN_MAX_LEN = 384
MAX_BATCH = 16

TARGETS: dict[str, list[str]] = {
    "asr_risk": ["LOW", "MEDIUM", "HIGH"],
    "technical_risk": ["LOW", "MEDIUM", "HIGH"],
    "number_risk": ["LOW", "MEDIUM", "HIGH"],
    "abnormal_risk": ["LOW", "MEDIUM", "HIGH"],
    "needs_correction": ["NO", "YES"],
    "need_curator": ["NO", "YES"],
}


def build_prompt(rec: dict) -> str:
    """Sao y `scripts/risk_assessor_model.build_prompt`. KHÔNG sửa."""
    conf = rec.get("confidence")
    return (
        "Đánh giá rủi ro của đoạn transcript tiếng Việt do PhoWhisper tạo ra.\n"
        f"Độ tin cậy ASR: {'không có' if conf is None else f'{float(conf):.3f}'}\n"
        f"Đoạn trước: {(rec.get('prev_raw') or '(không có)')[:300]}\n"
        f"Đoạn sau: {(rec.get('next_raw') or '(không có)')[:300]}\n"
        f"ĐOẠN CẦN ĐÁNH GIÁ:\n{rec['text_raw']}"
    )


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
        "peft>=0.19",
        "bitsandbytes>=0.45",
    )
    .run_function(_download_base)
)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
app = modal.App(APP_NAME, image=image)


@app.cls(gpu="L4", volumes={"/models": volume}, timeout=600, scaledown_window=300)
class RiskAssessorV23:
    @modal.enter()
    def load(self) -> None:
        started = time.perf_counter()
        for path in (LORA_PATH / "adapter_config.json", HEADS_PATH):
            if not path.exists():
                raise RuntimeError(f"Thiếu artifact Risk Assessor: {path}")

        import hashlib

        for path, expected in (
            (LORA_PATH / "adapter_model.safetensors", ADAPTER_SHA256),
            (HEADS_PATH, HEADS_SHA256),
        ):
            got = hashlib.sha256(path.read_bytes()).hexdigest()
            if got != expected:
                raise RuntimeError(
                    f"{path.name} sha256 lệch: cần {expected}, có {got}. "
                    "Upload lại bằng scripts/upload_risk_assessor_v23_modal.py."
                )

        import torch
        import torch.nn as nn
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        tok_src = str(TOKENIZER_PATH) if TOKENIZER_PATH.exists() else BASE_MODEL
        self.tokenizer = AutoTokenizer.from_pretrained(tok_src)
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token
        # RIGHT padding — bắt buộc, xem docstring.
        self.tokenizer.padding_side = "right"

        base = AutoModelForCausalLM.from_pretrained(
            BASE_MODEL,
            device_map="auto",
            quantization_config=BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.float16,
            ),
        )
        backbone = PeftModel.from_pretrained(base, str(LORA_PATH)).eval()
        self._trunk = backbone.get_decoder() if hasattr(backbone, "get_decoder") else None
        self.backbone = backbone

        hidden = base.config.hidden_size
        self.heads = nn.ModuleDict(
            {
                name: nn.Linear(hidden, len(classes), dtype=torch.float32)
                for name, classes in TARGETS.items()
            }
        )
        self.heads.load_state_dict(torch.load(HEADS_PATH, map_location="cpu", weights_only=True))
        self.heads.to(backbone.device).eval()
        print(f"[RISK-V23] model_ready elapsed_s={time.perf_counter() - started:.3f}")

    def _forward(self, input_ids, attention_mask) -> dict:
        import torch

        if self._trunk is not None:
            h = self._trunk(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        else:
            h = self.backbone(
                input_ids=input_ids, attention_mask=attention_mask, output_hidden_states=True
            ).hidden_states[-1]
        idx = attention_mask.sum(dim=1) - 1
        pooled = h[torch.arange(h.size(0), device=h.device), idx].float()
        return {name: head(pooled) for name, head in self.heads.items()}

    @modal.method()
    def health(self) -> dict:
        return {
            "ok": True,
            "app": APP_NAME,
            "base_model": BASE_MODEL,
            "artifact_source": ARTIFACT_SOURCE,
            "train_max_len": TRAIN_MAX_LEN,
        }

    @modal.method()
    def assess(self, records: list[dict]) -> list[dict]:
        """Chấm rủi ro một lô. Trả `[{"id", "need_curator_prob", "needs_correction_prob"}]`.

        KHÔNG tự quyết định gọi hay không gọi Curator ở đây — ngưỡng nằm ở
        `services/risk_assessor_router.py`, đọc từ artifact benchmark đã đóng băng.
        """
        import torch

        for i, rec in enumerate(records):
            if not str(rec.get("id") or "").strip():
                raise ValueError(f"records[{i}] thiếu id")
            if "text_raw" not in rec:
                raise ValueError(f"records[{i}] thiếu text_raw")

        out: list[dict] = []
        for start in range(0, len(records), MAX_BATCH):
            lot = records[start : start + MAX_BATCH]
            enc = self.tokenizer(
                [build_prompt(r) for r in lot],
                truncation=True,
                max_length=TRAIN_MAX_LEN,
                padding=True,
                return_tensors="pt",
            )
            ids = enc["input_ids"].to(self.backbone.device)
            mask = enc["attention_mask"].to(self.backbone.device)
            with torch.inference_mode():
                logits = self._forward(ids, mask)
            need = torch.softmax(logits["need_curator"].float().cpu(), -1)[:, 1]
            corr = torch.softmax(logits["needs_correction"].float().cpu(), -1)[:, 1]
            for rec, p_need, p_corr in zip(lot, need, corr, strict=True):
                out.append(
                    {
                        "id": rec["id"],
                        "need_curator_prob": round(float(p_need), 6),
                        "needs_correction_prob": round(float(p_corr), 6),
                    }
                )
        return out
