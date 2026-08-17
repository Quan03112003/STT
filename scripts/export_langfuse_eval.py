"""Export Langfuse observations thành artifact evaluation."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langfuse import get_client


PROJECT_ROOT = Path(__file__).resolve().parents[1]

load_dotenv(
    PROJECT_ROOT / ".env",
    override=False,
)


def _iso(value: Any) -> str | None:
    if value is None:
        return None

    if isinstance(value, datetime):
        return value.isoformat()

    return str(value)


def _get_value(item: Any, *names: str) -> Any:
    """
    Đọc field từ object SDK hoặc dict.

    Hỗ trợ cả snake_case và camelCase vì response
    có thể khác nhau tùy version SDK/model.
    """
    for name in names:
        if isinstance(item, dict):
            if name in item:
                return item[name]
        else:
            value = getattr(item, name, None)
            if value is not None:
                return value

    return None


def _duration_ms(item: Any) -> float | None:
    start = _get_value(
        item,
        "start_time",
        "startTime",
    )

    end = _get_value(
        item,
        "end_time",
        "endTime",
    )

    if start is None or end is None:
        return None

    # SDK có thể trả datetime.
    if isinstance(start, datetime) and isinstance(end, datetime):
        return (
            end - start
        ).total_seconds() * 1000

    # Hoặc ISO string.
    try:
        start_dt = datetime.fromisoformat(
            str(start).replace(
                "Z",
                "+00:00",
            )
        )

        end_dt = datetime.fromisoformat(
            str(end).replace(
                "Z",
                "+00:00",
            )
        )

        return (
            end_dt - start_dt
        ).total_seconds() * 1000

    except Exception:
        return None


def _get_cursor(response: Any) -> str | None:
    """
    Observations API v2 trả:
        meta.cursor

    Không dùng page/total_pages.
    """
    meta = getattr(
        response,
        "meta",
        None,
    )

    if meta is None and isinstance(
        response,
        dict,
    ):
        meta = response.get(
            "meta"
        )

    if meta is None:
        return None

    if isinstance(meta, dict):
        cursor = meta.get(
            "cursor"
        )
    else:
        cursor = getattr(
            meta,
            "cursor",
            None,
        )

    return (
        str(cursor)
        if cursor
        else None
    )


def _get_data(
    response: Any,
) -> list[Any]:
    if isinstance(
        response,
        dict,
    ):
        data = response.get(
            "data",
            [],
        )
    else:
        data = getattr(
            response,
            "data",
            [],
        )

    return list(
        data or []
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--hours",
        type=int,
        default=24,
        help=(
            "Lấy observations trong "
            "N giờ gần nhất."
        ),
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "eval/results/"
            "langfuse_traces.json"
        ),
    )

    args = parser.parse_args()

    # ========================================================
    # VALIDATE CONFIG
    # ========================================================

    public_key = (
        os.getenv(
            "LANGFUSE_PUBLIC_KEY",
            "",
        ).strip()
    )

    secret_key = (
        os.getenv(
            "LANGFUSE_SECRET_KEY",
            "",
        ).strip()
    )

    if not public_key:
        raise RuntimeError(
            "Thiếu LANGFUSE_PUBLIC_KEY"
        )

    if not secret_key:
        raise RuntimeError(
            "Thiếu LANGFUSE_SECRET_KEY"
        )

    langfuse = get_client()

    # ========================================================
    # TIME WINDOW
    # ========================================================

    to_ts = datetime.now(
        timezone.utc
    )

    from_ts = (
        to_ts
        - timedelta(
            hours=args.hours
        )
    )

    # ========================================================
    # FETCH OBSERVATIONS
    #
    # Langfuse SDK v4:
    #     langfuse.api.observations
    #
    # Observations API v2:
    #     cursor pagination
    # ========================================================

    observations: list[Any] = []

    cursor: str | None = None

    request_count = 0

    while True:
        kwargs: dict[str, Any] = {
            "from_start_time": (
                from_ts
            ),
            "to_start_time": (
                to_ts
            ),
            "limit": 100,
            "fields": (
                "core,basic,usage"
            ),
        }

        if cursor:
            kwargs[
                "cursor"
            ] = cursor

        response = (
            langfuse
            .api
            .observations
            .get_many(
                **kwargs
            )
        )

        request_count += 1

        data = _get_data(
            response
        )

        observations.extend(
            data
        )

        cursor = _get_cursor(
            response
        )

        print(
            "[Langfuse] "
            f"request={request_count} "
            f"received={len(data)} "
            f"total={len(observations)} "
            f"has_cursor={bool(cursor)}"
        )

        if not cursor:
            break

    # ========================================================
    # GROUP OBSERVATIONS BY TRACE
    # ========================================================

    traces_by_id: dict[
        str,
        dict[str, Any],
    ] = {}

    generation_count = 0

    for obs in observations:
        trace_id = _get_value(
            obs,
            "trace_id",
            "traceId",
        )

        observation_id = (
            _get_value(
                obs,
                "id",
            )
        )

        if not trace_id:
            # Không dùng observation id làm trace id
            # nếu API không trả traceId.
            continue

        trace_id = str(
            trace_id
        )

        row = (
            traces_by_id
            .setdefault(
                trace_id,
                {
                    "id": trace_id,
                    "status": (
                        "success"
                    ),
                    "llm_latency_ms": (
                        None
                    ),
                    "llm_latencies_ms": (
                        []
                    ),
                    "observations": [],
                },
            )
        )

        obs_type = str(
            _get_value(
                obs,
                "type",
            )
            or ""
        ).upper()

        level = str(
            _get_value(
                obs,
                "level",
            )
            or ""
        ).upper()

        status_message = str(
            _get_value(
                obs,
                "status_message",
                "statusMessage",
            )
            or ""
        )

        # ERROR/FATAL mới tính failed.
        #
        # Không coi mọi status_message
        # là lỗi vì message warning/info
        # vẫn có thể tồn tại.
        if level in {
            "ERROR",
            "FATAL",
        }:
            row[
                "status"
            ] = "failed"

        duration = (
            _duration_ms(
                obs
            )
        )

        if (
            obs_type
            == "GENERATION"
            and duration
            is not None
        ):
            generation_count += 1

            row[
                "llm_latencies_ms"
            ].append(
                duration
            )

        row[
            "observations"
        ].append(
            {
                "id": (
                    str(
                        observation_id
                    )
                    if observation_id
                    else None
                ),
                "name": _get_value(
                    obs,
                    "name",
                ),
                "type": obs_type,
                "start_time": _iso(
                    _get_value(
                        obs,
                        "start_time",
                        "startTime",
                    )
                ),
                "end_time": _iso(
                    _get_value(
                        obs,
                        "end_time",
                        "endTime",
                    )
                ),
                "duration_ms": (
                    duration
                ),
                "level": level,
                "status_message": (
                    status_message
                    or None
                ),
                "model": _get_value(
                    obs,
                    "model",
                ),
            }
        )

    # ========================================================
    # TRACE LATENCY
    #
    # Report hiện tại cần một llm_latency_ms / trace.
    # Dùng MAX generation latency trong trace.
    #
    # Sau đó leader_metrics.py tính p95
    # trên các trace latency này.
    # ========================================================

    for row in (
        traces_by_id.values()
    ):
        latencies = row.pop(
            "llm_latencies_ms",
            [],
        )

        if latencies:
            row[
                "llm_latency_ms"
            ] = max(
                latencies
            )

    traces = list(
        traces_by_id.values()
    )

    traces.sort(
        key=lambda row: row["id"]
    )

    # ========================================================
    # WRITE ARTIFACT
    # ========================================================

    args.output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    artifact = {
        "exported_at": (
            datetime.now(
                timezone.utc
            ).isoformat()
        ),
        "source": "langfuse",
        "environment": os.getenv(
            "LANGFUSE_TRACING_ENVIRONMENT",
            "default",
        ),
        "window": {
            "hours": args.hours,
            "from": (
                from_ts.isoformat()
            ),
            "to": (
                to_ts.isoformat()
            ),
        },
        "observation_count": (
            len(
                observations
            )
        ),
        "generation_count": (
            generation_count
        ),
        "trace_count": (
            len(
                traces
            )
        ),
        "traces": traces,
    }

    args.output.write_text(
        json.dumps(
            artifact,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # ========================================================
    # SUMMARY
    # ========================================================

    failed_count = sum(
        1
        for trace in traces
        if trace.get(
            "status"
        )
        == "failed"
    )

    traces_with_latency = sum(
        1
        for trace in traces
        if isinstance(
            trace.get(
                "llm_latency_ms"
            ),
            (int, float),
        )
    )

    print()
    print(
        "=" * 60
    )

    print(
        f"Observations       : "
        f"{len(observations)}"
    )

    print(
        f"Generations        : "
        f"{generation_count}"
    )

    print(
        f"Traces             : "
        f"{len(traces)}"
    )

    print(
        f"Failed traces      : "
        f"{failed_count}"
    )

    print(
        "Traces with latency: "
        f"{traces_with_latency}"
    )

    print(
        f"Saved              : "
        f"{args.output}"
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(
        main()
    )