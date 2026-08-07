"""Qwen local qua transformers (không cần Ollama)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import torch
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig


@dataclass
class _GenConfig:
    model_id: str
    temperature: float
    max_new_tokens: int = 1024


@lru_cache
def _load_model(model_id: str):
    """Load 1 lần, 4-bit nếu có GPU (RTX 2050 4GB), không thì CPU."""
    tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
    use_cuda = torch.cuda.is_available()

    if use_cuda:
        try:
            quant = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.float16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )
            model = AutoModelForCausalLM.from_pretrained(
                model_id,
                quantization_config=quant,
                device_map="auto",
                trust_remote_code=True,
            )
        except Exception as e:
            # bitsandbytes đôi khi lỗi trên Windows → thử fp16 (có thể chật VRAM 4GB)
            print(f"4-bit load fail ({e}); fallback fp16...")
            model = AutoModelForCausalLM.from_pretrained(
                model_id,
                torch_dtype=torch.float16,
                device_map="auto",
                trust_remote_code=True,
            )
    else:
        model = AutoModelForCausalLM.from_pretrained(
            model_id,
            torch_dtype=torch.float32,
            device_map="cpu",
            trust_remote_code=True,
        )

    model.eval()
    if hasattr(model, "config"):
        model.config.use_cache = True
    return tokenizer, model


def _estimate_max_new_tokens(prompt_text: str, hard_cap: int) -> int:
    """Sửa transcript ≈ độ dài bản gốc — không cần sinh tới hard_cap."""
    # Phần sau === TRANSCRIPT === là nội dung cần viết lại
    marker = "=== TRANSCRIPT ==="
    body = prompt_text.split(marker, 1)[-1] if marker in prompt_text else prompt_text
    # ~1.5 token/từ tiếng Việt + đệm dấu câu
    words = max(1, len(body.split()))
    return max(64, min(hard_cap, int(words * 2) + 48))


def _to_chat(prompt: Any) -> list[dict[str, str]]:
    if isinstance(prompt, str):
        return [{"role": "user", "content": prompt}]

    if isinstance(prompt, list):
        messages = prompt
    else:
        # LangChain prompt value / single message
        messages = [prompt]

    chat: list[dict[str, str]] = []
    for m in messages:
        if isinstance(m, SystemMessage):
            chat.append({"role": "system", "content": str(m.content)})
        elif isinstance(m, HumanMessage):
            chat.append({"role": "user", "content": str(m.content)})
        elif isinstance(m, AIMessage):
            chat.append({"role": "assistant", "content": str(m.content)})
        elif isinstance(m, BaseMessage):
            role = getattr(m, "type", "user")
            role = {"human": "user", "ai": "assistant", "system": "system"}.get(role, "user")
            chat.append({"role": role, "content": str(m.content)})
        else:
            chat.append({"role": "user", "content": str(m)})
    return chat


class LocalQwenChat:
    """API tối giản giống ChatModel: ainvoke / invoke → AIMessage."""

    def __init__(self, model_id: str, temperature: float = 0.2) -> None:
        self._cfg = _GenConfig(model_id=model_id, temperature=temperature)
        # lazy load khi gọi lần đầu
        self._ready = False

    def _ensure(self) -> None:
        if not self._ready:
            _load_model(self._cfg.model_id)
            self._ready = True

    def invoke(self, prompt: Any, max_new_tokens: int | None = None) -> AIMessage:
        self._ensure()
        tokenizer, model = _load_model(self._cfg.model_id)
        chat = _to_chat(prompt)
        text = tokenizer.apply_chat_template(chat, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(text, return_tensors="pt")
        device = next(model.parameters()).device
        inputs = {k: v.to(device) for k, v in inputs.items()}

        cap = max_new_tokens if max_new_tokens is not None else self._cfg.max_new_tokens
        gen_limit = _estimate_max_new_tokens(text, cap)

        with torch.inference_mode():
            gen_kwargs = dict(
                **inputs,
                max_new_tokens=gen_limit,
                pad_token_id=tokenizer.eos_token_id,
                use_cache=True,
            )
            if self._cfg.temperature <= 0:
                gen_kwargs["do_sample"] = False
            else:
                gen_kwargs["do_sample"] = True
                gen_kwargs["temperature"] = self._cfg.temperature
                gen_kwargs["top_p"] = 0.9
            out = model.generate(**gen_kwargs)
        new_tokens = out[0][inputs["input_ids"].shape[-1] :]
        content = tokenizer.decode(new_tokens, skip_special_tokens=True).strip()
        return AIMessage(content=content)

    async def ainvoke(self, prompt: Any) -> AIMessage:
        return await asyncio.to_thread(self.invoke, prompt)

    def with_structured_output(self, schema: Any) -> Any:
        raise NotImplementedError(
            "Local Qwen chưa hỗ trợ structured output. Dùng cho sửa transcript / chat text."
        )
