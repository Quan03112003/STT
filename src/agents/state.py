from __future__ import annotations

from typing import TypedDict


class AgentState(TypedDict, total=False):
    """State schema cho LangGraph agent.

    Mỗi node đọc và ghi vào state này.
    total=False cho phép tất cả fields là optional.
    """

    query: str
    rewritten: str
    history: str
    context: str
    analysis: str
    response: str
    error: str
    metadata: dict

    # Voice-to-text pipeline
    audio_path: str
    transcript: str  # transcript đã được LLM sửa lỗi ASR/phương ngữ
    raw_transcript: str  # transcript gốc từ Whisper
    language: str
    duration: float
    summary: str
    main_points: list[str]
    action_items: list[dict]
    keywords: list[str]
