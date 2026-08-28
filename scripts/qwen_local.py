"""Chạy Qwen2.5-3B-Instruct tự host THAY DeepSeek cho các agent — có structured output.

Vì sao phải có file này: `get_structured_llm()` trong `src/services/llm.py` chặn thẳng
provider `local` với `NotImplementedError("Qwen local chưa hỗ trợ structured output")`. Lý do
chặn là đúng — LangChain ép schema bằng function-calling của nhà cung cấp, mà `transformers`
không có cơ chế đó. File này lấp đúng khoảng trống ấy bằng cách rẻ nhất chạy được: đưa schema
vào prompt, sinh, rồi VALIDATE bằng chính Pydantic model — hỏng thì thử lại một lần.

Đây là bản để ĐO, không phải bản production. Muốn lên production thì ép schema ở tầng decode
(GBNF grammar của llama.cpp, hoặc `guided_json` của vLLM) thay vì tin model tự trả JSON đúng —
xác suất hỏng lúc đó là 0 thay vì "thường là ổn".

Sinh greedy (`do_sample=False`) để kết quả TẤT ĐỊNH: cùng transcript chạy lại phải ra y hệt.
Đây là điểm Qwen tự host hơn hẳn DeepSeek API — đo được trong phiên làm việc: DeepSeek chạy
4 lần trên cùng transcript cho 1, 2, 0, 0 `open_question`.
"""

from __future__ import annotations

import json
import re
from typing import Any

_MODEL_ID = "Qwen/Qwen2.5-3B-Instruct"
_KHOI_JSON = re.compile(r"\{.*\}", re.DOTALL)

_HUONG_DAN = """

=== ĐỊNH DẠNG BẮT BUỘC ===
Trả về DUY NHẤT một object JSON hợp lệ theo schema sau. Không viết gì trước hoặc sau JSON,
không dùng ``` , không giải thích.

Schema:
{schema}
"""

_model = None
_tok = None


def _nap(bit4: bool = True, model_id: str | None = None) -> tuple[Any, Any]:
    """Nạp một lần rồi giữ lại — nạp lại cho mỗi lần gọi thì 4 block mất 4 lần load 3GB."""
    global _model, _tok, _MODEL_ID
    if model_id:
        _MODEL_ID = model_id
    if _model is not None:
        return _model, _tok

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    kwargs: dict = {"dtype": torch.float16, "device_map": "auto"}
    if bit4:
        from transformers import BitsAndBytesConfig

        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_quant_type="nf4",
            # 7B ở 4-bit (~4.7GB) KHÔNG vừa VRAM 4.3GB của RTX 2050. Không bật cờ này thì
            # bitsandbytes từ chối thẳng ("Some modules are dispatched on the CPU or the disk").
            # Bật thì phần tràn chạy FP32 trên CPU — rất chậm, nhưng phép thử này hỏi về CHẤT
            # LƯỢNG chứ không phải tốc độ; tốc độ thật phải đo trên Modal với FP16.
            llm_int8_enable_fp32_cpu_offload=True,
        )
    _tok = AutoTokenizer.from_pretrained(_MODEL_ID)
    _model = AutoModelForCausalLM.from_pretrained(_MODEL_ID, **kwargs)
    _model.eval()
    return _model, _tok


def _rut_gon_schema(schema: type) -> str:
    """Bỏ `title`/`description` dài dòng khỏi JSON Schema.

    Schema đầy đủ của `FactBatch` dài hơn 2.000 token vì mỗi field mang một `description`
    tiếng Việt nhiều dòng. Nhồi hết vào prompt thì phần transcript bị đẩy ra xa, và model 3B
    mất dấu — giữ lại đúng cấu trúc (tên field, kiểu, bắt buộc hay không) là đủ để nó biết
    phải sinh hình dạng gì.
    """

    def gon(nut: Any) -> Any:
        if isinstance(nut, dict):
            return {
                k: gon(v)
                for k, v in nut.items()
                if k not in ("title", "description", "examples", "default")
            }
        if isinstance(nut, list):
            return [gon(x) for x in nut]
        return nut

    return json.dumps(gon(schema.model_json_schema()), ensure_ascii=False)


