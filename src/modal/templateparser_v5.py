"""Modal GPU service for TemplateParser Qwen V5 checkpoint-77 (inference only)."""

from __future__ import annotations

import json
import time
from contextlib import nullcontext
from pathlib import Path

import modal

APP_NAME = "p034-templateparser-v5"
BASE_MODEL = "Qwen/Qwen3-4B-Instruct-2507"
VOLUME_NAME = "p034-templateparser-models"
MODEL_ROOT = Path("/models/templateparser_v5")
ADAPTER_PATH = MODEL_ROOT / "adapter_model.safetensors"
MICRO_BATCH_SIZE = 8
_ALLOWED_FIELD_TYPES = {"text", "date", "currency", "number"}

PROMPT = """Classify exactly one DOCX scanner candidate. Return only one strict JSON object with keys is_placeholder, field_key, semantic_group, field_type, person_role, party_role. Never invent a placeholder when context is insufficient. Candidate:\n{candidate}"""

# Label generation is intentionally a separate pass.  Checkpoint-77 was trained/evaluated
# with the six-key classification contract above, so changing that prompt would risk
# changing semantic decisions.  The second pass uses the same Qwen base model with the LoRA
# adapter temporarily disabled and produces presentation metadata only.
LABEL_PROMPT = """Create a short Vietnamese UI label for one already-classified DOCX placeholder.
Return only strict JSON: {{\"label\": \"...\"}}.

Rules:
- The label describes the value the user should enter, not the placeholder characters.
- Use natural Vietnamese, normally 2-8 words.
- Never show snake_case or simply copy a machine field_key when a natural label is possible.
- Use the full document context and semantic decision.
- Keep familiar acronyms/proper tokens such as Email, CCCD, MST when appropriate.

Examples of style only: \"Tiêu đề cuộc họp\", \"Thời gian cuộc họp\", \"Ngày lập văn bản\", \"Chủ trì cuộc họp\".

Candidate: {candidate}
Decision: {decision}"""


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
        "pydantic>=2.10",
    )
    .run_function(_download_base)
)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
app = modal.App(APP_NAME, image=image)


def _normalise_model_response(value: object) -> dict:
    """Normalise the V5 JSON contract without changing semantic decisions.

    A rejected candidate (``is_placeholder=false``) is allowed to return ``null`` for
    semantic fields.  Those fields are irrelevant downstream and are normalised to the
    stable API defaults.  Positive candidates remain strict: they must have a field key and
    a supported field type.
    """
    if not isinstance(value, dict):
        raise ValueError("model response must be a JSON object")
    if type(value.get("is_placeholder")) is not bool:  # bool only; do not accept 0/1 here
        raise ValueError("model response is_placeholder must be a JSON boolean")

    is_placeholder = value["is_placeholder"]
    field_key = str(value.get("field_key") or "").strip()
    semantic_group = str(value.get("semantic_group") or "").strip()
    field_type_raw = value.get("field_type")
    person_role = str(value.get("person_role") or "").strip()
    party_role = str(value.get("party_role") or "").strip()

    if is_placeholder:
        if not field_key:
            raise ValueError("positive placeholder response is missing field_key")
        field_type = str(field_type_raw or "").strip().lower()
        if field_type not in _ALLOWED_FIELD_TYPES:
            raise ValueError(f"positive placeholder has invalid field_type={field_type_raw!r}")
    else:
        # For a rejection these fields carry no semantic payload.  V5 legitimately emits
        # null for some of them, so null must not turn a correct rejection into RPC failure.
        field_type = str(field_type_raw or "text").strip().lower()
        if field_type not in _ALLOWED_FIELD_TYPES:
            field_type = "text"
        field_key = ""
        semantic_group = ""
        person_role = ""
        party_role = ""

    return {
        "is_placeholder": is_placeholder,
        "field_key": field_key,
        "label": "",
        "semantic_group": semantic_group,
        "field_type": field_type,
        "person_role": person_role,
        "party_role": party_role,
    }


