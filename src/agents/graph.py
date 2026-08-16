"""LangGraph chat: Query Rewriter → trả lời từ context (fact đã retrieve ở service).

Retriever cần Session + ACL nên đứng ở `chat_service`, không nhét DB vào graph.
"""

from langgraph.graph import END, StateGraph

from src.agents.nodes.rag_answer import answer_node, rewrite_node
from src.agents.state import AgentState


def build_graph() -> StateGraph:
    graph = StateGraph(AgentState)
    graph.add_node("rewrite", rewrite_node)
    graph.add_node("answer", answer_node)
    graph.set_entry_point("rewrite")
    graph.add_edge("rewrite", "answer")
    graph.add_edge("answer", END)
    return graph.compile()


agent = build_graph()
