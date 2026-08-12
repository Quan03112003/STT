"""Đo thời gian diarization (sherpa-onnx) chạy trên CPU máy này.

    python scripts/benchmark_diarization.py data/mock/hop.mp3
    python scripts/benchmark_diarization.py file.wav --threads 4 --lan 3

Đây là nửa còn lại của phép đo: nửa kia là PhoWhisper trên GPU (`modal run modal_app.py`).
Hai nửa chạy độc lập nên đo riêng được, rồi so `t_diarize` với `t_gpu` để biết bên nào là
nút cổ chai khi cho chúng chạy song song thật.

VÌ SAO PHẢI ĐO NHIỀU LẦN (`--lan`): lần đầu tốn thời gian nạp hai model ONNX từ đĩa. Gộp
lần đầu vào trung bình sẽ ra con số bi quan sai. Script tách riêng lần đầu và các lần sau.

VÌ SAO PHẢI ĐẶT `--threads`: mặc định trong config là 8 — con số Tiến chỉnh cho máy Windows
của anh ấy, nơi Whisper ăn GPU nên CPU rảnh hoàn toàn. Nếu bạn định chạy song song với STT
trên CÙNG máy thì phải chia đôi số nhân, nếu không hai bên giành CPU và cả hai cùng chậm.
Khi STT chạy trên Modal thì máy này rảnh, để 8 là đúng.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from faster_whisper.audio import decode_audio  # noqa: E402

from src.config import get_settings  # noqa: E402

DIM, RESET, GREEN, RED, BOLD = "\033[2m", "\033[0m", "\033[32m", "\033[31m", "\033[1m"
SAMPLE_RATE = 16000


def main() -> int:
    ap = argparse.ArgumentParser(description="Đo thời gian diarization trên CPU")
    ap.add_argument("audio", help="File audio (mp3/wav/m4a...)")
    ap.add_argument("--threads", type=int, default=None, help="Ghi đè DIARIZATION_NUM_THREADS")
    ap.add_argument("--speakers", type=int, default=None, help="Số người nói nếu biết trước")
    ap.add_argument("--lan", type=int, default=2, help="Số lần chạy (mặc định 2)")
    args = ap.parse_args()

    # Ghi đè config TRƯỚC khi import diarization — engine đọc settings lúc khởi tạo,
    # đặt sau thì không có tác dụng.
    if args.threads is not None:
        import os

        os.environ["DIARIZATION_NUM_THREADS"] = str(args.threads)
        get_settings.cache_clear()

    from src.services.diarization import diarize_audio, models_ready

    if not models_ready():
        s = get_settings()
        print(f"{RED}Chưa có model diarization.{RESET}")
        print(f"  {s.diarization_segmentation_model}")
        print(f"  {s.diarization_embedding_model}")
        print(f"{DIM}Tải bằng: bash scripts/download_diarization_models.sh{RESET}")
        return 1

    duong_dan = Path(args.audio)
    if not duong_dan.is_file():
        print(f"{RED}Không thấy file: {duong_dan}{RESET}")
        return 1

    settings = get_settings()

    t0 = time.perf_counter()
    audio = decode_audio(str(duong_dan), sampling_rate=SAMPLE_RATE)
    t_decode = time.perf_counter() - t0
    do_dai = len(audio) / SAMPLE_RATE

    print(f"{BOLD}Diarization trên CPU{RESET}")
    print(f"{DIM}file    : {duong_dan.name} · {do_dai:.1f}s audio")
    print(f"threads : {settings.diarization_num_threads}")
    nhan_speaker = (
        str(args.speakers)
        if args.speakers
        else f"tự ước lượng (threshold {settings.diarization_cluster_threshold})"
    )
    print(f"speakers: {nhan_speaker}")
    print(f"decode  : {t_decode:.1f}s{RESET}\n")

    thoi_gian: list[float] = []
    for i in range(1, args.lan + 1):
        t0 = time.perf_counter()
        segs = diarize_audio(audio, num_speakers=args.speakers)
        t = time.perf_counter() - t0
        thoi_gian.append(t)

        nhan = "lần đầu (gồm nạp model)" if i == 1 else f"lần {i}"
        print(f"  {nhan:24} {t:7.1f}s   {t / do_dai:.3f}x thời gian thật")

        if i == 1:
            nguoi = sorted({s.speaker for s in segs})
            print(f"  {DIM}→ {len(segs)} lượt nói, {len(nguoi)} người: {', '.join(nguoi)}{RESET}")

    print()
    if len(thoi_gian) > 1:
        sau = thoi_gian[1:]
        tb = statistics.mean(sau)
        print(f"{GREEN}{BOLD}t_diarize (đã ấm) = {tb:.1f}s{RESET}  "
              f"= {tb / do_dai:.3f}x thời gian thật")
        print(f"{DIM}Nạp model tốn thêm ~{thoi_gian[0] - tb:.1f}s ở lần đầu.{RESET}")
    else:
        print(f"{GREEN}{BOLD}t_diarize = {thoi_gian[0]:.1f}s{RESET} {DIM}(gồm cả nạp model){RESET}")

    print(f"\n{DIM}So với PhoWhisper GPU: modal run modal_app.py --audio {duong_dan}{RESET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
