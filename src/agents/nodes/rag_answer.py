"""Sinh câu trả lời chat từ fact đã retrieve — không nhét Session vào LangGraph."""

from __future__ import annotations

from src.agents.state import AgentState
from src.services.llm import ainvoke_ket_qua, get_llm

KHONG_CO_FACT = "Chưa có sự kiện nào trong bộ nhớ khớp câu hỏi này."
KHONG_CO_FACT_FILE = (
    "Chưa có sự kiện nào trong file này. Hãy tóm tắt file trước, rồi hỏi lại."
)

ANSWER_PROMPT = """Bạn là trợ lý hỏi đáp nội dung cuộc họp và hội thoại.
Chỉ dùng FACTS và MESSAGES dưới đây. Không bịa, không dùng kiến thức bên ngoài.
Mỗi khẳng định phải kèm mã nguồn [F1], [F2], ... hoặc [M1], [M2], ... tương ứng.
Nếu nguồn không đủ để trả lời, nói rõ nội dung này không có trong hội thoại đang mở.
{pham_vi}

FACTS:
{facts}

MESSAGES VÀ VOICE ĐÃ PHIÊN ÂM/TÓM TẮT:
{messages}

Câu hỏi: {query}
"""


async def generate_rag_answer(
    query: str,
    facts_text: str,
    *,
    chi_mot_file: bool = False,
    conversation_context: str = "",
    chi_mot_hoi_thoai: bool = False,
) -> str:
    llm = get_llm(temperature=0.2)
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
        facts=facts_text or "(không có)",
        messages=conversation_context or "(không có)",
        query=query,
        pham_vi=pham_vi,
    )
    raw = await ainvoke_ket_qua(llm, prompt, ten="ChatRAG")
    return raw.content if hasattr(raw, "content") else str(raw)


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
