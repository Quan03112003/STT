#!/usr/bin/env python3
"""Semantic-role map for the 148 technical terms, plus per-template slot constraints.

WHY
---
The number corpus failed the same way: a generator paired every template with every
value, producing grammatical Vietnamese that means nothing ("Dung lượng file ghi âm
khoảng ngày 11/9"). Here it yields "đừng để cpu tự sửa những đoạn nó không chắc" and
"Mình cần benchmark lead trên dữ liệu thật trước". The labels stay correct, but the
sentences are outside the distribution of real meeting speech the assessor must serve.

Roles are coarse on purpose. The constraint below only rejects pairings that are
flatly impossible, never merely unusual -- meeting speech is untidy and over-filtering
would strip the hard cases that make the corpus worth having.
"""
from __future__ import annotations

# SYSTEM   : a runnable thing with behaviour -- can act, be enabled, run standalone
# TOOL     : a named product/library/language -- can be adopted, compared, configured
# ARTIFACT : a file, data object or code unit -- can be inspected, kept, hardcoded
# ACTIVITY : a process or practice -- can be run, scheduled, reviewed
# METRIC   : a measurable quantity -- can be measured, compared, thresholded
# PERSON   : a human role
ROLES: dict[str, str] = {}


def _add(role: str, *terms: str) -> None:
    for t in terms:
        ROLES[t] = role


_add("PERSON", "Product Owner", "lead")

_add("METRIC", "accuracy", "precision", "recall", "latency", "throughput", "coverage",
     "confidence", "learning rate", "metric", "threshold", "timeout", "gradient",
     "baseline", "overfit", "concurrency")

_add("TOOL", "API", "CLI", "CPU", "CSS", "Docker", "FastAPI", "GPU", "Git", "GitHub",
     "HTML", "JSON", "JWT", "Java", "JavaScript", "Kafka", "Kaggle", "Kubernetes", "LLM",
     "LangChain", "LangGraph", "Langfuse", "LiveKit", "LoRA", "Modal", "MongoDB", "MySQL",
     "OAuth", "PostgreSQL", "Python", "QLoRA", "Qdrant", "RAG", "Redis", "SDK",
     "Spring Boot", "WebSocket", "YAML", "framework", "harness", "tool", "SDK")

_add("SYSTEM", "actor", "agent", "backend", "cache", "classifier", "data loader",
     "endpoint", "frontend", "guard", "microservice", "middleware", "monitoring",
     "optimizer", "orchestration", "pipeline", "production", "queue", "reranking",
     "retrieval", "retry", "fallback", "rollback", "staging", "subagent", "subagents",
     "vector database", "webhook", "worker", "workflow", "render", "logging", "caching",
     "inference", "embedding", "deployment", "observability", "security",
     "authentication", "authorization", "async", "support")

_add("ARTIFACT", "agent.md", "batch", "branch", "checkpoint", "code", "codebase",
     "commit", "context", "context window", "dataset", "folder", "format", "input",
     "output", "prompt", "pull request", "repo", "repository", "schema", "section",
     "token", "trace", "reference", "config", "task", "hashtag")

_add("ACTIVITY", "benchmark", "code review", "coding", "define", "deploy", "design",
     "evaluation", "fine-tune", "integration test", "logistic regression", "manual test",
     "merge", "mutation testing", "stress test", "test case", "thinking", "training",
     "unit test", "validation", "question", "Q&A", "QA/QC", "aware", "mute",
     "under the hood")

# Per-template allowed roles. Key = normalised gold template with the term as "{t}".
# Templates absent from this map accept everything.
TEMPLATE_ROLES: dict[str, set[str]] = {
    # requires agency -- only something that runs can "sửa" on its own
    "đừng để {t} tự sửa những đoạn nó không chắc": {"SYSTEM", "TOOL"},
    # requires a toggleable feature
    "trong production mình chỉ bật {t} khi guard pass": {"SYSTEM", "ARTIFACT", "TOOL"},
    # requires something separable from the pipeline
    "mình muốn tách riêng {t} để tránh ảnh hưởng pipeline":
        {"SYSTEM", "ACTIVITY", "ARTIFACT", "TOOL"},
    # you benchmark a system or an activity, not a person or a file
    "mình cần benchmark {t} trên dữ liệu thật trước": {"SYSTEM", "TOOL", "ACTIVITY", "METRIC"},
    # you measure a metric
    "anh muốn mọi người đo {t} bằng dữ liệu dev trước": {"METRIC", "SYSTEM", "ACTIVITY", "TOOL"},
    # you hardcode a value or an artifact
    "đừng hardcode phần {t} nếu chưa có bằng chứng": {"ARTIFACT", "METRIC", "SYSTEM", "TOOL"},
    # requires something that can run standalone
    "ở bước tiếp theo cho {t} chạy độc lập để dễ đo": {"SYSTEM", "TOOL", "ACTIVITY"},
    # requires a swappable choice
    "nếu đổi sang {t} thì latency có thể khác khá nhiều": {"TOOL", "SYSTEM", "ARTIFACT"},
    # requires something configurable
    "có thể vấn đề nằm ở cách mình cấu hình {t}": {"SYSTEM", "TOOL", "ARTIFACT", "ACTIVITY", "METRIC"},
    "đầu tiên hãy xác nhận {t} đang dùng đúng config": {"SYSTEM", "TOOL", "ARTIFACT", "ACTIVITY", "METRIC"},
    "cái lỗi này xuất hiện sau khi đổi cấu hình {t}": {"SYSTEM", "TOOL", "ARTIFACT", "ACTIVITY", "METRIC"},
    # requires something that can fail at runtime
    "nếu {t} fail thì phải fallback về trạng thái an toàn": {"SYSTEM", "TOOL", "ACTIVITY", "ARTIFACT"},
    "nếu {t} chưa ổn thì chưa nên deploy": {"SYSTEM", "TOOL", "ACTIVITY", "METRIC"},
    # requires something with runtime behaviour to preserve
    "cái {t} này cần giữ nguyên hành vi production": {"SYSTEM", "TOOL", "ARTIFACT", "METRIC"},
    # requires something used to process a flow
    "ở phần này mình sẽ dùng {t} để xử lý luồng chính": {"SYSTEM", "TOOL"},
    # requires something versionable
    "mình sẽ giữ bản cũ của {t} để rollback nếu cần": {"ARTIFACT", "SYSTEM", "TOOL"},
    # requires something loggable
    "đoạn này cần log rõ {t} để sau còn trace được": {"SYSTEM", "TOOL", "ARTIFACT", "ACTIVITY", "METRIC"},
}


def role_of(term: str) -> str | None:
    return ROLES.get(term)


def compatible(template: str, term: str) -> bool | None:
    """True/False when the template is constrained; None when it accepts anything."""
    allowed = TEMPLATE_ROLES.get(template)
    if allowed is None:
        return None
    r = role_of(term)
    if r is None:
        return None
    return r in allowed
