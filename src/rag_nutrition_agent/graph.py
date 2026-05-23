"""LangGraph wiring for Agentic RAG.

  start
    │
    ▼
  safety_gate         (AQI >= 100? → emit hardcoded warning + END)
    │
    ▼
  rag_retriever       (LLM @ 0.6 — synthesise PDF + memory + weather into 1 tip)
    │
    ▼
  nutrition_analyst   (rule-based: swap if unsafe for health_profile)
    │
    ▼
  meme_writer         (LLM @ 0.9 — personality + language wrapper, cite pages)
    │
    ▼
   END

Why LangGraph (and not three function calls): the schema documents the
data contract; conditional edges let safety_gate skip the LLM entirely;
adding nodes later (a calorie estimator, a translator) doesn't rewire
handlers.py.

Pre-graph discipline (same as EP02): PDF chunks, memory notes, weather,
AQI all get fetched in handlers.py BEFORE invoke(). Nodes only call the LLM.
"""

from langgraph.graph import END, StateGraph

from .nodes import (
    RagState,
    meme_writer,
    nutrition_analyst,
    rag_retriever,
    safety_gate,
)


def _post_safety_route(state: RagState) -> str:
    """Short-circuit the whole graph if safety_gate populated `meme`."""
    return END if state.get("kind") == "safety" else "rag_retriever"


def build_graph():
    g = StateGraph(RagState)
    g.add_node("safety_gate", safety_gate)
    g.add_node("rag_retriever", rag_retriever)
    g.add_node("nutrition_analyst", nutrition_analyst)
    g.add_node("meme_writer", meme_writer)

    g.set_entry_point("safety_gate")
    g.add_conditional_edges(
        "safety_gate", _post_safety_route,
        {END: END, "rag_retriever": "rag_retriever"},
    )
    g.add_edge("rag_retriever", "nutrition_analyst")
    g.add_edge("nutrition_analyst", "meme_writer")
    g.add_edge("meme_writer", END)

    return g.compile()


_compiled = None


def get_graph():
    global _compiled
    if _compiled is None:
        _compiled = build_graph()
    return _compiled
