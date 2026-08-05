from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App
    app_name: str = "AI20K Agent"
    app_env: Literal["development", "production", "test"] = "development"
    app_port: int = Field(default=8000, ge=1, le=65535)
    app_host: str = "0.0.0.0"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    cors_origins: str = "http://localhost:3000"

    # LLM: local (Qwen transformers) | ollama | gemini | openai
    llm_provider: Literal["local", "ollama", "gemini", "openai"] = "local"
    google_api_key: str = ""
    openai_api_key: str = ""
    # local: Qwen/Qwen2.5-3B-Instruct | ollama: asr-fixer | gemini: gemini-2.0-flash-lite
    model_name: str = "Qwen/Qwen2.5-3B-Instruct"
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    ollama_base_url: str = "http://127.0.0.1:11434"

    # Whisper (speech-to-text, chạy local qua faster-whisper)
    # Chính xác: diepho/PhoWhisper-medium-ct2 | Nhanh: diepho/PhoWhisper-small-ct2
    whisper_model_size: str = "diepho/PhoWhisper-medium-ct2"
    whisper_device: str = "cpu"  # cpu | cuda
    whisper_compute_type: str = "int8"  # int8 cho CPU, int8_float16/float16 cho GPU
    whisper_language: str = "vi"  # để trống "" nếu muốn tự detect ngôn ngữ
    # beam 1 = nhanh nhất; 2 = cân bằng; 5 = chậm, chính xác hơn chút
    whisper_beam_size: int = Field(default=5, ge=1, le=10)
    # Khử nhạc nền + tiếng ồn: "auto" | "on" | "off"
    whisper_denoise: Literal["auto", "on", "off"] = "off"

    # Database
    database_url: str = "sqlite:///./data/app.db"

    # Vector Store
    chroma_persist_dir: str = "./data/chroma"


@lru_cache
def get_settings() -> Settings:
    return Settings()
