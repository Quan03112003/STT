"""LangGraph pipeline: audio -> transcript -> sửa lỗi phương ngữ -> ý chính + tóm tắt + keywords."""

from langgraph.graph import END, StateGraph

from src.agents.nodes.voice_nodes import (
    analyze_transcript_node,
    correct_transcript_node,
    transcribe_node,
)
from src.agents.state import AgentState


def after_transcribe(state: AgentState) -> str:
    """Dừng pipeline nếu transcribe lỗi, ngược lại đi tiếp sang bước sửa transcript."""
    if state.get("error"):
        return END
    return "correct"


def build_voice_graph() -> StateGraph:
    graph = StateGraph(AgentState)

    graph.add_node("transcribe", transcribe_node)
    graph.add_node("correct", correct_transcript_node)
    graph.add_node("analyze", analyze_transcript_node)

    graph.set_entry_point("transcribe")
    graph.add_conditional_edges("transcribe", after_transcribe)
    graph.add_edge("correct", "analyze")
    graph.add_edge("analyze", END)

    return graph.compile()


voice_agent = build_voice_graph()
