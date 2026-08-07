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
