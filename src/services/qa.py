"""Chatbot hỏi đáp về nội dung transcript (giữ lịch sử hội thoại)."""

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from src.services.llm import get_llm

SYSTEM_PROMPT = """Bạn là trợ lý hỏi đáp về nội dung một đoạn audio đã được chuyển thành văn bản.
Chỉ trả lời dựa trên nội dung transcript dưới đây. Nếu câu hỏi nằm ngoài nội dung transcript,
hãy nói rõ là thông tin không có trong nội dung. Trả lời bằng ngôn ngữ của câu hỏi.

=== TRANSCRIPT ===
{transcript}

=== TÓM TẮT ===
{summary}
"""


class TranscriptQA:
    """Phiên hỏi đáp trên một transcript, nhớ lịch sử hội thoại."""

    def __init__(self, transcript: str, summary: str = "") -> None:
        self._llm = get_llm()
        self._messages: list[BaseMessage] = [
            SystemMessage(content=SYSTEM_PROMPT.format(transcript=transcript, summary=summary))
        ]

    async def ask(self, question: str) -> str:
        self._messages.append(HumanMessage(content=question))
        answer = await self._llm.ainvoke(self._messages)
        self._messages.append(AIMessage(content=answer.content))
        return answer.content
