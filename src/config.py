from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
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

    # Redis — broker cho hàng đợi RQ (xem `src/queue.py`). Mặc định trỏ vào service
    # `redis` trong docker-compose.yml đã publish ra cổng 6379 của máy host.
    redis_url: str = "redis://localhost:6379/0"
    # Trần thời gian một job STT/tóm tắt được phép chạy trước khi RQ coi là chết.
    # 2 tiếng, KHÔNG phải mặc định 180s của RQ: file 15 phút hiện mất 15-20 phút,
    # để mặc định thì RQ giết ngang mọi job dài — xem docs/architecture/11 §1b.
    rq_job_timeout: int = Field(default=7200, ge=60)
    rq_max_retry: int = Field(default=2, ge=0, le=5)

    mic_device_id: int | None = None

    @field_validator("mic_device_id", mode="before")
    @classmethod
    def _empty_mic_to_none(cls, v: Any) -> Any:
        if v is None or v == "":
            return None
        return v

    # LLM: openai (DeepSeek — mặc định) | local (Qwen transformers) | ollama | gemini
    # MẶC ĐỊNH LÀ DEEPSEEK, không phải Qwen local: các agent (Curator, Analyst, Critic...)
    # đều cần structured output, mà LocalQwenChat chưa hỗ trợ. Ai muốn chạy Qwen local thì
    # tự đặt LLM_PROVIDER=local + MODEL_NAME trong .env của mình.
    llm_provider: Literal["local", "ollama", "gemini", "openai"] = "openai"
    google_api_key: str = ""
    openai_api_key: str = ""
    # DeepSeek: https://api.deepseek.com | để trống = OpenAI gốc
    openai_base_url: str = "https://api.deepseek.com"
    # openai/DeepSeek: deepseek-chat | local: Qwen/Qwen2.5-3B-Instruct | ollama: asr-fixer
    model_name: str = "deepseek-chat"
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
    # Cloudflare R2
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_name: str = ""
    r2_presigned_url_expire_seconds: int = Field(
        default=3600,
        ge=60,
        le=604800,
    )

    # Vector Store
    chroma_persist_dir: str = "./data/chroma"

    # ---- Auth ----
    # BẮT BUỘC đặt JWT_SECRET_KEY trong .env khi chạy production (xem validate bên dưới)
    jwt_secret_key: str = "dev-secret-doi-truoc-khi-len-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=15, ge=1)
    refresh_token_expire_days: int = Field(default=7, ge=1)

    # Google OAuth2 (flow authorization code)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/auth/google/callback"
    # Nơi backend redirect người dùng về sau khi Google xác thực xong
    frontend_url: str = "http://localhost:3000"

    @property
    def cookie_secure(self) -> bool:
        """Cookie chỉ gửi qua HTTPS khi chạy production."""
        return self.app_env == "production"

    @model_validator(mode="after")
    def _check_production_secrets(self) -> "Settings":
        if self.app_env == "production" and self.jwt_secret_key.startswith("dev-secret"):
            raise ValueError("Phải đặt JWT_SECRET_KEY thật trong .env khi APP_ENV=production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
