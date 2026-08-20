from src.evaluation.leader_metrics import (
    langfuse_summary,
    rag_semantic_metrics,
    structural_integrity_score,
)


def test_rag_semantic_metrics() -> None:
    result = rag_semantic_metrics(
        [
            {
                "claims": [
                    {"supported": True},
                    {"supported": False},
                    {"supported": True},
                ]
            }
        ]
    )

    assert result["faithfulness"] == 2 / 3
    assert result["unsupported_claim_rate"] == 1 / 3


def test_unlabeled_rag_claims_are_blocked() -> None:
    result = rag_semantic_metrics(
        [
            {
                "claims": [
                    {"supported": None},
                ]
            }
        ]
    )

    assert result["faithfulness"] is None
    assert result["unsupported_claim_rate"] is None


def test_structural_integrity_strict() -> None:
    assert (
        structural_integrity_score(
            {
                "one_to_one_mapping": 1.0,
                "segment_count_match": 1.0,
                "timestamp_integrity": 1.0,
            }
        )
        == 1.0
    )

    assert (
        structural_integrity_score(
            {
                "one_to_one_mapping": 1.0,
                "segment_count_match": 1.0,
                "timestamp_integrity": 0.0,
            }
        )
        == 0.0
    )


def test_langfuse_empty_is_blocked() -> None:
    result = langfuse_summary([])

    assert result["trace_count"] is None
    assert result["failed_traces"] is None
    assert result["p95_llm_latency_ms"] is None


def test_langfuse_summary() -> None:
    result = langfuse_summary(
        [
            {
                "status": "success",
                "llm_latency_ms": 100,
            },
            {
                "status": "failed",
                "llm_latency_ms": 200,
            },
            {
                "status": "success",
                "llm_latency_ms": 300,
            },
        ]
    )

    assert result["trace_count"] == 3
    assert result["failed_traces"] == 1
    assert result["p95_llm_latency_ms"] is not None
