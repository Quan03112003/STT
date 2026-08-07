"""LLM factory: local (Qwen transformers) | ollama | gemini | openai."""

from typing import Any

from src.config import get_settings


def get_llm(temperature: float | None = None) -> Any:
    settings = get_settings()
    temp = settings.llm_temperature if temperature is None else temperature

    if settings.llm_provider == "local":
        from src.services.local_llm import LocalQwenChat

        return LocalQwenChat(model_id=settings.model_name, temperature=temp)

    if settings.llm_provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=settings.model_name,
            google_api_key=settings.google_api_key,
            temperature=temp,
        )

    if settings.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=settings.model_name,
            base_url=settings.ollama_base_url,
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
        return llm.with_structured_output(schema)
    return llm.with_structured_output(schema, method="function_calling")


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
    if settings.llm_provider == "local":
        return True  # sẽ tải model khi gọi lần đầu
    if settings.llm_provider == "ollama":
        try:
            import urllib.request

            with urllib.request.urlopen(
                f"{settings.ollama_base_url.rstrip('/')}/api/tags", timeout=2
            ) as resp:
                return resp.status == 200
        except Exception:
            return False
    if settings.llm_provider == "gemini":
        key = settings.google_api_key.strip()
        return bool(key) and not key.startswith("your-")
    key = settings.openai_api_key.strip()
    # bắt cả placeholder của DeepSeek trong .env.example (sk-your-deepseek-key)
    return bool(key) and not key.startswith("sk-your")
