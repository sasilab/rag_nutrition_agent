"""AgentVerse EP03 — PDF Nutrition RAG Agent.

Two RAG modes side by side so learners can compare:
  * Normal RAG  — retrieve top-k PDF chunks → one LLM call → answer
  * Agentic RAG — retrieve + check Mem0 + fetch weather/AQI → 4-node graph
"""
