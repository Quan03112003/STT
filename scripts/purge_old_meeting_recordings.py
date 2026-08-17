"""Xóa MP3 họp quá hạn (mặc định 90 ngày). Giữ tóm tắt + fact trên DB.

  python scripts/purge_old_meeting_recordings.py
  python scripts/purge_old_meeting_recordings.py --days 30
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.security.recording_store import purge_older_than


def main() -> None:
    parser = argparse.ArgumentParser(description="Xóa MP3 họp cũ, giữ dữ liệu DB")
    parser.add_argument("--days", type=int, default=None, help="Số ngày giữ file (mặc định env/90)")
    args = parser.parse_args()
    n = purge_older_than(args.days)
    print(f"[retention] removed {n} audio files")


if __name__ == "__main__":
    main()
