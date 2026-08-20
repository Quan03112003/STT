"""CLI test core AI trên terminal (chưa có UI).

Usage:
    python -m src.cli path/to/audio.mp3
    python -m src.cli path/to/audio.mp3 --no-chat   # chỉ transcribe + phân tích, bỏ qua Q&A
"""

import argparse
import asyncio
import sys

# Console Windows mặc định dùng cp1252, không in được tiếng Việt
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

# Phải nằm SAU `reconfigure` ở trên: các module này in ra stdout/stderr ngay lúc import,
# console Windows cp1252 sẽ vỡ tiếng Việt nếu chưa đổi encoding trước.
from src.agents.voice_graph import voice_agent  # noqa: E402
from src.services.qa import TranscriptQA  # noqa: E402

DIVIDER = "=" * 60


async def run(audio_path: str, chat: bool) -> int:
    print(f"[1/3] Đang transcribe bằng Whisper: {audio_path}")
    print("      (lần đầu chạy sẽ tải model, có thể mất vài phút...)")

    result = await voice_agent.ainvoke({"audio_path": audio_path})

    if result.get("transcript"):
        print(f"\n{DIVIDER}\nTRANSCRIPT (ngôn ngữ: {result['language']}, "
              f"thời lượng: {result['duration']:.1f}s)\n{DIVIDER}")
        print(result["transcript"])

    if result.get("error"):
        print(f"\nLỖI: {result['error']}")
        return 1

    print(f"\n{DIVIDER}\nTÓM TẮT\n{DIVIDER}")
    print(result["summary"])

    print(f"\n{DIVIDER}\nÝ CHÍNH\n{DIVIDER}")
    for i, point in enumerate(result.get("main_points", []), 1):
        print(f"  {i}. {point}")

    action_items = result.get("action_items", [])
    if action_items:
        print(f"\n{DIVIDER}\nVIỆC CẦN LÀM\n{DIVIDER}")
        for i, item in enumerate(action_items, 1):
            line = f"  {i}. {item['task']}"
            if item.get("owner"):
                line += f" — phụ trách: {item['owner']}"
            if item.get("deadline"):
                line += f" — hạn: {item['deadline']}"
            print(line)

    print(f"\n{DIVIDER}\nTỪ KHÓA\n{DIVIDER}")
    for i, kw in enumerate(result["keywords"], 1):
        print(f"  {i}. {kw}")

    if not chat:
        return 0

    print(f"\n{DIVIDER}\nCHAT — hỏi đáp về nội dung trên (gõ 'exit' để thoát)\n{DIVIDER}")
    qa = TranscriptQA(transcript=result["transcript"], summary=result["summary"])

    while True:
        try:
            question = input("\nBạn: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            continue
        if question.lower() in {"exit", "quit", "q"}:
            break
        answer = await qa.ask(question)
        print(f"Bot: {answer}")

    print("\nTạm biệt!")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Voice-to-text AI bot (Whisper + LLM)")
    parser.add_argument("audio", help="Đường dẫn file audio (mp3, wav, m4a, ...)")
    parser.add_argument("--no-chat", action="store_true", help="Bỏ qua phần chat hỏi đáp")
    args = parser.parse_args()

    sys.exit(asyncio.run(run(args.audio, chat=not args.no_chat)))


if __name__ == "__main__":
    main()
