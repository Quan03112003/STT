"""Worker TẠM THỜI xử lý audio_jobs đang chờ (status=pending).

KHÔNG PHẢI RQ/Celery thật — vẫn là câu hỏi "còn mở" ở `.claude/claude.md` §8. Đây là cầu nối
polling đơn giản giữa luồng upload (frontend → R2 → `audio_jobs`) và 4 agent
(Curator→Analyst→Critic→Highlighter), để CÓ KẾT QUẢ THẬT ngay trong lúc hàng đợi thật
(RQ/Celery) chưa dựng xong. Khi có RQ, logic xử lý (`process_audio_job()`) giữ nguyên — chỉ
đổi chỗ gọi nó từ vòng lặp dưới đây sang một task RQ.

    # xử lý hết job đang pending rồi thoát
    python scripts/process_audio_jobs.py

    # chạy liên tục như một worker thật, quét job mới mỗi 5s
    python scripts/process_audio_jobs.py --watch --interval 5
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db.enums import AudioJobStatus  # noqa: E402
from src.db.models import AudioJob  # noqa: E402
from src.db.session import SessionLocal  # noqa: E402
from src.services.audio_pipeline_service import process_audio_job  # noqa: E402
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m", "\033[1m",
)


def xu_ly_mot_luot() -> int:
    """Xử lý hết job đang `pending`, trả về số job đã xử lý."""
    db = SessionLocal()
    try:
        cho_xu_ly = (
            db.query(AudioJob)
            .filter(AudioJob.status == AudioJobStatus.PENDING)
            .order_by(AudioJob.created_at)
            .all()
        )
        job_ids = [j.id for j in cho_xu_ly]  # tách khỏi session trước khi xử lý từng job riêng
    finally:
        db.close()

    if not job_ids:
        return 0

    for job_id in job_ids:
        print(f"{DIM}{'─' * 66}{RESET}")
        print(f"{BOLD}Job {job_id}{RESET}")
        t0 = time.perf_counter()
        process_audio_job(job_id)  # tự mở session riêng, tự cập nhật status/progress_stage
        elapsed = time.perf_counter() - t0

        db = SessionLocal()
        try:
            job = db.get(AudioJob, job_id)
            if job.status == AudioJobStatus.DONE:
                print(
                    f"  {GREEN}✓ done{RESET}  {job.duration_sec}s audio · {elapsed:.1f}s xử lý\n"
                    f"  {DIM}tóm tắt: {(job.summary_text or '')[:100]}{RESET}"
                )
            else:
                print(f"  {RED}✗ {job.status}{RESET}  {job.error_message}")
        finally:
            db.close()

    return len(job_ids)


def main() -> int:
    ap = argparse.ArgumentParser(description="Xử lý audio_jobs đang pending")
    ap.add_argument("--watch", action="store_true", help="Chạy liên tục, quét job mới định kỳ")
    ap.add_argument("--interval", type=float, default=5.0, help="Giây giữa mỗi lần quét (--watch)")
    args = ap.parse_args()

    if not supports_structured_output():
        print(f"{YELLOW}Provider ({describe_llm()}) không hỗ trợ structured output.{RESET}")
        return 1
    print(f"{DIM}LLM: {describe_llm()}{RESET}")

    if not args.watch:
        n = xu_ly_mot_luot()
        print(f"\n{'-' * 66}\n{GREEN if n else DIM}{n} job đã xử lý{RESET}")
        return 0

    print(f"{DIM}Đang chạy ở chế độ watch, quét mỗi {args.interval}s. Ctrl+C để dừng.{RESET}")
    try:
        while True:
            n = xu_ly_mot_luot()
            if n == 0:
                print(f"{DIM}.{RESET}", end="", flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nDừng.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
