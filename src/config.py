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
    # Múi giờ đem HIỂN THỊ cho người dùng và ĐIỀN VÀO VĂN BẢN. DB vẫn lưu UTC — chỉ đổi ở
    # mép ngoài. Không có nó thì biên bản ghi giờ UTC: cuộc họp 05:26 sáng 30/08 giờ Việt Nam
    # thành "22 giờ ngày 29 tháng 08", tức SAI NGÀY — một biên bản sai ngày là biên bản vô giá trị.
    display_timezone: str = "Asia/Ho_Chi_Minh"
    # Cả hai tên loopback: người dùng mở trang bằng tên nào thì trình duyệt gửi Origin tên đó.
    # Thiếu một cái thì cross-origin bị chặn ở bước preflight, mà thông báo lỗi CORS không hề
    # gợi ý là do thiếu origin trong danh sách.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    frontend_url: str = "http://localhost:3000"

    # SMTP — dùng để gửi thư mời họp.
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_sender_name: str = "VinaVoice"
    meeting_invite_expire_minutes: int = Field(default=1440, ge=1, le=10080)

    # Redis — broker cho hàng đợi RQ (xem `src/queue.py`). Mặc định trỏ vào service
    # `redis` trong docker-compose.yml đã publish ra cổng 6379 của máy host.
    redis_url: str = "redis://localhost:6379/0"
    # Trần thời gian một job STT/tóm tắt được phép chạy trước khi RQ coi là chết.
    # 2 tiếng, KHÔNG phải mặc định 180s của RQ: file 15 phút hiện mất 15-20 phút,
    # để mặc định thì RQ giết ngang mọi job dài — xem docs/architecture/11 §1b.
    rq_job_timeout: int = Field(default=7200, ge=60)
    rq_max_retry: int = Field(default=2, ge=0, le=5)
    # Bật khi deploy 1 service duy nhất (vd. Render free — không có Background Worker
    # riêng): chạy WorkerCoNhipTim bằng thread nền ngay trong tiến trình web (xem
    # `lifespan()` ở src/main.py) thay vì `scripts/rq_worker.py` là tiến trình tách biệt.
    # Đánh đổi: dyno bị restart/scale-to-zero giữa chừng sẽ giết job đang chạy dở — xem
    # docs/architecture/12-tien-do-du-an.md §1. KHÔNG bật ở nơi có worker riêng.
    run_worker_in_process: bool = False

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

    # Whisper — mặc định PhoWhisper-medium GPU (họp VN)
    whisper_model_size: str = "diepho/PhoWhisper-medium-ct2"
    whisper_device: str = "cuda"  # cuda | cpu
    whisper_compute_type: str = "int8_float16"  # GPU: int8_float16 | CPU: int8
    whisper_language: str = "vi"
    whisper_beam_size: int = Field(default=5, ge=1, le=10)
    whisper_denoise: Literal["auto", "on", "off"] = "off"
    # Preprocess threads (STT decode vẫn CUDA). Parallel với Sherpa: để 4
    whisper_cpu_threads: int = Field(default=4, ge=1, le=32)

    # Chạy STT ở đâu:
    #   local — nạp PhoWhisper ngay trong worker (theo whisper_device: cuda | cpu)
    #   modal — gửi file sang GPU thuê của Modal (xem modal_app.py)
    # TÁCH RIÊNG khỏi `whisper_device` chứ không thêm giá trị "modal" vào đó: GPU nằm ở
    # phía Modal, nên whisper_compute_type/whisper_cpu_threads vô nghĩa với máy local, và
    # nhất là để không phá logic fallback _whisper_force_cpu của luồng CUDA.
    # Máy Mac hưởng lợi kép khi dùng modal: CTranslate2 không chạy được GPU của Apple, mà
    # STT đi xa còn giải phóng toàn bộ CPU local cho sherpa chạy song song.
    stt_backend: Literal["local", "modal"] = "local"
    modal_app_name: str = "p034-stt-gpu"
    modal_class_name: str = "PhoWhisperGPU"
    # Environment trên dashboard: https://modal.com/apps/concainit452005/main
    modal_environment: str = "main"

    # Chuyển `.docx` -> PDF cho tab "Bản in" ở màn duyệt biên bản:
    #   auto  — Modal nếu bật được, không thì LibreOffice/Word cục bộ (mặc định)
    #   modal — bắt buộc qua Modal; máy dev Windows cũng đi Modal cho giống production
    #   local — chỉ dùng soffice/Word trên máy, KHÔNG gọi Modal
    #   off   — tắt hẳn tab PDF
    # Đo được (python:3.11-slim, 2026-08-26): LibreOffice +427 MB image, 225 MB RAM/lần chuyển.
    # Render free tier chỉ 512 MB và web+worker chạy chung tiến trình, nên production nên đi
    # Modal thay vì nhét vào image — xem docs/guide/tu-dong-dien-bien-ban.md §8.
    pdf_backend: Literal["auto", "modal", "local", "off"] = "auto"
    modal_pdf_app_name: str = "p034-libreoffice"
    modal_pdf_function_name: str = "chuyen_docx_sang_pdf"
    # Cùng app `p034-libreoffice` — chỉ thêm một hàm, không dựng app thứ hai: hai app nghĩa là
    # hai image 561 MB phải build và giữ ấm riêng cho cùng một bản LibreOffice.
    modal_doc_convert_function_name: str = "chuyen_doc_sang_docx"

    # Embedding `facts.content`: local | modal (app CPU riêng, lab Hùng)
    embedding_backend: Literal["local", "modal"] = "local"
    modal_embed_app_name: str = "p034-embed"
    modal_embed_class_name: str = "VietnameseEmbedder"

    # Query Rewriter chạy ở đâu:
    #   deepseek — gọi OpenRouter/DeepSeek qua function calling (mặc định, đang chạy production)
    #   modal    — gọi Qwen2.5-7B + LoRA Stage-1 self-host trên Modal (app p034-query-rewriter)
    # Đây là backend ĐƯỢC DÙNG THẬT: câu viết lại của nó là câu đem đi retrieval.
    query_rewriter_backend: Literal["deepseek", "modal"] = "deepseek"
    # Bật để chạy CẢ HAI backend song song mỗi lượt hỏi và trả về cả hai câu viết lại cho UI
    # đối chiếu. Chỉ backend ở `query_rewriter_backend` mới ảnh hưởng retrieval — cái còn lại
    # chạy để xem, không đổi kết quả. Bật = tốn thêm 1 lượt gọi model mỗi câu hỏi, nên đây là
    # công tắc dành cho giai đoạn so sánh, không phải cấu hình production lâu dài.
    query_rewriter_compare: bool = False
    # Backend dự phòng khi backend chính LỖI (timeout, Modal sập, 429...). `none` = không dự
    # phòng, hỏng thì rơi về câu gốc như trước.
    # Chỉ chạy khi backend chính đã thất bại, nên đường bình thường vẫn đúng 1 lượt gọi model.
    # KHÔNG áp dụng ở chế độ `query_rewriter_compare`: ở đó hai backend là hai nhánh của một
    # phép đo, tự ý thay câu của nhánh này bằng nhánh kia là làm hỏng biến kiểm soát.
    query_rewriter_fallback: Literal["deepseek", "modal", "none"] = "deepseek"
    modal_rewriter_app_name: str = "p034-query-rewriter"
    modal_rewriter_class_name: str = "QueryRewriter"
    # Trần chờ MỖI backend — thực chất là trần cho cold start của Modal, vì container ấm trả
    # lời trong ~0,9s.
    # 120s, đo ngày 2026-08-23 trên container nguội thật (đã chờ hết scaledown_window):
    #   nạp 4 shard + lượng tử 4-bit   7-13s   (chênh 1,8 lần giữa các node)
    #   tổng một lượt gọi nguội        27,9s
    # Vậy 120s là ~4 lần mức điển hình. Để rộng vậy vì biến thiên giữa node rất lớn: production
    # đã gặp lượt vượt 60s, mà cận trên thật thì chưa đo được. Trần này KHÔNG nằm trên đường
    # bình thường — chỉ câu đầu của một phiên mới nguội, và container sống sót qua việc client
    # bỏ cuộc nên câu kế tiếp vẫn ~1s.
    query_rewriter_timeout_sec: float = Field(default=120.0, gt=0, le=300)

    # Bỏ hẳn lượt gọi rewriter khi KHÔNG có lịch sử hội thoại.
    #
    # Rewriter sinh ra để giải đại từ dựa vào lượt trước; lịch sử rỗng thì không có gì để
    # giải, và prompt cũng dặn "không suy ra được thì giữ nguyên câu gốc". Đo trên production
    # 2026-08-27 (câu tiếng Việt có dấu, lịch sử rỗng): 5/6 câu được trả về y nguyên, tốn
    # 0,67-1,01 s với DeepSeek hoặc 1,31-1,75 s với Qwen trên Modal — trên tổng ~2,9 s một
    # câu chat.
    #
    # Bật mặc định vì cái mất (1/6 câu không được chuẩn hoá cách diễn đạt ở lượt đầu) nhỏ hơn
    # hẳn cái được. Đặt false để so sánh lại khi nghi ngờ chất lượng truy hồi.
    query_rewriter_bo_qua_khi_rong: bool = True

    # Diarization (sherpa-onnx) — tải bằng scripts/download_diarization_models.ps1
    diarization_segmentation_model: str = (
        "models/diarization/sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
    )
    diarization_embedding_model: str = (
        "models/diarization/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
    )
    # -1 = tự ước lượng số speaker qua threshold (KHÔNG cần nhập số người).
    # Biết chắc N người thì đặt N — chính xác hơn auto.
    diarization_num_speakers: int = Field(default=-1, ge=-1, le=20)
    # Chỉ có hiệu lực khi num_speakers=-1. LỚN hơn → ÍT speaker hơn (ít tách thừa).
    # 0.5 (mặc định cũ sherpa) hay over-split trên MP3 họp tiếng Việt + embedding zh-CN.
    #
    # 0.80 đến từ đo thật HAI CHIỀU (2026-08-17) — quét 0,60-0,90 trên hai file có đáp án
    # biết trước, xem docs/architecture/17-toi-uu-nhan-dang-nguoi-noi.md:
    #   0,72 -> bài giảng 1 người bị tách thành 2 (dựng ra người thứ hai không có thật)
    #   0,90 -> hội thoại 4 người bị dồn còn 3
    # Khoảng đúng cả hai chiều: 0,78-0,84. Chọn 0,80 cho cách đều hai biên hỏng.
    # Chỉ đo một chiều (một file) là sẽ chọn lệch — ngưỡng cao luôn "đẹp" trên file ít người.
    diarization_cluster_threshold: float = Field(default=0.80, ge=0.1, le=2.0)
    # Đoạn speech ngắn hơn ngưỡng này bị sherpa bỏ (giây)
    diarization_min_duration_on: float = Field(default=0.4, ge=0.0, le=5.0)
    # Khoảng lặng cùng speaker ngắn hơn ngưỡng này được gộp trong sherpa (giây)
    diarization_min_duration_off: float = Field(default=0.6, ge=0.0, le=5.0)
    # Gộp đoạn cùng speaker nếu cách nhau dưới ngưỡng (giây) — bước Python sau sherpa
    diarization_merge_gap_s: float = Field(default=0.8, ge=0.0, le=5.0)
    # Speaker có tổng thời lượng nói < ngưỡng này bị gộp vào speaker lân cận (chống role ảo)
    diarization_min_speaker_sec: float = Field(default=8.0, ge=0.0, le=120.0)
    # Hoặc < tỉ lệ tổng thời lượng speech (lấy max với min_speaker_sec)
    diarization_min_speaker_ratio: float = Field(default=0.04, ge=0.0, le=0.5)
    # VAD khi STT cả file. Nhạc/hát: false
    diarization_stt_vad: bool = True
    # Diarize (CPU) + STT (GPU) song song → wall ≈ max(hai bên)
    diarization_parallel: bool = True
    # Sherpa ONNX threads (máy 8c/12t → 8 khi song song với Whisper)
    diarization_num_threads: int = Field(default=8, ge=1, le=32)

    # Voiceprint matching (`voiceprint_service.py`) — nhận lại người nói xuyên file khi thư
    # ký đặt tên. similarity của ứng viên #1 >= ngưỡng này → tự gán, dưới ngưỡng → tạo person
    # mới, luôn trả top-K ứng viên để người dùng tự đổi nếu AI đoán sai (Human-in-the-loop).
    voiceprint_high_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    # Below high: show a review-only candidate. A close runner-up suppresses the suggestion.
    voiceprint_review_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    voiceprint_min_margin: float = Field(default=0.05, ge=0.0, le=1.0)
    voiceprint_top_k: int = Field(default=5, ge=1, le=20)

    # STT confidence (`confidence_scorer.py`) — HITL #1 của tính năng hợp đồng
    # (docs/planning/contract_autofill_plan.md). confidence = min(word.probability) trong 1
    # turn (đã bắt cả ca "cả đoạn yếu" lẫn "1 từ/số nghe nhầm giữa câu trôi chảy" trong cùng
    # một con số). Dưới ngưỡng này -> needs_review. Chỉ áp cho job có `for_contract=True`.
    stt_confidence_threshold: float = Field(default=0.55, ge=0.0, le=1.0)

    # FieldMapper (`field_mapper.py`) — PR3 tính năng hợp đồng. `plausibility` của candidate
    # đã QUA `_kiem_tra_verbatim` (candidate không verbatim bị loại trước khi tới ngưỡng này)
    # >= ngưỡng này -> field khởi tạo needs_review=False (người dùng vẫn sửa được, chỉ là
    # không bị chặn xuất file ngay). Cùng tinh thần confidence-tier của `FactValidator`
    # (fact_extractor.py) — KHÔNG bắt xem lại mù quáng mọi trường, chỉ trường thật sự yếu.
    contract_field_confidence_threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    # Parser V2 còn phải đo trên mẫu thật trước khi bật production (TASK-008 §4B).
    enable_heuristic_template_parse: bool = False
    template_parser_backend: Literal["deepseek", "qwen_v5"] = "deepseek"
    template_parser_compare: bool = False
    template_parser_qwen_v5_enabled: bool = False
    template_parser_qwen_v5_timeout_seconds: float = Field(default=120.0, gt=0, le=300)
    template_parser_fallback_deepseek: bool = True
    modal_templateparser_v5_app_name: str = "p034-templateparser-v5"
    modal_templateparser_v5_class_name: str = "TemplateParserV5"

    # Curator — DeepSeek vs Qwen Stage-1 LoRA tự host (xem agents/nodes/curator.py).
    # `curator_backend` quyết định bản ĐEM ĐI DÙNG cho pipeline phía sau; đổi sang "qwen"
    # là đổi hành vi production, không phải bật thêm log.
    curator_backend: Literal["deepseek", "qwen"] = "deepseek"
    # Bật để chạy CẢ HAI backend trên cùng đầu vào rồi in bảng đối chiếu. Không ảnh hưởng
    # `curator_backend`: bản được chọn vẫn là backend chính, kể cả khi nó lỗi.
    curator_compare: bool = False
    # In nguyên văn đầu vào/đầu ra Curator ra terminal. Mặc định TẮT vì transcript họp là
    # dữ liệu người dùng; chỉ bật khi đang ngồi soi tại máy.
    curator_debug_full_io: bool = False
    # Số ký tự mỗi khối khi KHÔNG bật `curator_debug_full_io`.
    curator_debug_truncate_chars: int = Field(default=800, ge=100, le=100_000)
    curator_modal_timeout_sec: float = Field(default=180.0, gt=0, le=600)
    modal_curator_app_name: str = "p034-curator-qwen"
    modal_curator_class_name: str = "CuratorQwen"

    # Confidence router (agents/nodes/curator_router.py). Segment nào PhoWhisper tự tin thì
    # giữ nguyên text_raw; chỉ segment độ tin cậy thấp mới được PHÉP THỬ qua Qwen — "được
    # thử", không phải "được tin": guard vẫn quyết định có nhận hay không.
    # MẶC ĐỊNH TẮT. Bật lên là đổi hành vi production, phải có manifest ngưỡng đã đóng băng.
    curator_router_enabled: bool = False
    # NGUỒN SỰ THẬT DUY NHẤT của ngưỡng T — một file manifest sinh ra từ tập calibration,
    # không phải hằng số rải rác trong code. Thiếu file / hỏng file => rơi về RAW (không bao
    # giờ rơi về "gửi hết sang Qwen"), xem `curator_router.load_router_config`.
    curator_router_config_path: str = (
        "Finetune/_archive/curator/runs/curator_router_benchmark_v1/confidence_threshold.json"
    )

    # Risk Assessor V2.3 router (services/risk_assessor_router.py). ĐÂY LÀ ROUTER SẢN XUẤT
    # theo benchmark đã đóng băng: đầu vào là text_raw + ngữ cảnh trước/sau + confidence
    # PhoWhisper, đầu ra là P(Need-Curator). `>= threshold` mới gọi DeepSeek Curator.
    # 0.29 KHÔNG phải confidence của PhoWhisper — nó là xác suất của head `need_curator`.
    # MẶC ĐỊNH TẮT: bật lên đòi hỏi model V2.3 đã có đường suy luận thật (xem
    # `src/modal/risk_assessor_v23.py`). Tắt = giữ nguyên hành vi production hiện tại.
    curator_risk_router_enabled: bool = False
    # NGUỒN SỰ THẬT DUY NHẤT của ngưỡng — artifact benchmark đã đóng băng, không hằng số rời.
    curator_risk_router_threshold_path: str = "Finetune/RiskAssessor/configs/frozen_threshold.json"
    modal_risk_assessor_app_name: str = "p034-risk-assessor-v23"
    modal_risk_assessor_class_name: str = "RiskAssessorV23"
    risk_assessor_modal_timeout_sec: float = Field(default=120.0, gt=0, le=600)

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
    access_token_expire_minutes: int = Field(default=60, ge=1)
    refresh_token_expire_days: int = Field(default=7, ge=1)

    # Google OAuth2 (flow authorization code)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/auth/google/callback"
    # Nơi backend redirect người dùng về sau khi Google xác thực xong
    frontend_url: str = "http://localhost:3000"

    # LiveKit Cloud (meeting SFU) — để trống thì app vẫn boot; endpoint token báo lỗi rõ
    livekit_url: str = ""  # wss://xxxx.livekit.cloud
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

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
