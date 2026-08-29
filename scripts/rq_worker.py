"""Worker RQ xử lý hàng đợi `audio` — chạy STT và tóm tắt ở TIẾN TRÌNH RIÊNG.

    python scripts/rq_worker.py              # chạy mãi, chờ job mới
    python scripts/rq_worker.py --burst      # làm hết job đang chờ rồi thoát (dùng cho CI)

Đây là thứ thay `BackgroundTasks`. Vì worker nằm ngoài tiến trình web nên `uvicorn --reload`
nhảy hay Ctrl+C server đều KHÔNG giết job đang chạy nữa.

VÌ SAO `SpawnWorker` CHỨ KHÔNG PHẢI `SimpleWorker` / `Worker` MẶC ĐỊNH

`Worker` mặc định fork một tiến trình con cho MỖI job. Với PhoWhisper local điều đó từng đắt:

    - `@lru_cache` ở `get_whisper_model()` nằm trong tiến trình con -> chết theo con
    - mỗi job nạp lại model ~1.3 GB từ đầu, mất vài chục giây trước khi làm được gì
    - trên macOS, fork sau khi đã nạp thư viện native (torch/ctranslate2) còn hay crash
      (phải đặt OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES mới tránh được)

`SimpleWorker.kill_horse()` là no-op trong RQ 2.10, nên `send_stop_job_command()` không thể
dừng đúng job đang chạy. `Worker` chuẩn giữ worker cha sống và chạy mỗi job trong work-horse
riêng, cho phép stop/cancel chính xác. PhoWhisper production nằm trên Modal nên work-horse
không làm mất cache GPU. Không dùng `SpawnWorker`: RQ 2.10 không serialize được Redis client
hiện tại vào subprocess (`HImportRegistry`), khiến mọi job fail trước khi vào hàm xử lý.

`with_scheduler=True` là BẮT BUỘC: `Retry(interval=[30, 120])` bên `endpoints/voice.py` đặt
job vào lịch chờ, không có scheduler thì job hẹn giờ nằm im mãi không ai chạy.
"""

from __future__ import annotations

import argparse
import sys
import threading

# Windows console (cp1252) không in được tiếng Việt — ép UTF-8 kẻo print sập worker lúc start.
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rq import SimpleWorker, Worker  # noqa: E402
from rq.job import Job  # noqa: E402
from rq.queue import Queue  # noqa: E402
from rq.timeouts import TimerDeathPenalty  # noqa: E402

from src.config import get_settings  # noqa: E402
from src.core.logging import setup_logging  # noqa: E402
from src.queue import TEN_QUEUE, get_queue, get_redis, redis_song  # noqa: E402
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED = "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m"

# Nhịp tim: đập mỗi 30s, khai báo sống thêm 90s. Worker bị kill thì key hết hạn sau ~90s
# và `job_status_service._worker_con_song()` phát hiện ra ngay.
NHIP_GIAY = 30
SONG_THEM_GIAY = 90

# RQ scheduler spawn process con — trên Windows hay crash
# `TypeError: cannot pickle '_thread.lock' object` rồi worker chết ngay sau "Listening",
# job nằm queue mãi → FE khoá nút vì status=processing. Tắt scheduler trên win32;
# lần chạy đầu vẫn OK, chỉ mất cơ chế Retry hẹn giờ.
DUNG_SCHEDULER = sys.platform != "win32"


WorkerBase = SimpleWorker if sys.platform == "darwin" else Worker


class WorkerCoNhipTim(WorkerBase):
    """`Worker` + nhịp tim ngắn trong lúc work-horse làm việc.

    Giữ heartbeat 30s/TTL 90s để worker chết được phát hiện nhanh, độc lập với timeout job.

    Hệ quả nếu để nguyên: worker bị SIGKILL/OOM thì key của nó vẫn nằm trong Redis suốt 2
    tiếng, `Worker.all()` vẫn thấy nó "sống", và job kẹt `processing` đúng 2 tiếng mới được
    phát hiện. Tức là cơ chế nhịp tim ở `job_status_service` coi như vô dụng.

    (Bản `Worker` mặc định không dính lỗi này vì tiến trình cha đập nhịp hộ trong lúc tiến
    trình con làm việc — nhưng fork lại làm mất model PhoWhisper đã nạp, xem docstring trên.)

    Luồng nhịp tim là daemon: worker chết thì nó chết theo, đúng ý — nhịp tim phải tắt cùng
    lúc với thứ mà nó đang chứng minh là còn sống.
    """

    def execute_job(self, job: Job, queue: Queue) -> None:
        dung = threading.Event()

        def dap_nhip() -> None:
            while not dung.wait(NHIP_GIAY):
                try:
                    self.heartbeat(SONG_THEM_GIAY)
                except Exception:  # Redis chớp nhoáng — lần sau đập lại, đừng làm chết job
                    pass

        nhip = threading.Thread(target=dap_nhip, daemon=True, name="rq-heartbeat")
        nhip.start()
        try:
            super().execute_job(job, queue)
        finally:
            dung.set()

    def get_heartbeat_ttl(self, job: Job) -> int:
        # Lần đập đầu tiên (do RQ gọi lúc nhận job) cũng phải ngắn, nếu không thì cửa sổ
        # 2 tiếng vẫn xuất hiện trong 30 giây đầu trước khi luồng nhịp tim kịp chạy.
        return SONG_THEM_GIAY


