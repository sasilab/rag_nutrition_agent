"""Mem0 wrapper — local Chroma backend, BYOK LLM, graceful fallback.

Ported from EP02. The Mem0 store here is independent of the RAG vector
store (PDF chunks) — they live in different Chroma collections under
data/mem0/ and data/vectorstore/ respectively. Cross-pollination is the
job of the agentic RAG retriever, not the storage layer.

What Mem0 stores in EP03:
  - 👍 feedback: "user likes X from page N" — biases future tip selection
  - 👎 feedback: "user dislikes Y" — adds Y to the avoid-list
  - ⏭️ skip: weaker signal than dislike
  - Free-text patterns: "user prefers low-carb tips", "user is diabetic"

Why graceful fallback: Mem0 init can fail if the chosen provider doesn't
expose embeddings (e.g. some Groq models). We fall back to a JSONL append
log so the 👍/👎 UX never breaks.
"""

import json
from pathlib import Path
from typing import Optional

from .llm import detect_provider

_EPISODE_ROOT = Path(__file__).resolve().parents[2]
_MEM0_DIR = _EPISODE_ROOT / "data" / "mem0"
_FEEDBACK_LOG = _EPISODE_ROOT / "data" / "feedback_log.jsonl"

DEFAULT_USER_ID = "local-user"

_client = None
_client_err: Optional[str] = None


def _build_config() -> Optional[dict]:
    choice = detect_provider()
    if choice is None:
        return None

    _MEM0_DIR.mkdir(parents=True, exist_ok=True)

    llm_cfg = {
        "provider": "litellm" if choice.provider != "ollama" else "ollama",
        "config": {"model": choice.model, "temperature": 0.1},
    }

    return {
        "llm": llm_cfg,
        "vector_store": {
            "provider": "chroma",
            "config": {
                "collection_name": "rag_nutrition_memory",
                "path": str(_MEM0_DIR),
            },
        },
        "version": "v1.1",
    }


def reset() -> None:
    """Force the next call to rebuild the client. Use after a provider switch."""
    global _client, _client_err
    _client = None
    _client_err = None


def _get_client():
    global _client, _client_err
    if _client is not None or _client_err is not None:
        return _client

    cfg = _build_config()
    if cfg is None:
        _client_err = "no LLM provider configured"
        return None

    try:
        from mem0 import Memory
        _client = Memory.from_config(cfg)
        return _client
    except Exception as e:
        _client_err = str(e)[:300]
        return None


def _log_fallback(record: dict) -> None:
    _FEEDBACK_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(_FEEDBACK_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def add_feedback(food: str, signal: str, *,
                 user_id: str = DEFAULT_USER_ID,
                 meta: Optional[dict] = None) -> dict:
    if signal not in {"up", "down", "skip"}:
        signal = "skip"
    nl = {
        "up": f"User likes {food} — recommend more of this in the future.",
        "down": f"User dislikes {food} — avoid suggesting this.",
        "skip": f"User skipped {food} today — softer signal than dislike.",
    }[signal]
    record = {"food": food, "signal": signal, "meta": meta or {}, "text": nl}

    client = _get_client()
    if client is None:
        _log_fallback({"type": "feedback", "user_id": user_id, **record})
        return {"ok": True, "stored_in": "fallback_jsonl", "reason": _client_err}

    try:
        client.add(nl, user_id=user_id, metadata={"signal": signal, "food": food, **(meta or {})})
        return {"ok": True, "stored_in": "mem0"}
    except Exception as e:
        _log_fallback({"type": "feedback", "user_id": user_id, **record, "mem0_err": str(e)[:200]})
        return {"ok": True, "stored_in": "fallback_jsonl", "reason": str(e)[:200]}


def recall(query: str, *, user_id: str = DEFAULT_USER_ID, limit: int = 5) -> list:
    client = _get_client()
    if client is None:
        return []
    try:
        res = client.search(query=query, user_id=user_id, limit=limit)
        items = res.get("results", res) if isinstance(res, dict) else res
        return items or []
    except Exception:
        return []


def avoid_tags(*, user_id: str = DEFAULT_USER_ID) -> list:
    """Foods the user has 👎'd. Used as a hint to the retriever / writer.

    Unlike EP02 (which uses this to filter the OFF candidate pool), EP03's
    pool IS the PDF — we can't filter pages out without losing context. So
    the avoid list is surfaced to the meme writer as soft guidance, AND
    used to down-weight retrieved chunks whose `food` metadata overlaps.
    """
    items = recall("foods the user dislikes", user_id=user_id, limit=20)
    out: list = []
    for it in items:
        meta = (it.get("metadata") or {}) if isinstance(it, dict) else {}
        if meta.get("signal") == "down":
            food = meta.get("food")
            if food:
                out.append(str(food).strip().lower())
    return list({*out})
