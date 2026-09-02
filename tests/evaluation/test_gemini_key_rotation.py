import json

import pytest

from src.evaluation.ragas_gemini import GeminiKeyPool, judge_rag_case_safe


def pool_for(source: dict[str, str]) -> tuple[GeminiKeyPool, dict[str, str]]:
    target: dict[str, str] = {}
    return GeminiKeyPool.from_environment(source, target_environ=target), target


async def run_with_pool(
    pool: GeminiKeyPool,
    factory,
    *,
    completed_metrics: dict[str, float] | None = None,
    events: list[dict] | None = None,
    checkpoints: list[tuple[str, float]] | None = None,
    max_attempts: int = 3,
    sleep=None,
):
    kwargs = {}
    if sleep is not None:
        kwargs["sleep"] = sleep
    return await judge_rag_case_safe(
        question="q",
        answer="a",
        contexts=["c"],
        reference="r",
        enabled=True,
        key_pool=pool,
        judge_factory=factory,
        completed_metrics=completed_metrics,
        event_callback=events.append if events is not None else None,
        checkpoint_callback=(
            (lambda metric, value, _all: checkpoints.append((metric, value)))
            if checkpoints is not None
            else None
        ),
        case_id="gold_test",
        variant="production_rewriter",
        max_attempts=max_attempts,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_key_one_success() -> None:
    pool, target = pool_for({"GEMINI_API_KEY_1": "fake-key-one"})
    calls: list[str] = []

    def factory(key: str):
        async def judge(*, metric_name: str, **_kwargs):
            calls.append(metric_name)
            return 1.0

        return judge

    result = await run_with_pool(pool, factory)
    assert result["status"] == "ok"
    assert calls == ["faithfulness", "answer_accuracy"]
    assert pool.used_count == 1
    assert target["GOOGLE_API_KEY"] == "fake-key-one"
    assert target["GEMINI_API_KEY"] == "fake-key-one"


@pytest.mark.asyncio
async def test_quota_on_key_one_rotates_to_key_two() -> None:
    pool, _ = pool_for(
        {"GEMINI_API_KEY_1": "fake-key-one", "GEMINI_API_KEY_2": "fake-key-two"}
    )

    def factory(key: str):
        async def judge(**_kwargs):
            if key == "fake-key-one":
                raise RuntimeError("429 RESOURCE_EXHAUSTED daily quota exceeded")
            return 0.9

        return judge

    result = await run_with_pool(pool, factory)
    assert result["status"] == "ok"
    assert pool.used_count == 2
    assert pool.exhausted_count == 1


@pytest.mark.asyncio
async def test_invalid_key_one_rotates_to_key_two() -> None:
    pool, _ = pool_for(
        {"GEMINI_API_KEY_1": "fake-key-one", "GEMINI_API_KEY_2": "fake-key-two"}
    )

    def factory(key: str):
        async def judge(**_kwargs):
            if key == "fake-key-one":
                raise RuntimeError("API_KEY_INVALID: invalid API key")
            return 0.8

        return judge

    result = await run_with_pool(pool, factory)
    assert result["status"] == "ok"
    assert pool.invalid_count == 1
    assert pool.used_count == 2


@pytest.mark.asyncio
async def test_transient_timeout_retries_same_key() -> None:
    pool, _ = pool_for({"GEMINI_API_KEY_1": "fake-key-one"})
    calls = 0
    factories = 0
    delays: list[float] = []

    def factory(_key: str):
        nonlocal factories
        factories += 1

        async def judge(**_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TimeoutError("temporary timeout")
            return 0.7

        return judge

    async def sleep(delay: float) -> None:
        delays.append(delay)

    result = await run_with_pool(pool, factory, sleep=sleep)
    assert result["status"] == "ok"
    assert pool.used_count == 1
    assert pool.exhausted_count == 0
    assert factories == 1
    assert delays == [1.0]


@pytest.mark.asyncio
async def test_all_keys_exhausted_is_resumable_blocker() -> None:
    pool, _ = pool_for(
        {"GEMINI_API_KEY_1": "fake-key-one", "GEMINI_API_KEY_2": "fake-key-two"}
    )

    def factory(_key: str):
        async def judge(**_kwargs):
            raise RuntimeError("HTTP 429 quota exceeded")

        return judge

    result = await run_with_pool(pool, factory)
    assert result["status"] == "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"
    assert result["failed_metric"] == "faithfulness"
    assert result["key_pool"]["exhausted_count"] == 2
    assert result["error"] == "All configured Gemini credentials are exhausted or invalid"


@pytest.mark.asyncio
async def test_successful_metric_checkpoint_is_not_rerun_after_rotation() -> None:
    pool, _ = pool_for(
        {"GEMINI_API_KEY_1": "fake-key-one", "GEMINI_API_KEY_2": "fake-key-two"}
    )
    calls: list[tuple[str, str]] = []
    checkpoints: list[tuple[str, float]] = []

    def factory(key: str):
        async def judge(*, metric_name: str, **_kwargs):
            calls.append((key, metric_name))
            if key == "fake-key-one" and metric_name == "answer_accuracy":
                raise RuntimeError("429 quota exceeded")
            return 0.6

        return judge

    result = await run_with_pool(pool, factory, checkpoints=checkpoints)
    assert result["status"] == "ok"
    assert calls == [
        ("fake-key-one", "faithfulness"),
        ("fake-key-one", "answer_accuracy"),
        ("fake-key-two", "answer_accuracy"),
    ]
    assert checkpoints == [
        ("ragas_faithfulness", 0.6),
        ("ragas_answer_accuracy", 0.6),
    ]


def test_new_key_is_discovered_by_fresh_pool_on_later_resume() -> None:
    environment = {"GEMINI_API_KEY_1": "fake-key-one"}
    first, _ = pool_for(environment)
    environment["GEMINI_API_KEY_2"] = "fake-key-two"
    resumed, _ = pool_for(environment)
    assert first.total_keys == 1
    assert resumed.total_keys == 2


def test_duplicate_keys_are_deduplicated_in_preferred_order() -> None:
    pool, _ = pool_for(
        {
            "GEMINI_API_KEY_2": "fake-key-two",
            "GEMINI_API_KEY_1": "fake-key-one",
            "GEMINI_API_KEY": "fake-key-one",
            "GOOGLE_API_KEY": "fake-key-two",
        }
    )
    assert pool.total_keys == 2
    assert pool.active_slot == 1


@pytest.mark.asyncio
async def test_run_events_never_contain_secret_values() -> None:
    secrets = ("fake-key-one", "fake-key-two")
    pool, _ = pool_for(
        {"GEMINI_API_KEY_1": secrets[0], "GEMINI_API_KEY_2": secrets[1]}
    )
    events: list[dict] = []

    def factory(key: str):
        async def judge(**_kwargs):
            if key == secrets[0]:
                raise RuntimeError(f"429 quota exceeded for api_key={key}")
            return 1.0

        return judge

    result = await run_with_pool(pool, factory, events=events)
    serialized = json.dumps({"events": events, "result": result})
    assert all(secret not in serialized for secret in secrets)
    assert [event["event"] for event in events[:4]] == [
        "gemini_key_activated",
        "gemini_key_quota_exhausted",
        "gemini_key_rotated",
        "gemini_key_activated",
    ]


@pytest.mark.asyncio
async def test_judge_client_is_recreated_after_rotation() -> None:
    pool, _ = pool_for(
        {"GEMINI_API_KEY_1": "fake-key-one", "GEMINI_API_KEY_2": "fake-key-two"}
    )
    constructed_for: list[str] = []

    def factory(key: str):
        constructed_for.append(key)

        async def judge(**_kwargs):
            if key == "fake-key-one":
                raise RuntimeError("RESOURCE_EXHAUSTED")
            return 1.0

        return judge

    result = await run_with_pool(pool, factory)
    assert result["status"] == "ok"
    assert constructed_for == ["fake-key-one", "fake-key-two"]