def run_worker(burst: bool = False, install_signal_handlers: bool = True) -> int:
    """Chạy `WorkerCoNhipTim` cho tới khi bị ngắt (hoặc hết job nếu `burst=True`).

    Tách khỏi `main()` để dùng lại được từ nơi khác ngoài CLI — vd. thread nền trong
    `src/main.py` khi `settings.run_worker_in_process=True` (deploy 1 service, không
    có Background Worker riêng).

    `install_signal_handlers=False` BẮT BUỘC khi gọi từ thread nền (không phải main
    thread): RQ mặc định cài SIGINT/SIGTERM handler lúc `work()`, mà Python chỉ cho
    cài signal handler ở main thread — gọi từ thread khác sẽ `ValueError` ngay lập
    tức, thread chết âm thầm, và job nằm hàng đợi mãi không ai xử lý (không có log lỗi
    rõ ràng vì exception nằm trong thread, không lan lên tiến trình chính).
    """
    setup_logging()
    settings = get_settings()

    if not redis_song():
        print(
            f"{RED}Không kết nối được Redis tại {settings.redis_url}{RESET}\n"
            f"Khởi động bằng: {DIM}docker compose up -d redis{RESET}"
        )
        return 1

    # Cảnh báo sớm thay vì để job tóm tắt chạy tới nơi mới chết: STT vẫn dùng được
    # bình thường nếu thiếu LLM, nên chỉ cảnh báo chứ không chặn worker khởi động.
    if not supports_structured_output():
        print(f"{YELLOW}Cảnh báo: {describe_llm()} không hỗ trợ structured output — "
              f"job tóm tắt sẽ lỗi, job STT vẫn chạy bình thường.{RESET}")

    print(
        f"{GREEN}Worker sẵn sàng{RESET} · queue={TEN_QUEUE} · redis={settings.redis_url}\n"
        f"{DIM}LLM: {describe_llm()} · timeout mỗi job: {settings.rq_job_timeout}s "
        f"· retry: {settings.rq_max_retry} lần"
        f" · scheduler: {'bật' if DUNG_SCHEDULER else 'tắt (Windows)'}{RESET}\n"
        f"{DIM}Ctrl+C để dừng (job đang chạy sẽ được chạy nốt).{RESET}"
    )
    if not DUNG_SCHEDULER:
        print(
            f"{YELLOW}Cảnh báo: scheduler RQ tắt trên Windows — job chạy lần đầu vẫn OK, "
            f"nhưng Retry hẹn giờ sẽ không tự kích hoạt.{RESET}"
        )

    worker = WorkerCoNhipTim([get_queue()], connection=get_redis())
    if not install_signal_handlers:
        # rq 2.x: work() KHONG con nhan tham so install_signal_handlers nua, no
        # luon tu goi self._install_signal_handlers() ben trong (goi signal.signal()
        # -> ValueError o thread khong phai main thread). Ghi de thang phuong thuc
        # nay thanh no-op cho DUNG instance nay (khong dung chung 1 lop worker
        # subclass cho ca 2 truong hop nen an toan de override tren instance).
        worker._install_signal_handlers = lambda: None  # type: ignore[method-assign]
        # Cung ly do: death_penalty_class mac dinh (UnixSignalDeathPenalty) dung
        # SIGALRM de canh timeout MOI JOB - cung chi chay duoc o main thread. Da
        # gap that: job chay xong roi ValueError ngay o buoc setup_death_penalty(),
        # RQ tu retry roi lai loi y het, job khong bao gio xong. TimerDeathPenalty
        # dung threading.Timer + PyThreadState_SetAsyncExc thay vi signal - chay
        # duoc tu thread bat ky.
        worker.death_penalty_class = TimerDeathPenalty
    worker.work(burst=burst, with_scheduler=DUNG_SCHEDULER)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Worker RQ cho hàng đợi audio")
    ap.add_argument("--burst", action="store_true", help="Làm hết job đang chờ rồi thoát")
    args = ap.parse_args()
    return run_worker(burst=args.burst)


if __name__ == "__main__":
    raise SystemExit(main())
