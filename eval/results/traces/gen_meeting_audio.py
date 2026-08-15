"""Sinh audio họp giả lập 2 người nói bằng edge-tts để làm eval evidence — nội dung hư cấu,
không liên quan dữ liệu thật, đúng cách project tự đề xuất test (ARCHITECTURE.md §01)."""

import asyncio
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

OUT_DIR = Path(__file__).parent
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# (voice, tên vai, câu nói) — nội dung có chủ đích: 1 decision, 1 budget, 1 deadline,
# 1 open question, 1 risk, 1 owner — để biết trước "đáp án đúng" mà đối chiếu output AI.
LINES = [
    ("vi-VN-NamMinhNeural", "Quang", "Chào chị Lan, mình bắt đầu họp sprint review dự án Ánh Dương nhé."),
    ("vi-VN-HoaiMyNeural", "Lan", "Vâng anh Quang, tuần này bên em làm xong phần giao diện trang chủ rồi."),
    ("vi-VN-NamMinhNeural", "Quang", "Tốt. Về lưu trữ ảnh sản phẩm, mình chốt dùng Cloudflare R2 cho toàn bộ ảnh, không dùng Amazon S3 nữa."),
    ("vi-VN-HoaiMyNeural", "Lan", "Dạ em ghi nhận. Còn ngân sách marketing quý này là bao nhiêu để em lên kế hoạch quảng cáo?"),
    ("vi-VN-NamMinhNeural", "Quang", "Ngân sách marketing quý này là hai trăm triệu đồng, không được vượt quá con số đó."),
    ("vi-VN-HoaiMyNeural", "Lan", "Em hiểu rồi. Deadline bản demo là khi nào ạ?"),
    ("vi-VN-NamMinhNeural", "Quang", "Bản demo phải xong trước ngày hai mươi tháng tám để kịp trình khách hàng."),
    ("vi-VN-HoaiMyNeural", "Lan", "Rõ rồi anh. Còn việc có làm thêm bản tiếng Anh cho website hay không thì sao ạ?"),
    ("vi-VN-NamMinhNeural", "Quang", "Cái đó chưa chốt, để tuần sau bàn tiếp, hiện tại ưu tiên bản tiếng Việt trước."),
    ("vi-VN-HoaiMyNeural", "Lan", "Em thấy rủi ro lớn nhất là bên thiết kế bên ngoài hay giao chậm, có thể ảnh hưởng tiến độ chung."),
    ("vi-VN-NamMinhNeural", "Quang", "Đúng vậy, anh sẽ trực tiếp làm việc với bên thiết kế để đốc thúc tiến độ."),
    ("vi-VN-HoaiMyNeural", "Lan", "Dạ vâng, vậy hôm nay họp đến đây thôi ạ, cảm ơn anh."),
]


async def sinh_dong(idx: int, voice: str, text: str) -> Path:
    p = OUT_DIR / f"line_{idx:02d}.mp3"
    if p.exists() and p.stat().st_size > 0:
        return p
    import edge_tts

    last_err = None
    for attempt in range(5):
        try:
            communicate = edge_tts.Communicate(text, voice)
            await communicate.save(str(p))
            return p
        except Exception as e:  # noqa: BLE001 — retry rate-limit / transient network hiccups
            last_err = e
            await asyncio.sleep(2 * (attempt + 1))
    raise last_err


async def main() -> None:
    parts = []
    for i, (voice, _speaker, text) in enumerate(LINES):
        p = await sinh_dong(i, voice, text)
        parts.append(p)
        print(f"  [{i:02d}] {voice:<22} {text[:50]}...")

    # Nối bằng ffmpeg concat demuxer, chèn 0.6s im lặng giữa mỗi câu cho VAD/diarization
    # tách đoạn dễ hơn (giả lập khoảng dừng tự nhiên khi người khác chuẩn bị nói).
    silence = OUT_DIR / "silence.mp3"
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "0.6", "-q:a", "9", str(silence)],
        check=True, capture_output=True,
    )

    concat_list = OUT_DIR / "concat_list.txt"
    with concat_list.open("w") as f:
        for p in parts:
            f.write(f"file '{p.name}'\n")
            f.write(f"file '{silence.name}'\n")

    out = OUT_DIR / "meeting_test.mp3"
    subprocess.run(
        [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(out)],
        check=True, capture_output=True, cwd=str(OUT_DIR),
    )
    dur = subprocess.run(
        [FFMPEG, "-i", str(out)], capture_output=True, text=True,
    ).stderr
    print(f"\n✅ {out} — {out.stat().st_size} bytes")
    for line in dur.splitlines():
        if "Duration" in line:
            print(f"   {line.strip()}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