def _chuan_hoa_ma_doan(ket_qua: Any) -> Any:
    """Cắt `"S11|04:10"` -> `"S11"` trong mọi `evidence.segment_id`.

    Vì sao cần: transcript vào LLM ở dạng `[S12 | 04:31] nội dung` (`as_numbered_transcript`).
    DeepSeek ngầm hiểu chỉ lấy phần mã; Qwen 3B copy nguyên cả cụm mốc giờ. Đo được: block đầu
    tiên trả 2 fact ĐÚNG NỘI DUNG, ĐÚNG ĐOẠN, nhưng `validate_fact_evidence` loại sạch cả hai
    vì so khớp `segment_id` là so khớp chính xác.

    Sửa ở đây chứ không nới lỏng validator: validator so khớp chính xác là đúng — nó chính là
    thứ bắt được model bịa mã đoạn. Cái sai là ĐỊNH DẠNG đầu ra của một model cụ thể, nên vá
    ở lớp adapter của model đó.
    """
    for fact in getattr(ket_qua, "facts", []) or []:
        for ev in getattr(fact, "evidence", []) or []:
            ma = str(getattr(ev, "segment_id", ""))
            if "|" in ma or " " in ma:
                ev.segment_id = re.split(r"[|\s]", ma.strip("[] "))[0]
    return ket_qua


class QwenStructured:
    """Thế chỗ `get_structured_llm(schema)`: `.ainvoke(prompt)` -> instance của schema."""

    __slots__ = ("_schema", "_max_token", "_bit4")

    def __init__(self, schema: type, max_token: int = 2048, bit4: bool = True) -> None:
        self._schema = schema
        self._max_token = max_token
        self._bit4 = bit4

    async def ainvoke(self, prompt: str) -> Any:
        return self.invoke(prompt)

    def invoke(self, prompt: str) -> Any:
        import torch

        model, tok = _nap(self._bit4)
        day_du = prompt + _HUONG_DAN.format(schema=_rut_gon_schema(self._schema))

        for lan in range(2):  # 1 lần thử lại: model 3B hay quên đóng ngoặc ở output dài
            vao = tok.apply_chat_template(
                [{"role": "user", "content": day_du}],
                add_generation_prompt=True,
                return_tensors="pt",
                return_dict=True,
            ).to(model.device)
            so_vao = vao["input_ids"].shape[1]
            with torch.no_grad():
                ra = model.generate(
                    **vao,
                    max_new_tokens=self._max_token,
                    do_sample=False,
                    pad_token_id=tok.eos_token_id,
                )
            tho = tok.decode(ra[0][so_vao:], skip_special_tokens=True)

            khop = _KHOI_JSON.search(tho)
            if khop is None:
                day_du = prompt + _HUONG_DAN.format(schema=_rut_gon_schema(self._schema))
                continue
            try:
                return _chuan_hoa_ma_doan(self._schema.model_validate_json(khop.group(0)))
            except Exception:
                if lan == 0:
                    # Cho model thấy chính output hỏng của nó — rẻ hơn đổi prompt mò mẫm.
                    day_du = (
                        prompt
                        + _HUONG_DAN.format(schema=_rut_gon_schema(self._schema))
                        + f"\n\nLần trước bạn trả JSON KHÔNG hợp lệ:\n{khop.group(0)[:500]}\n"
                        "Hãy trả lại đúng schema."
                    )
                    continue
                raise

        raise ValueError(f"Qwen không trả được JSON hợp lệ cho {self._schema.__name__}")


def vá_module(module: Any, max_token: int = 2048, bit4: bool = True) -> None:
    """Thay `get_structured_llm` + `ainvoke_ket_qua` của MỘT module agent bằng Qwen local.

    Phải vá từng module chứ không vá `src.services.llm`: các node dùng
    `from src.services.llm import ...` nên đã giữ tham chiếu riêng từ lúc import.
    """

    def get_structured_llm_qwen(schema: type, temperature: float | None = None) -> Any:
        return QwenStructured(schema, max_token=max_token, bit4=bit4)

    async def ainvoke_ket_qua_qwen(llm: Any, prompt: str, ten: str = "?") -> Any:
        return await llm.ainvoke(prompt)

    module.get_structured_llm = get_structured_llm_qwen
    module.ainvoke_ket_qua = ainvoke_ket_qua_qwen
