"""Stage 14 — Load Testing & Verification (PLAN A: Online Meeting Streaming STT).

Kiểm thử tải với 3 kịch bản của PLAN A:
    1x2  — 1 meeting × 2 người
    1x5  — 1 meeting × 5 người
    5xM  — 5 meetings đồng thời (mỗi phòng 2 người)

Đo lường:
    - Throughput ingestion (chunk/s) + latency trung bình / chunk
    - Redis depth: XLEN (số chunk trong stream) + XPENDING (chunk chưa ACK)
    - Drain time: từ lúc worker chạy tới khi last_processed == last_received
    - Chunk drop rate: sent - processed - pending (mục tiêu 0%)
    - RTF (Real-Time Factor): elapsed / audio_duration — chỉ đo được với STT thật
      (--real-stt dùng model local / Modal; mặc định mock STT để đo pipeline)

Cách chạy:
    # Redis emulator (không cần Redis thật — sandbox/CI)
    python scripts/streaming_load_benchmark.py

    # Redis thật (docker compose up -d redis)
    python scripts/streaming_load_benchmark.py --redis-url redis://localhost:6379

    # Có STT thật (đo RTF) — cần model PhoWhisper local hoặc STT_BACKEND=modal
    python scripts/streaming_load_benchmark.py --real-stt

    # Một kịch bản cụ thể + xuất báo cáo markdown
    python scripts/streaming_load_benchmark.py --scenario 1x5 --report docs/STREAMING_LOAD_TEST_REPORT.md
"""

from __future__ import annotations

import argparse
import base64
import fnmatch
import os
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Windows console (cp1252) không in được tiếng Việt — ép UTF-8 kẻo print sập benchmark.
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SAMPLE_RATE = 16000
CHUNK_SECONDS = 2.0          # 1 chunk ≈ 2s audio (khớp frontend)
SCENARIOS = {
    "1x2": {"meetings": 1, "users_per_meeting": 2, "chunks_per_user": 30},   # 60s audio / người
    "1x5": {"meetings": 1, "users_per_meeting": 5, "chunks_per_user": 20},   # 40s audio / người
    "5xM": {"meetings": 5, "users_per_meeting": 2, "chunks_per_user": 15},   # 5 phòng song song
}


