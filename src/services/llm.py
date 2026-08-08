"""LLM factory: gemini | openai."""

from typing import Any

from src.config import get_settings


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
        temperature=temp,
    )


def has_llm_key() -> bool:
    """True nếu provider sẵn sàng dùng."""
    settings = get_settings()
    if settings.llm_provider == "gemini":
        key = settings.google_api_key.strip()
        return bool(key) and not key.startswith("your-")
    key = settings.openai_api_key.strip()
    return bool(key) and not key.startswith("sk-your-key")
