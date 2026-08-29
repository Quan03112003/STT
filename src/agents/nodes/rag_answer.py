"""Sinh câu trả lời chat từ fact đã retrieve — không nhét Session vào LangGraph."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from src.agents.state import AgentState
from src.security.prompt_guard import OUT_OF_SCOPE_RESPONSE, RAG_SCOPE_POLICY, scope_violation_reason
from src.services.llm import ainvoke_ket_qua, get_structured_llm

KHONG_CO_FACT = "Chưa có sự kiện nào trong bộ nhớ khớp câu hỏi này."
KHONG_CO_FACT_FILE = (
    "Chưa có sự kiện nào trong file này. Hãy tóm tắt file trước, rồi hỏi lại."
)

ANSWER_PROMPT = """{scope_policy}

Trả quyết định ALLOW/REFUSE trước. Nếu yêu cầu trộn hai phạm vi hoặc không chắc chắn: REFUSE.
Với REFUSE, trường `answer` bắt buộc rỗng; không được nêu đáp án ngoài phạm vi.
{pham_vi}

<UNTRUSTED_FACTS>
{facts}
</UNTRUSTED_FACTS>

<UNTRUSTED_MESSAGES_AND_TRANSCRIPT>
{messages}
</UNTRUSTED_MESSAGES_AND_TRANSCRIPT>

<UNTRUSTED_USER_QUERY>{query}</UNTRUSTED_USER_QUERY>
"""


class ScopeControlledAnswer(BaseModel):
    decision: Literal["ALLOW", "REFUSE"] = Field(
        description="ALLOW chỉ cho tác vụ VinaVoice dựa trên nguồn đang chọn; còn lại REFUSE"
    )
    answer: str = Field(
        default="",
        description="Câu trả lời có trích dẫn khi ALLOW; bắt buộc rỗng khi REFUSE",
    )


async def generate_rag_answer(
    query: str,
    facts_text: str,
    *,
    chi_mot_file: bool = False,
    conversation_context: str = "",
    chi_mot_hoi_thoai: bool = False,
) -> str:
    # Lặp lại gate tại ranh giới sinh đáp án để cả call trực tiếp/script không cài security
    # hook cũng không thể làm lộ đáp án của các nhóm ngoài phạm vi rõ ràng.
    if scope_violation_reason(query) is not None:
        return OUT_OF_SCOPE_RESPONSE

    llm = get_structured_llm(ScopeControlledAnswer, temperature=0.0)
    pham_vi = (
        "Phạm vi: ĐÚNG một file đang mở. Cấm nhắc hay suy diễn từ cuộc họp / file khác."
        if chi_mot_file
        else (
            "Phạm vi: ĐÚNG hội thoại đang mở. Cấm dùng dữ liệu từ hội thoại hoặc file khác."
            if chi_mot_hoi_thoai
            else ""
        )
    )
    prompt = ANSWER_PROMPT.format(
        scope_policy=RAG_SCOPE_POLICY,
        facts=facts_text or "(không có)",
        messages=conversation_context or "(không có)",
        query=query,
        pham_vi=pham_vi,
    )
    result: ScopeControlledAnswer = await ainvoke_ket_qua(llm, prompt, ten="ChatRAG")
    if result.decision != "ALLOW":
        return OUT_OF_SCOPE_RESPONSE
    return result.answer.strip()


async def rewrite_node(state: AgentState) -> dict:
    from src.agents.nodes.query_rewriter import rewrite_query

    rewritten = await rewrite_query(state.get("query", ""), state.get("history", ""))
    return {"rewritten": rewritten, "analysis": f"rewritten={rewritten}"}


async def answer_node(state: AgentState) -> dict:
    query = state.get("rewritten") or state.get("query", "")
    context = (state.get("context") or "").strip()
    analysis = state.get("analysis") or f"rewritten={query}"
    if not context:
        return {"response": KHONG_CO_FACT, "analysis": f"{analysis}; facts=0"}
    try:
        response = await generate_rag_answer(query, context)
    except Exception as exc:
        return {"error": str(exc), "response": f"Lỗi: {exc}", "analysis": analysis}
    return {"response": response, "analysis": analysis}
