"""Ragas LLM-as-Judge adapter using Gemini, loaded only for online evaluation."""

from __future__ import annotations

import os
from typing import Any


def _score_value(result: Any) -> float:
    value = getattr(result, "value", result)
    return float(value)


async def judge_rag_case(
    *, question: str, answer: str, contexts: list[str], reference: str
) -> dict[str, float]:
    """Score one RAG case with the current Ragas collections API and Gemini."""

    if not os.getenv("GOOGLE_API_KEY"):
        raise RuntimeError("GOOGLE_API_KEY is required for the Gemini judge")
    try:
        import google.generativeai as genai
        from ragas.llms import llm_factory
        from ragas.metrics.collections import AnswerAccuracy, Faithfulness
    except ImportError as exc:
        raise RuntimeError("Install ragas and google-generativeai before running the judge") from exc

    model_name = os.getenv("EVALUATION_GEMINI_MODEL", "gemini-2.0-flash")
    genai.configure(api_key=os.environ["GOOGLE_API_KEY"])
    client = genai.GenerativeModel(model_name)
    llm = llm_factory(model_name, provider="google", client=client)
    faithfulness = Faithfulness(llm=llm)
    answer_accuracy = AnswerAccuracy(llm=llm)
    faithfulness_result = await faithfulness.ascore(response=answer, retrieved_contexts=contexts)
    accuracy_result = await answer_accuracy.ascore(
        user_input=question,
        response=answer,
        reference=reference,
    )
    return {
        "ragas_faithfulness": _score_value(faithfulness_result),
        "ragas_answer_accuracy": _score_value(accuracy_result),
    }