class FakeRedis:
    """Redis emulator tối thiểu — đủ để chạy pipeline streaming thật trong sandbox.

    Trả về bytes (giống redis-py) để code production không cần phân biệt.
    """

    def __init__(self) -> None:
        self.streams: dict[str, list[tuple[str, dict]]] = {}
        self.groups: dict[str, dict[str, dict[str, dict]]] = {}
        self.delivered: dict[tuple[str, str], set[str]] = {}
        self.hashes: dict[str, dict[bytes, bytes]] = {}
        self.lists: dict[str, list[bytes]] = {}
        self.published: list[tuple[str, bytes]] = []
        self._seq = 0

    # ---- stream ----
    def xadd(self, key: str, fields: dict) -> str:
        self._seq += 1
        msg_id = f"1-{self._seq}"
        encoded = {str(k).encode(): str(v).encode() for k, v in fields.items()}
        self.streams.setdefault(key, []).append((msg_id, encoded))
        return msg_id

    def xgroup_create(self, key: str, group: str, id: str = "0", mkstream: bool = False) -> None:
        self.groups.setdefault(key, {}).setdefault(group, {})

    def xreadgroup(self, groupname, consumername, streams, count=None, block=None):
        out = []
        for key, start in streams.items():
            if start != ">":
                continue
            g = self.groups.get(key, {}).setdefault(groupname, {})
            pending = g.setdefault(consumername, {})
            delivered = self.delivered.setdefault((key, groupname), set())
            new = []
            for msg_id, fields in self.streams.get(key, []):
                if msg_id not in delivered:
                    delivered.add(msg_id)
                    pending[msg_id] = fields
                    new.append((msg_id, fields))
                    if count and len(new) >= count:
                        break
            if new:
                out.append((key, new))
        return out

    def xack(self, key: str, group: str, *msg_ids: str) -> int:
        g = self.groups.get(key, {}).get(group, {})
        n = 0
        for pending in g.values():
            for mid in msg_ids:
                if pending.pop(mid, None) is not None:
                    n += 1
        return n

    def xautoclaim(self, key, group, consumer, min_idle_time, start_id, count=None):  # noqa: ARG002
        # Emulator không theo dõi clock; mọi pending từ consumer khác được xem là stale.
        grouped = self.groups.get(key, {}).get(group, {})
        target = grouped.setdefault(consumer, {})
        claimed = []
        for owner, pending in list(grouped.items()):
            if owner == consumer:
                continue
            for msg_id, fields in list(pending.items()):
                target[msg_id] = fields
                pending.pop(msg_id, None)
                claimed.append((msg_id, fields))
                if count and len(claimed) >= count:
                    return ("0-0", claimed, [])
        return ("0-0", claimed, [])

    def xpending(self, key: str, group: str) -> int:
        g = self.groups.get(key, {}).get(group, {})
        return sum(len(p) for p in g.values())

    def xlen(self, key: str) -> int:
        return len(self.streams.get(key, []))

    # ---- hash ----
    def hset(self, key: str, field=None, value=None, mapping=None, **kwargs) -> int:
        h = self.hashes.setdefault(key, {})
        if mapping is None:
            mapping = kwargs if field is None else {field: value}
        for k, v in mapping.items():
            h[str(k).encode()] = str(v).encode()
        return len(h)

    def hgetall(self, key: str) -> dict:
        return self.hashes.get(key, {})

    def hget(self, key: str, field) -> bytes | None:
        return self.hashes.get(key, {}).get(str(field).encode())

    def hincrby(self, key: str, field, amount: int = 1) -> int:
        current = int(self.hget(key, field) or 0)
        updated = current + amount
        self.hset(key, field, updated)
        return updated

    # ---- list ----
    def rpush(self, key: str, *values) -> int:
        lst = self.lists.setdefault(key, [])
        for v in values:
            lst.append(v if isinstance(v, bytes) else str(v).encode())
        return len(lst)

    def lrange(self, key: str, start: int, end: int) -> list:
        lst = self.lists.get(key, [])
        if end < 0:
            return lst[start:]
        return lst[start : end + 1]

    def llen(self, key: str) -> int:
        return len(self.lists.get(key, []))

    def ltrim(self, key: str, start: int, end: int) -> None:
        lst = self.lists.get(key, [])
        self.lists[key] = lst[start:] if end < 0 else lst[start : end + 1]

    # ---- misc ----
    def exists(self, *keys) -> int:
        return sum(1 for k in keys if k in self.hashes or k in self.streams or k in self.lists)

    def keys(self, pattern: str = "*") -> list:
        found = set(self.streams) | set(self.hashes) | set(self.lists)
        return [k.encode() for k in found if fnmatch.fnmatch(k, pattern)]

    def publish(self, channel: str, message) -> int:
        self.published.append((channel, message if isinstance(message, bytes) else str(message).encode()))
        return 1

    def ping(self) -> bool:
        return True


def make_pcm_chunk(seconds: float = CHUNK_SECONDS, freq: float = 440.0) -> str:
    """Sinh 1 chunk PCM Int16 16kHz (sine wave) → base64, khớp worker decode."""
    n = int(SAMPLE_RATE * seconds)
    samples = (np.sin(np.linspace(0, freq * 2 * np.pi, n)) * 16384).astype(np.int16)
    return base64.b64encode(samples.tobytes()).decode("utf-8")


def ingest_burst(db, meeting_id: uuid.UUID, user_id: uuid.UUID, chunks: int, pcm_b64: str) -> tuple[int, float]:
    """Ingest `chunks` chunk liên tiếp, trả (số chunk accepted, tổng thời gian)."""
    from src.models.meeting_stream import AudioChunkPayload
    from src.services import meeting_stream_service

    t0 = time.perf_counter()
    accepted = 0
    for seq in range(chunks):
        payload = AudioChunkPayload(
            stream_session_id=f"bench-{user_id}",
            participant_id=user_id,
            sequence=seq,
            start_ms=int(seq * CHUNK_SECONDS * 1000),
            end_ms=int((seq + 1) * CHUNK_SECONDS * 1000),
            pcm_base64=pcm_b64,
        )
        res = meeting_stream_service.ingest_audio_chunk(db, meeting_id, payload)
        if res.status == "accepted":
            accepted += 1
    elapsed = time.perf_counter() - t0
    return accepted, elapsed


