"""LLM factory: gemini | openai."""

import asyncio
import logging
from typing import Any

from src.config import get_settings
from src.services.agent_telemetry_service import invoke_agent_llm

logger = logging.getLogger(__name__)


def get_llm(temperature: float | None = None) -> Any:
    settings = get_settings()
    temp = settings.llm_temperature if temperature is None else temperature

    if settings.llm_provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=settings.model_name,
            google_api_key=settings.google_api_key,
            temperature=temp,
        )

    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=settings.model_name,
        api_key=settings.openai_api_key,
        # Để trống = OpenAI gốc; đặt OPENAI_BASE_URL để trỏ sang OpenRouter
        base_url=settings.openai_base_url or None,
        temperature=temp,
    )


def get_structured_llm(schema: type, temperature: float | None = None) -> Any:
    """LLM ép đầu ra thành Pydantic — dùng cho MỌI agent thay vì tự gọi `with_structured_output`.

    Lý do phải có hàm này: LangChain mặc định dùng `response_format: {"type": "json_schema"}`,
    nhưng **DeepSeek không hỗ trợ** kiểu đó và trả về lỗi 400
    `"This response_format type is unavailable now"`. DeepSeek hỗ trợ tool/function calling,
    nên phải chỉ định `method="function_calling"`.

    Gom vào một chỗ để khi thêm agent mới không ai phải nhớ lại chi tiết này.
    """
    settings = get_settings()
    llm = get_llm(temperature=temperature)

    if settings.llm_provider == "local":
        raise NotImplementedError(
            "Qwen local chưa hỗ trợ structured output. Đặt LLM_PROVIDER=openai (DeepSeek) trong .env."
        )

    # Gemini xử lý được json_schema mặc định; OpenAI/DeepSeek dùng function calling cho chắc.
    if settings.llm_provider == "gemini":
        structured = llm.with_structured_output(schema)
    else:
        structured = llm.with_structured_output(schema, method="function_calling")

    from src.observability.langfuse_tracing import with_langfuse_config

    return with_langfuse_config(structured, component=schema.__name__)


def supports_structured_output() -> bool:
    """Provider hiện tại có trả về Pydantic model được không.

    Mọi agent (Curator, Analyst, Fact Extractor, Critic...) đều ép đầu ra thành Pydantic,
    nên provider không hỗ trợ thì phải báo lỗi rõ ràng NGAY, thay vì để nổ giữa pipeline.
    `LocalQwenChat` hiện chưa hỗ trợ.
    """
    return get_settings().llm_provider != "local"


def describe_llm() -> str:
    """Mô tả ngắn cấu hình đang dùng — để in ra khi chạy script/khởi động worker."""
    s = get_settings()
    if s.llm_provider == "openai" and "deepseek" in s.openai_base_url:
        return f"DeepSeek · {s.model_name}"
    if s.llm_provider == "openai":
        return f"OpenAI{f' ({s.openai_base_url})' if s.openai_base_url else ''} · {s.model_name}"
    return f"{s.llm_provider} · {s.model_name}"


def has_llm_key() -> bool:
    """True nếu provider sẵn sàng dùng."""
    settings = get_settings()
    if settings.llm_provider == "gemini":
        key = settings.google_api_key.strip()
        return bool(key) and not key.startswith("your-")
    key = settings.openai_api_key.strip()
    # bắt cả placeholder của DeepSeek trong .env.example (sk-your-deepseek-key)
    return bool(key) and not key.startswith("sk-your")


async def ainvoke_ket_qua(llm: Any, prompt: str, *, ten: str, so_lan_thu: int = 2) -> Any:
    """`llm.ainvoke(prompt)` kèm thử lại — gom một chỗ cho MỌI agent, đừng tự viết lại.

    LÝ DO CÓ HÀM NÀY — lỗi thật đã xảy ra ở Curator: `with_structured_output(method=
    "function_calling")` không phải lúc nào cũng raise khi LLM không gọi đúng function —
    có lúc trả về `None` thẳng (model trả lời bằng text thường thay vì tool call). Nếu code
    gọi chỉ bọc `try/except` quanh `ainvoke()` rồi đọc thuộc tính ở dòng SAU (`result.segments`,
    `summary.items`...), None lọt qua try/except (vì không raise) rồi vỡ ở dòng đọc thuộc
    tính — ra `AttributeError: 'NoneType' object has no attribute ...` khó hiểu, sập cả
    pipeline dù cơ chế retry đã có sẵn.

    Hàm này bắt CẢ HAI trường hợp (raise và trả None) trong cùng một vòng thử lại, và nếu
    vẫn hỏng sau `so_lan_thu` lần thì raise một `RuntimeError` có nói rõ node nào, thay vì
    để lộ ra ngoài dạng lỗi kỹ thuật khó đọc.

    KHÔNG PHẢI CHỖ ĐỂ XỬ LÝ "làm gì khi vẫn hỏng" — đó là quyết định riêng của từng node
    (Curator giữ lại `text_raw` làm phần chưa làm sạch, Critic trả `verdict="partial"`,
    Analyst thì hợp lý là dừng hẳn vì không có "tóm tắt một nửa"). Hàm này chỉ lo phần
    RETRY + PHÁT HIỆN LỖI dùng chung, phần fallback vẫn ở lại từng node.
    """
    loi_cuoi: Exception | None = None
    for lan in range(1, so_lan_thu + 1):
        try:
            ket_qua = await invoke_agent_llm(llm, prompt, agent_name=ten)
        except Exception as exc:  # lỗi mạng / rate limit / parse
            loi_cuoi = exc
        else:
            if ket_qua is not None:
                return ket_qua
            loi_cuoi = RuntimeError("LLM không gọi đúng function (trả về None)")

        if lan < so_lan_thu:
            logger.warning("%s: lần %d lỗi (%s), thử lại...", ten, lan, loi_cuoi)
            await asyncio.sleep(1.0)

    raise RuntimeError(f"{ten}: LLM thất bại sau {so_lan_thu} lần thử — {loi_cuoi}") from loi_cuoi
