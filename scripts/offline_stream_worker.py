r"""Consumer Redis Streams cho Plan B offline meeting.

Chạy riêng: .\.venv\Scripts\python.exe scripts\offline_stream_worker.py
Không dùng RQ cho từng PCM chunk.
"""
from __future__ import annotations

import signal
import sys
import time
import uuid
from pathlib import Path

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.queue import get_queue, get_redis  # noqa: E402
from src.services.offline_stream_processor import (  # noqa: E402
    buffer_pcm_message,
    finalize_meeting,
    flush_buffered_pcm,
    recover_offline_meeting,
)

GROUP = "offline-stt-dia"
CONSUMER = f"offline-worker-{uuid.uuid4().hex[:8]}"
LEADER_GENERATION_KEY = f"{GROUP}:leader-generation"
LEADER_KEY = f"{GROUP}:active-worker"
PENDING_CLAIM_IDLE_MS = 60_000
RUNNING = True
LEADER_TOKEN: str | None = None


def claim_exclusive_leadership(redis) -> str:
    """Atomically make this process the only active consumer; newest worker wins."""
    generation = int(
        redis.eval(
            """
            local generation = redis.call('INCR', KEYS[1])
            local token = tostring(generation) .. ':' .. ARGV[1]
            redis.call('SET', KEYS[2], token)
            return generation
            """,
            2,
            LEADER_GENERATION_KEY,
            LEADER_KEY,
            CONSUMER,
        )
    )
    return f"{generation}:{CONSUMER}"


def is_active_leader(redis) -> bool:
    if LEADER_TOKEN is None:
        return False
    current = redis.get(LEADER_KEY)
    if isinstance(current, bytes):
        current = current.decode()
    return current == LEADER_TOKEN


def retire_stale_consumers(redis) -> int:
    """Remove idle registrations only; pending PCM remains recoverable."""
    removed = 0
    for key in redis.scan_iter(match="offline-meeting:*"):
        if redis.type(key) != b"stream":
            continue
        try:
            consumers = redis.xinfo_consumers(key, GROUP)
        except Exception as exc:
            if "NOGROUP" in str(exc):
                continue
            raise
        for item in consumers:
            name = item["name"]
            decoded = name.decode() if isinstance(name, bytes) else str(name)
            if decoded == CONSUMER or int(item.get("pending", 0)) > 0:
                continue
            redis.xgroup_delconsumer(key, GROUP, name)
            removed += 1
    return removed


def stop(*_args):
    global RUNNING
    RUNNING = False


def main() -> None:
    redis = get_redis()
    # Các meeting mới được discover bởi key scan; nhóm consumer đảm bảo replay pending sau restart.
    print(f"Offline stream worker ready · group={GROUP} · consumer={CONSUMER}")
    while RUNNING:
        if not is_active_leader(redis):
            print(f"Worker cũ tự dừng · consumer={CONSUMER} · leader mới đã tiếp quản")
            return
        found = False
        try:
            stream_keys = [
                key
                for key in redis.scan_iter(match="offline-meeting:*")
                if redis.type(key) == b"stream"
            ]
            stream_keys.sort(
                key=lambda key: 0
                if int(redis.hget(f"{key.decode()}:state", "last_received_sequence") or -1)
                > int(redis.hget(f"{key.decode()}:state", "last_processed_sequence") or -1)
                else 1
            )
        except (RedisTimeoutError, RedisConnectionError):
            time.sleep(0.25)
            continue
        for key in stream_keys:
            if not is_active_leader(redis):
                return
            try:
                redis.xgroup_create(key, GROUP, id="0", mkstream=True)
            except Exception as exc:
                if "BUSYGROUP" not in str(exc):
                    raise
            claimed = redis.xautoclaim(
                key,
                GROUP,
                CONSUMER,
                min_idle_time=PENDING_CLAIM_IDLE_MS,
                start_id="0-0",
                count=1,
            )
            pending_entries = claimed[1] if len(claimed) > 1 else []
            try:
                messages = [(key, pending_entries)] if pending_entries else redis.xreadgroup(
                    GROUP, CONSUMER, {key: ">"}, count=1
                )
            except (RedisTimeoutError, RedisConnectionError):
                # Redis/Docker có thể ngắt một socket đang BLOCK dù server vẫn sống.
                # Đây là trạng thái tạm thời: vòng kế tiếp tạo connection mới và đọc tiếp,
                # không được để toàn bộ live transcript chết im lặng.
                time.sleep(0.1)
                continue
            for stream, entries in messages:
                found = True
                for message_id, fields in entries:
                    if not is_active_leader(redis):
                        return
                    kind = (fields.get(b"kind") or fields.get("kind") or b"").decode()
                    stream_name = stream.decode() if isinstance(stream, bytes) else stream
                    meeting_id = uuid.UUID(stream_name.removeprefix("offline-meeting:"))
                    try:
                        if kind == "end":
                            final_raw = fields.get(b"final_sequence") or fields.get("final_sequence")
                            state_key = f"{stream_name}:state"
                            if redis.hget(state_key, "streaming_failed") == b"1":
                                get_queue().enqueue(
                                    recover_offline_meeting,
                                    meeting_id,
                                    job_id=f"offline-recovery-{meeting_id}",
                                )
                            else:
                                flush_buffered_pcm(meeting_id, force=True)
                                finalize_meeting(meeting_id, int(final_raw))
                        elif kind == "pcm":
                            buffer_pcm_message(meeting_id, fields)
                        redis.xack(stream, GROUP, message_id)
                    except Exception as exc:
                        # Không ACK: message ở pending và được recovery sau restart/retry.
                        redis.hset(
                            f"{stream_name}:state",
                            mapping={"last_error": str(exc)[:500]},
                        )
                        failures = redis.hincrby(
                            f"{stream_name}:failures", message_id, 1
                        )
                        if failures >= 3:
                            redis.hset(
                                f"{stream_name}:state",
                                mapping={"streaming_failed": "1"},
                            )
                            if kind == "end":
                                get_queue().enqueue(
                                    recover_offline_meeting,
                                    meeting_id,
                                    job_id=f"offline-recovery-{meeting_id}",
                                )
                            redis.xack(stream, GROUP, message_id)
                        print(f"Offline stream error · meeting={meeting_id} · {exc}")
                        time.sleep(1)
        if not found:
            time.sleep(0.05)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    while RUNNING and LEADER_TOKEN is None:
        try:
            redis = get_redis()
            LEADER_TOKEN = claim_exclusive_leadership(redis)
            retired = retire_stale_consumers(redis)
            print(
                f"Exclusive worker acquired · token={LEADER_TOKEN} · "
                f"stale consumers removed={retired}"
            )
        except (RedisTimeoutError, RedisConnectionError) as exc:
            print(f"Chờ Redis để giành quyền exclusive worker · {exc}")
            time.sleep(0.5)
    while RUNNING:
        try:
            main()
            break
        except (RedisTimeoutError, RedisConnectionError) as exc:
            if RUNNING:
                print(f"Redis tạm ngắt · worker tự kết nối lại · {exc}")
                time.sleep(0.5)