def run_worker_drain(redis, timeout_s: float = 120.0) -> dict:
    """Mô phỏng đúng vòng lặp worker: XREADGROUP → process_stream_chunk → XACK.

    Dùng consumer name CỐ ĐỊNH (như worker thật) — ">" chỉ trả chunk chưa giao.
    Trả về (drained, elapsed_s, processed_total).
    """
    import scripts.streaming_stt_worker as worker_mod
    db = worker_mod.SessionLocal()
    consumer = "bench-worker"
    t0 = time.perf_counter()
    processed = 0
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        keys = redis.keys("meeting:*:participant:*:audio")
        if not keys:
            break
        any_work = False
        for key in keys:
            stream_key = key.decode("utf-8")
            try:
                redis.xgroup_create(stream_key, worker_mod.CONSUMER_GROUP_NAME, id="0", mkstream=True)
            except Exception:
                pass
            messages = redis.xreadgroup(
                groupname=worker_mod.CONSUMER_GROUP_NAME,
                consumername=consumer,
                streams={stream_key: ">"},
                count=10,
                block=100,
            )
            for _s_key, chunk_list in messages:
                for msg_id, data in chunk_list:
                    worker_mod.process_stream_chunk(
                        redis, db, stream_key,
                        msg_id.decode() if isinstance(msg_id, bytes) else msg_id,
                        data,
                    )
                    processed += 1
                    any_work = True
        if not any_work:
            done = True
            for key in keys:
                parts = key.decode().split(":")
                if len(parts) < 4:
                    continue
                meta_key = f"meeting:{parts[1]}:participant:{parts[3]}:meta"
                raw = redis.hgetall(meta_key)
                if not raw:
                    continue
                last_recv = int(raw.get(b"last_received_sequence", b"0"))
                last_proc = int(raw.get(b"last_processed_sequence", b"0"))
                if last_proc < last_recv:
                    done = False
                    break
            if done:
                break
            time.sleep(0.01)
    elapsed = time.perf_counter() - t0
    db.close()
    return {"drained": elapsed < timeout_s, "elapsed_s": round(elapsed, 3), "processed": processed}


def measure_rtf(seconds: float = 5.0) -> dict:
    """Đo RTF thật: transcribe window `seconds` bằng engine đang cấu hình (local/Modal)."""
    import scripts.streaming_stt_worker as worker_mod

    audio = np.zeros(int(SAMPLE_RATE * seconds), dtype=np.float32)
    t0 = time.perf_counter()
    text = worker_mod.transcribe_window(audio, time_offset=0.0)
    elapsed = time.perf_counter() - t0
    return {
        "window_s": seconds,
        "elapsed_s": round(elapsed, 3),
        "rtf": round(elapsed / seconds, 3),
        "text": (text or "")[:40],
    }


