from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, field_validator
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

    # Mic input cho live STT (None / bỏ trống = mic mặc định Windows)
    mic_device_id: int | None = None

    @field_validator("mic_device_id", mode="before")
    @classmethod
    def _empty_mic_to_none(cls, v: Any) -> Any:
        if v is None or v == "":
            return None
        return v

    # LLM: gemini | openai
    llm_provider: Literal["gemini", "openai"] = "gemini"
    google_api_key: str = ""
    openai_api_key: str = ""
    # gemini: gemini-2.0-flash-lite | openai: gpt-4o-mini
    model_name: str = "gemini-2.0-flash-lite"
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)

    # Whisper — mặc định PhoWhisper-medium GPU (họp VN)
    whisper_model_size: str = "diepho/PhoWhisper-medium-ct2"
    whisper_device: str = "cuda"  # cuda | cpu
    whisper_compute_type: str = "int8_float16"  # GPU: int8_float16 | CPU: int8
    whisper_language: str = "vi"
    whisper_beam_size: int = Field(default=5, ge=1, le=10)
    whisper_denoise: Literal["auto", "on", "off"] = "off"
    # Preprocess threads (STT decode vẫn CUDA). Parallel với Sherpa: để 4
    whisper_cpu_threads: int = Field(default=4, ge=1, le=32)

    # Diarization (sherpa-onnx) — tải bằng scripts/download_diarization_models.ps1
    diarization_segmentation_model: str = (
        "models/diarization/sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
    )
    diarization_embedding_model: str = (
        "models/diarization/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
    )
    # -1 = tự ước lượng số speaker qua threshold
    diarization_num_speakers: int = Field(default=-1, ge=-1, le=20)
    diarization_cluster_threshold: float = Field(default=0.5, ge=0.1, le=2.0)
    # Gộp đoạn cùng speaker nếu cách nhau dưới ngưỡng (giây)
    diarization_merge_gap_s: float = Field(default=0.8, ge=0.0, le=5.0)
    # VAD khi STT cả file. Nhạc/hát: false
    diarization_stt_vad: bool = True
    # Diarize (CPU) + STT (GPU) song song → wall ≈ max(hai bên)
    diarization_parallel: bool = True
    # Sherpa ONNX threads (máy 8c/12t → 8 khi song song với Whisper)
    diarization_num_threads: int = Field(default=8, ge=1, le=32)

    # Database
    database_url: str = "sqlite:///./data/app.db"

    # Vector Store
    chroma_persist_dir: str = "./data/chroma"


@lru_cache
def get_settings() -> Settings:
    return Settings()