@app.cls(gpu="T4", volumes={"/models": volume}, timeout=600, scaledown_window=300)
class TemplateParserV5:
    @modal.enter()
    def load(self) -> None:
        load_started = time.perf_counter()
        if not ADAPTER_PATH.exists() or not (MODEL_ROOT / "adapter_config.json").exists():
            raise RuntimeError(f"Missing V5 adapter in {MODEL_ROOT}")
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        self.tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL)
        # Decoder-only batched generation must left-pad so the newest token is aligned for
        # every row.  Qwen has no dedicated pad token in some tokenizer revisions.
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
                bnb_4bit_compute_dtype=torch.float16,
            ),
        )
        self.model = PeftModel.from_pretrained(base, str(MODEL_ROOT)).eval()
        print(f"[TPV5] model_ready elapsed_s={time.perf_counter() - load_started:.3f}")

    def _generate_labels(self, candidates: list[dict], results: list[dict]) -> None:
        """Generate user-facing labels without altering V5 classification semantics.

        The classifier keeps checkpoint-77's frozen six-key prompt.  For positive rows only,
        this second batched pass asks the underlying Qwen base model (LoRA disabled) for a
        Vietnamese presentation label, then attaches it to the wire response.
        """
        import torch

        positive_indexes = [
            i for i, result in enumerate(results) if result.get("is_placeholder")
        ]
        if not positive_indexes:
            return

        started = time.perf_counter()
        generated = 0
        print(
            f"[TPV5] label_start positives={len(positive_indexes)} "
            f"micro_batch={MICRO_BATCH_SIZE}"
        )

        # PEFT exposes disable_adapter() as a context manager.  nullcontext keeps the
        # deployment resilient if a future wrapper does not expose it.
        disable_adapter = getattr(self.model, "disable_adapter", None)
        adapter_context = disable_adapter() if callable(disable_adapter) else nullcontext()

        with adapter_context:
            for start in range(0, len(positive_indexes), MICRO_BATCH_SIZE):
                index_chunk = positive_indexes[start : start + MICRO_BATCH_SIZE]
                chunk_started = time.perf_counter()
                texts: list[str] = []

                for i in index_chunk:
                    decision = {
                        key: results[i].get(key)
                        for key in (
                            "field_key",
                            "semantic_group",
                            "field_type",
                            "person_role",
                            "party_role",
                        )
                    }
                    messages = [
                        {
                            "role": "user",
                            "content": LABEL_PROMPT.format(
                                candidate=json.dumps(candidates[i], ensure_ascii=False),
                                decision=json.dumps(decision, ensure_ascii=False),
                            ),
                        }
                    ]
                    texts.append(
                        self.tokenizer.apply_chat_template(
                            messages,
                            tokenize=False,
                            add_generation_prompt=True,
                            enable_thinking=False,
                        )
                    )

                inputs = self.tokenizer(texts, return_tensors="pt", padding=True)
                inputs = {key: value.to(self.model.device) for key, value in inputs.items()}
                prompt_width = inputs["input_ids"].shape[1]

                with torch.inference_mode():
                    output = self.model.generate(
                        **inputs,
                        do_sample=False,
                        max_new_tokens=64,
                        pad_token_id=self.tokenizer.pad_token_id,
                    )

                decoded_batch = self.tokenizer.batch_decode(
                    output[:, prompt_width:], skip_special_tokens=True
                )
                if len(decoded_batch) != len(index_chunk):
                    raise RuntimeError(
                        "label generation returned "
                        f"{len(decoded_batch)} rows for micro-batch {len(index_chunk)}"
                    )

                for i, decoded in zip(index_chunk, decoded_batch, strict=True):
                    label = ""
                    try:
                        payload = json.loads(decoded.strip())
                        if isinstance(payload, dict):
                            label = str(payload.get("label") or "").strip()
                    except Exception:
                        # Label is presentation-only metadata.  A malformed label must not
                        # invalidate a correct TemplateParser semantic decision.
                        label = ""
                    if label:
                        results[i]["label"] = label[:255]
                        generated += 1

                print(
                    f"[TPV5] label_batch_done start={start} size={len(index_chunk)} "
                    f"elapsed_s={time.perf_counter() - chunk_started:.3f}"
                )

        # Last-resort display fallback only. Machine logic continues to use field_key.
        missing = 0
        for i in positive_indexes:
            if not str(results[i].get("label") or "").strip():
                results[i]["label"] = results[i]["field_key"]
                missing += 1

        print(
            f"[TPV5] label_done positives={len(positive_indexes)} generated={generated} "
            f"fallback={missing} elapsed_s={time.perf_counter() - started:.3f}"
        )

    @modal.method()
    def health(self) -> dict:
        return {
            "ok": True,
            "app": APP_NAME,
            "base_model": BASE_MODEL,
            "adapter": "checkpoint-77",
            "micro_batch_size": MICRO_BATCH_SIZE,
        }

    @modal.method()
    def predict_candidates(self, candidates: list[dict]) -> list[dict]:
        """Predict a scanner batch with GPU micro-batching, never per-row serial RPC work."""
        import torch

        required = {"raw", "context_before", "previous_line", "context_after"}
        for i, candidate in enumerate(candidates):
            if set(candidate) != required:
                raise ValueError(f"candidate[{i}] keys must be exactly {sorted(required)}")

        started = time.perf_counter()
        results: list[dict] = []
        print(f"[TPV5] predict_start candidates={len(candidates)} micro_batch={MICRO_BATCH_SIZE}")

        for start in range(0, len(candidates), MICRO_BATCH_SIZE):
            chunk = candidates[start : start + MICRO_BATCH_SIZE]
            chunk_started = time.perf_counter()
            texts: list[str] = []
            for candidate in chunk:
                messages = [
                    {
                        "role": "user",
                        "content": PROMPT.format(
                            candidate=json.dumps(candidate, ensure_ascii=False)
                        ),
                    }
                ]
                texts.append(
                    self.tokenizer.apply_chat_template(
                        messages,
                        tokenize=False,
                        add_generation_prompt=True,
                        enable_thinking=False,
                    )
                )

            inputs = self.tokenizer(texts, return_tensors="pt", padding=True)
            inputs = {key: value.to(self.model.device) for key, value in inputs.items()}
            prompt_width = inputs["input_ids"].shape[1]

            with torch.inference_mode():
                output = self.model.generate(
                    **inputs,
                    do_sample=False,
                    max_new_tokens=256,
                    pad_token_id=self.tokenizer.pad_token_id,
                )

            decoded_batch = self.tokenizer.batch_decode(
                output[:, prompt_width:], skip_special_tokens=True
            )
            if len(decoded_batch) != len(chunk):
                raise RuntimeError(
                    f"generation returned {len(decoded_batch)} rows for micro-batch {len(chunk)}"
                )

            for offset, decoded in enumerate(decoded_batch):
                text = decoded.strip()
                try:
                    value = json.loads(text)
                    results.append(_normalise_model_response(value))
                except Exception as exc:
                    raise ValueError(
                        f"invalid V5 JSON at candidate[{start + offset}]: {text[:300]!r}"
                    ) from exc

            print(
                f"[TPV5] micro_batch_done start={start} size={len(chunk)} "
                f"elapsed_s={time.perf_counter() - chunk_started:.3f}"
            )

        self._generate_labels(candidates, results)

        print(
            f"[TPV5] predict_done candidates={len(candidates)} results={len(results)} "
            f"elapsed_s={time.perf_counter() - started:.3f}"
        )
        return results


@app.local_entrypoint()
def main() -> None:
    print(TemplateParserV5().health.remote())
