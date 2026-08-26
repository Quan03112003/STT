"""Modal GPU service for TemplateParser Qwen V5 checkpoint-77 (inference only)."""

from __future__ import annotations

import json
from pathlib import Path

import modal

APP_NAME = "p034-templateparser-v5"
BASE_MODEL = "Qwen/Qwen3-4B-Instruct-2507"
VOLUME_NAME = "p034-templateparser-models"
MODEL_ROOT = Path("/models/templateparser_v5")
ADAPTER_PATH = MODEL_ROOT / "adapter_model.safetensors"

PROMPT = """Classify exactly one DOCX scanner candidate. Return only one strict JSON object with keys is_placeholder, field_key, semantic_group, field_type, person_role, party_role. Never invent a placeholder when context is insufficient. Candidate:\n{candidate}"""


def _download_base() -> None:
    from transformers import AutoModelForCausalLM, AutoTokenizer

    AutoTokenizer.from_pretrained(BASE_MODEL)
    AutoModelForCausalLM.from_pretrained(BASE_MODEL)


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch", "transformers>=4.51", "accelerate", "peft>=0.15", "bitsandbytes>=0.45", "pydantic>=2.10")
    .run_function(_download_base)
)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
app = modal.App(APP_NAME, image=image)


@app.cls(gpu="T4", volumes={"/models": volume}, timeout=600, scaledown_window=300)
class TemplateParserV5:
    @modal.enter()
    def load(self) -> None:
        if not ADAPTER_PATH.exists() or not (MODEL_ROOT / "adapter_config.json").exists():
            raise RuntimeError(f"Missing V5 adapter in {MODEL_ROOT}")
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        self.tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL)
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
        self.model = PeftModel.from_pretrained(base, str(MODEL_ROOT)).eval()

    @modal.method()
    def health(self) -> dict:
        return {"ok": True, "app": APP_NAME, "base_model": BASE_MODEL, "adapter": "checkpoint-77"}

    @modal.method()
    def predict_candidates(self, candidates: list[dict]) -> list[dict]:
        import torch

        required = {"raw", "context_before", "previous_line", "context_after"}
        results = []
        for candidate in candidates:
            if set(candidate) != required:
                raise ValueError(f"candidate keys must be exactly {sorted(required)}")
            messages = [{"role": "user", "content": PROMPT.format(candidate=json.dumps(candidate, ensure_ascii=False))}]
            text = self.tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
            inputs = self.tokenizer(text, return_tensors="pt").to(self.model.device)
            with torch.inference_mode():
                output = self.model.generate(
                    **inputs, do_sample=False, max_new_tokens=256, pad_token_id=self.tokenizer.eos_token_id
                )
            decoded = self.tokenizer.decode(output[0, inputs.input_ids.shape[1] :], skip_special_tokens=True).strip()
            value = json.loads(decoded)
            if not isinstance(value, dict):
                raise ValueError("model response must be a JSON object")
            results.append(value)
        return results


@app.local_entrypoint()
def main() -> None:
    print(TemplateParserV5().health.remote())