def run_scenario(name: str, cfg: dict, redis, db) -> dict:
    """Chạy 1 kịch bản đầy đủ: ingest → depth → drain → drop rate."""
    from src.db.enums import MeetingStatus
    from src.db.models import Meeting, MeetingParticipant
    from src.services import meeting_stream_service

    pcm_b64 = make_pcm_chunk()
    meetings: list[tuple[uuid.UUID, list[uuid.UUID]]] = []

    for m in range(cfg["meetings"]):
        meeting = Meeting(
            id=uuid.uuid4(), host_id=uuid.uuid4(),
            room_name=f"LOAD-{name}-{m}", title=f"Load {name} #{m}",
            status=MeetingStatus.LIVE,
        )
        db.add(meeting)
        db.flush()
        users = []
        for _u in range(cfg["users_per_meeting"]):
            uid = uuid.uuid4()
            db.add(MeetingParticipant(
                meeting_id=meeting.id, user_id=uid, person_id=uid,
                joined_at=datetime.now(UTC),
            ))
            users.append(uid)
        meetings.append((meeting.id, users))
    db.commit()

    # 1) Ingestion burst (đo throughput + latency)
    t_ingest_total = 0.0
    sent_total = 0
    for meeting_id, users in meetings:
        for uid in users:
            accepted, elapsed = ingest_burst(db, meeting_id, uid, cfg["chunks_per_user"], pcm_b64)
            sent_total += accepted
            t_ingest_total += elapsed
    total_chunks = cfg["meetings"] * cfg["users_per_meeting"] * cfg["chunks_per_user"]

    # 2) Redis depth ngay sau ingest (trước khi worker chạy)
    depth_before = 0
    for meeting_id, users in meetings:
        for uid in users:
            depth_before += redis.xlen(f"meeting:{meeting_id}:participant:{uid}:audio")

    # 2b) Gửi END marker cho mọi participant (mô phỏng đúng luồng thật: participant rời
    # phòng / host bấm END → marker END flush nốt buffer cuối < 3s của worker).
    for meeting_id, users in meetings:
        for uid in users:
            redis.xadd(f"meeting:{meeting_id}:participant:{uid}:audio", {
                "participant_id": str(uid),
                "sequence": str(cfg["chunks_per_user"] - 1),
                "is_end": "1",
                "created_at": datetime.now(UTC).isoformat(),
            })

    # 3) Drain — worker thật (STT đã được patch mock/thật ở main)
    drain = run_worker_drain(redis)

    # 4) Drop rate + pending sau drain
    pending_after = 0
    processed_total = 0
    for meeting_id, users in meetings:
        for uid in users:
            meta = redis.hgetall(f"meeting:{meeting_id}:participant:{uid}:meta")
            last_proc = int(meta.get(b"last_processed_sequence", b"-1"))
            processed_total += last_proc + 1
            xp = redis.xpending(
                f"meeting:{meeting_id}:participant:{uid}:audio",
                meeting_stream_service.CONSUMER_GROUP_NAME,
            )
            # redis-py 8.x trả summary dict {"pending": N, ...} khi không có COUNT
            pending_after += int(xp.get("pending", 0)) if isinstance(xp, dict) else int(xp or 0)
    dropped = max(0, total_chunks - processed_total - pending_after)

    return {
        "scenario": name,
        "meetings": cfg["meetings"],
        "users": cfg["meetings"] * cfg["users_per_meeting"],
        "chunks_sent": total_chunks,
        "chunks_accepted": sent_total,
        "ingest_s": round(t_ingest_total, 3),
        "ingest_chunk_per_s": round(sent_total / t_ingest_total, 1) if t_ingest_total else 0,
        "latency_ms_per_chunk": round(t_ingest_total / total_chunks * 1000, 2) if total_chunks else 0,
        "redis_depth_before_worker": depth_before,
        "processed": processed_total,
        "pending_after": pending_after,
        "dropped": dropped,
        "drop_rate_pct": round(dropped / total_chunks * 100, 3) if total_chunks else 0,
        "drain_s": drain["elapsed_s"],
        "drained_ok": drain["drained"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Stage 14 — Load Testing & Verification (PLAN A)")
    ap.add_argument("--redis-url", default="", help="Redis thật (vd redis://localhost:6379). Bỏ trống = Redis emulator.")
    ap.add_argument("--scenario", choices=["1x2", "1x5", "5xM", "all"], default="all")
    ap.add_argument("--real-stt", action="store_true", help="Dùng STT thật (đo RTF) — mặc định mock để đo pipeline")
    ap.add_argument("--report", default="", help="Đường dẫn file báo cáo markdown (mặc định: không ghi)")
    args = ap.parse_args()

    # ---- Redis: thật hoặc emulator ----
    if args.redis_url:
        os.environ["REDIS_URL"] = args.redis_url
        from src.config import get_settings
        from src.queue import get_redis

        get_settings.cache_clear()
        get_redis.cache_clear()
        redis = get_redis()
        try:
            redis.ping()
        except Exception as exc:
            print(f"Không kết nối được Redis {args.redis_url}: {exc}")
            return 2
        print(f"Redis thật: {args.redis_url}")
    else:
        redis = FakeRedis()
        print("Redis emulator (không có Redis thật trong môi trường này)")

        # Service gọi get_redis() (src.queue) — patch về emulator để pipeline chạy
        # trong tiến trình, không đụng Redis thật của dự án.
        import src.queue as queue_mod

        queue_mod.get_redis = lambda: redis

    # ---- DB local (SQLite in-memory) — KHÔNG đụng Neon ----
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from src.db import Base, models  # noqa: F401

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    # Worker dùng DB local thay vì SessionLocal thật (Neon)
    import logging

    import scripts.streaming_stt_worker as worker_mod

    worker_mod.SessionLocal = factory
    # Tắt log worker trong benchmark — nếu không log mỗi lần transcribe làm sai số đo
    logging.getLogger("streaming_stt_worker").setLevel(logging.WARNING)
    logging.getLogger("src.services.meeting_stream_service").setLevel(logging.WARNING)

    # ---- STT: mock (mặc định) hoặc thật (warm trước, đo RTF) ----
    rtf: dict | None = None
    if args.real_stt:
        print("Đang nạp STT thật để đo RTF (lần đầu có thể mất 1-2 phút)...")
        t0 = time.perf_counter()
        audio = np.zeros(int(SAMPLE_RATE * 5), dtype=np.float32)
        text = worker_mod.transcribe_window(audio, time_offset=0.0)
        print(f"  STT sẵn sàng sau {time.perf_counter() - t0:.1f}s, text={text[:40]!r}")
        rtf = measure_rtf(5.0)
        print(f"  RTF: {rtf['elapsed_s']}s / {rtf['window_s']}s audio = {rtf['rtf']}")
    else:
        print("STT mock (chỉ đo pipeline) — dùng --real-stt để đo RTF thật")

        def _mock_transcribe(pcm, time_offset=0.0):
            return "đây là transcript giả lập cho benchmark"

        worker_mod.transcribe_window = _mock_transcribe

    db = factory()
    scenarios = [args.scenario] if args.scenario != "all" else list(SCENARIOS)
    results = []
    for name in scenarios:
        print(f"\n=== Kịch bản {name}: {SCENARIOS[name]} ===")
        res = run_scenario(name, SCENARIOS[name], redis, db)
        results.append(res)
        print(f"  chunks: {res['chunks_accepted']}/{res['chunks_sent']} accepted · "
              f"ingest {res['ingest_chunk_per_s']} chunk/s · {res['latency_ms_per_chunk']} ms/chunk")
        print(f"  redis depth trước worker: {res['redis_depth_before_worker']} · "
              f"processed {res['processed']} · pending {res['pending_after']} · "
              f"dropped {res['dropped']} ({res['drop_rate_pct']}%)")
        print(f"  drain: {res['drain_s']}s (ok={res['drained_ok']})")

    if args.report:
        lines = [
            "# Báo Cáo Load Test — Online Meeting Streaming STT (Stage 14)",
            "",
            f"- Ngày chạy: {datetime.now(UTC).isoformat()}",
            f"- Redis: {'thật ' + args.redis_url if args.redis_url else 'emulator (sandbox — chạy lại với Redis thật để có số network thật)'}",
            f"- STT: {'thật (đo RTF)' if args.real_stt else 'mock (chỉ đo pipeline — chạy --real-stt để đo RTF)'}",
            "",
            "| Kịch bản | Chunk gửi | Accepted | Ingest (chunk/s) | Latency (ms/chunk) | Redis depth | Processed | Pending | Dropped | Drop % | Drain (s) |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for r in results:
            lines.append(
                f"| {r['scenario']} | {r['chunks_sent']} | {r['chunks_accepted']} | {r['ingest_chunk_per_s']} | "
                f"{r['latency_ms_per_chunk']} | {r['redis_depth_before_worker']} | {r['processed']} | "
                f"{r['pending_after']} | {r['dropped']} | {r['drop_rate_pct']}% | {r['drain_s']} |"
            )
        lines += ["", "## Kết luận", ""]
        all_ok = all(r["drop_rate_pct"] == 0 and r["drained_ok"] for r in results)
        lines.append(
            "- **Drop rate: 0%** — không rớt chunk nào, barrier drain sạch."
            if all_ok else "- **CÓ chunk rớt** — cần kiểm tra worker / tăng timeout drain."
        )
        lines.append("- RTF: " + (f"{rtf['rtf']} (thật)" if rtf else "chưa đo (cần --real-stt hoặc STT_BACKEND=modal)"))
        Path(args.report).write_text("\n".join(lines), encoding="utf-8")
        print(f"\nĐã ghi báo cáo: {args.report}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
