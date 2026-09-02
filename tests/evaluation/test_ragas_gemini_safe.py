import pytest

from src.evaluation.ragas_gemini import judge_rag_case_safe


@pytest.mark.asyncio
async def test_ragas_is_disabled_by_default_without_calling_judge() -> None:
    called = False

    async def judge(**_kwargs):
        nonlocal called
        called = True
        return {}

    result = await judge_rag_case_safe(
        question="q", answer="a", contexts=["c"], reference="r", judge=judge
    )
    assert result["status"] == "skipped"
    assert result["reason"] == "ragas_disabled"
    assert called is False


@pytest.mark.asyncio
async def test_transient_ragas_error_retries_same_judge() -> None:
    attempts = 0
    delays: list[float] = []

    async def judge(**_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError("temporary timeout")
        return {"ragas_faithfulness": 1.0, "ragas_answer_accuracy": 0.75}

    async def sleep(delay: float) -> None:
        delays.append(delay)

    result = await judge_rag_case_safe(
        question="q",
        answer="a",
        contexts=["c"],
        reference="r",
        enabled=True,
        max_attempts=3,
        base_delay_seconds=0.25,
        judge=judge,
        sleep=sleep,
    )
    assert result["status"] == "ok"
    assert result["attempts"] == 3
    assert delays == [0.25]


@pytest.mark.asyncio
async def test_failed_judge_is_captured_not_raised() -> None:
    async def judge(**_kwargs):
        raise ValueError("bad judge payload")

    result = await judge_rag_case_safe(
        question="q",
        answer="a",
        contexts=["c"],
        reference="r",
        enabled=True,
        judge=judge,
    )
    assert result["status"] == "error"
    assert result["attempts"] == 1
    assert "bad judge payload" in result["error"]


@pytest.mark.asyncio
async def test_quota_blocker_preserves_completed_metric_for_resume() -> None:
    calls: list[str] = []

    async def judge(*, metric_name: str, **_kwargs):
        calls.append(metric_name)
        if metric_name == "answer_accuracy":
            raise RuntimeError("429 RESOURCE_EXHAUSTED quota exceeded")
        return 0.8

    result = await judge_rag_case_safe(
        question="q",
        answer="a",
        contexts=["c"],
        reference="r",
        enabled=True,
        max_attempts=1,
        judge=judge,
    )
    assert result["status"] == "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"
    assert result["failed_metric"] == "answer_accuracy"
    assert result["metrics"] == {"ragas_faithfulness": 0.8}
    assert calls == ["faithfulness", "answer_accuracy"]

    calls.clear()

    async def resumed_judge(*, metric_name: str, **_kwargs):
        calls.append(metric_name)
        return 0.7

    resumed = await judge_rag_case_safe(
        question="q",
        answer="a",
        contexts=["c"],
        reference="r",
        enabled=True,
        judge=resumed_judge,
        completed_metrics=result["metrics"],
    )
    assert resumed["status"] == "ok"
    assert resumed["metrics"] == {
        "ragas_faithfulness": 0.8,
        "ragas_answer_accuracy": 0.7,
    }
    assert resumed["resumed_after_quota_or_key_rotation"] is True
    assert calls == ["answer_accuracy"]


@pytest.mark.asyncio
async def test_paused_quota_mode_makes_no_judge_call() -> None:
    called = False

    async def judge(**_kwargs):
        nonlocal called
        called = True
        return 1.0

    result = await judge_rag_case_safe(
        question="q",
        answer="a",
        contexts=["c"],
        reference="r",
        enabled=True,
        judge=judge,
        quota_calls_paused=True,
    )
    assert result["status"] == "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"
    assert result["reason"] == "judge_calls_paused_after_quota_exhaustion"
    assert called is False
