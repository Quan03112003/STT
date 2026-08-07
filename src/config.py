from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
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

    # LLM
    openai_api_key: str = ""
    model_name: str = "gpt-4o-mini"
    llm_temperature: float = Field(default=0.7, ge=0.0, le=2.0)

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
