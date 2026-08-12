"""LangGraph pipeline: audio -> transcript (Whisper) -> ý chính + tóm tắt + keywords.

Không qua bước LLM sửa transcript khi nhận dạng.
"""

from langgraph.graph import END, StateGraph

from src.agents.nodes.voice_nodes import analyze_transcript_node, transcribe_node
from src.agents.state import AgentState


def after_transcribe(state: AgentState) -> str:
    """Dừng nếu transcribe lỗi; không thì sang phân tích."""
    if state.get("error"):
        return END
    return "analyze"


def build_voice_graph() -> StateGraph:
    graph = StateGraph(AgentState)

    graph.add_node("transcribe", transcribe_node)
    graph.add_node("analyze", analyze_transcript_node)

    graph.set_entry_point("transcribe")
    graph.add_conditional_edges("transcribe", after_transcribe)
    graph.add_edge("analyze", END)

    return graph.compile()


voice_agent = build_voice_graph()
