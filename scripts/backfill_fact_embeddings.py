"""Gán embedding cho các `facts` đang thiếu (`embedding IS NULL`).

Cần thiết sau khi bật lại `EMBEDDING_BACKEND` (local/modal) — mọi fact được tạo TRƯỚC lúc
đó (hoặc lúc Modal lỗi giữa chừng, `gan_embedding_facts` chỉ log warning chứ không raise)
sẽ mãi mãi NULL nếu không backfill tay. Không cần chạy lại tóm tắt — embedding chỉ phụ
thuộc `content` đã có sẵn trong DB.

    python scripts/backfill_fact_embeddings.py           # chạy toàn bộ facts thiếu embedding
    python scripts/backfill_fact_embeddings.py --limit 5 # thử trước vài dòng
"""

import argparse
import sys

from sqlalchemy import select

from src.db.models import Fact
from src.db.session import SessionLocal
from src.services.embedding import gan_embedding_facts


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill facts.embedding còn NULL.")
    parser.add_argument("--limit", type=int, default=None, help="Chỉ xử lý tối đa N dòng (mặc định: toàn bộ)")
    parser.add_argument("--batch-size", type=int, default=20, help="Số fact gửi mỗi lượt gọi embed (mặc định 20)")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        stmt = select(Fact).where(Fact.embedding.is_(None))
        if args.limit:
            stmt = stmt.limit(args.limit)
        facts = list(db.scalars(stmt))

        if not facts:
            print("Không có fact nào thiếu embedding.")
            return 0

        print(f"Tìm thấy {len(facts)} fact thiếu embedding — bắt đầu backfill theo lô {args.batch_size}.")

        tong_thanh_cong = 0
        for i in range(0, len(facts), args.batch_size):
            lo = facts[i : i + args.batch_size]
            gan_embedding_facts(db, lo)
            db.commit()
            xong_lo = sum(1 for f in lo if f.embedding is not None)
            tong_thanh_cong += xong_lo
            print(f"  lô {i // args.batch_size + 1}: {xong_lo}/{len(lo)} có embedding")

        con_thieu = sum(1 for f in facts if f.embedding is None)
        print(f"\nHoàn tất: {tong_thanh_cong}/{len(facts)} fact đã có embedding.")
        if con_thieu:
            print(f"Còn {con_thieu} fact vẫn NULL — kiểm tra log ở trên (Modal lỗi/content rỗng).")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
