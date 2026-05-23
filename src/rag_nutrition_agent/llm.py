"""LLM provider auto-detection with BYOK runtime overrides — LiteLLM-direct.

Ported verbatim from EP02 (diet_memory_agent). The file has no framework
dependency on LangGraph / RAG — every other module in this episode treats
`llm_call(messages, temperature)` as the single LLM primitive.

Two modes:
1. Env-based (CLI / first run): set GROQ_API_KEY (or GEMINI/OPENAI/ANTHROPIC),
   or run Ollama locally — auto-detected.
2. Runtime overrides (Settings panel): the API request reads user prefs,
   calls `set_runtime_overrides(prefs)` BEFORE any LLM-touching call, and
   the LLM honours the override without touching env vars.
"""

import os
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional

import litellm
import requests

DEFAULTS = {
    "groq": "groq/llama-3.3-70b-versatile",
    "gemini": "gemini/gemini-2.5-flash",
    "openai": "gpt-4o-mini",
    "claude": "claude-3-5-sonnet-20241022",
    "ollama": "ollama/llama3.2",
}

OLLAMA_DEFAULT_URL = "http://localhost:11434"

_runtime_overrides: ContextVar[dict] = ContextVar("llm_overrides", default={})


@dataclass
class ProviderChoice:
    provider: str
    model: str
    source: str


def set_runtime_overrides(prefs: dict) -> None:
    _runtime_overrides.set({
        "provider": (prefs.get("provider") or "").strip(),
        "model": (prefs.get("model") or "").strip(),
        "api_key": (prefs.get("api_key") or "").strip(),
        "base_url": (prefs.get("base_url") or "").strip(),
    })


def clear_runtime_overrides() -> None:
    _runtime_overrides.set({})


def _ollama_running() -> bool:
    url = os.getenv("OLLAMA_BASE_URL", OLLAMA_DEFAULT_URL)
    try:
        return requests.get(url, timeout=1).ok
    except requests.RequestException:
        return False


def _normalise_model_string(provider: str, model: str) -> str:
    if not model:
        return DEFAULTS.get(provider, "")
    if "/" in model:
        return model
    if provider in ("openai", "claude"):
        return model
    return f"{provider}/{model}"


def detect_provider() -> Optional[ProviderChoice]:
    """Best provider choice from runtime overrides, then env."""
    overrides = _runtime_overrides.get()
    if overrides.get("api_key") and overrides.get("provider"):
        return ProviderChoice(
            provider=overrides["provider"],
            model=_normalise_model_string(overrides["provider"], overrides["model"]),
            source="user settings",
        )

    explicit = os.getenv("MODEL")
    if explicit:
        provider = explicit.split("/", 1)[0] if "/" in explicit else "openai"
        return ProviderChoice(provider=provider, model=explicit, source="MODEL env var")

    if os.getenv("GROQ_API_KEY"):
        return ProviderChoice("groq", DEFAULTS["groq"], "GROQ_API_KEY")
    if os.getenv("GEMINI_API_KEY"):
        return ProviderChoice("gemini", DEFAULTS["gemini"], "GEMINI_API_KEY")
    if os.getenv("OPENAI_API_KEY"):
        return ProviderChoice("openai", DEFAULTS["openai"], "OPENAI_API_KEY")
    if os.getenv("ANTHROPIC_API_KEY"):
        return ProviderChoice("claude", DEFAULTS["claude"], "ANTHROPIC_API_KEY")

    if os.getenv("OLLAMA_BASE_URL") or _ollama_running():
        model = os.getenv("OLLAMA_MODEL", DEFAULTS["ollama"])
        return ProviderChoice("ollama", model, "local Ollama server")

    return None


def llm_call(messages: list, temperature: float = 0.4) -> str:
    """Single blocking LiteLLM call. Returns stripped assistant text."""
    choice = detect_provider()
    if choice is None:
        raise RuntimeError(no_provider_message())

    kwargs: dict = {
        "model": choice.model,
        "temperature": temperature,
        "messages": messages,
    }
    overrides = _runtime_overrides.get()
    if choice.source == "user settings":
        if overrides.get("api_key"):
            kwargs["api_key"] = overrides["api_key"]
        if overrides.get("base_url"):
            kwargs["api_base"] = overrides["base_url"]

    resp = litellm.completion(**kwargs)
    return str(resp.choices[0].message.content or "").strip()


def llm_provider_config() -> dict:
    """Provider config dict for downstream consumers (Mem0, etc.). {} if no LLM."""
    choice = detect_provider()
    if choice is None:
        return {}
    overrides = _runtime_overrides.get()
    cfg = {"provider": choice.provider, "model": choice.model}
    if choice.source == "user settings" and overrides.get("api_key"):
        cfg["api_key"] = overrides["api_key"]
    if choice.source == "user settings" and overrides.get("base_url"):
        cfg["base_url"] = overrides["base_url"]
    return cfg


def no_provider_message() -> str:
    return (
        "\n"
        "No LLM provider detected. Either:\n"
        "  - Open Settings in the web UI and paste a Groq / Gemini / OpenAI / Claude key, OR\n"
        "  - Run Ollama locally (`ollama serve` then `ollama pull llama3.2`), OR\n"
        "  - Set GROQ_API_KEY (or GEMINI_API_KEY / OPENAI_API_KEY) in .env\n"
        "\n"
        "Get a free Groq key at https://console.groq.com/keys\n"
    )


def test_connection(provider: str, model: str, api_key: str = "", base_url: str = "") -> dict:
    try:
        model_str = _normalise_model_string(provider, model or DEFAULTS.get(provider, ""))
        kwargs: dict = {
            "model": model_str,
            "temperature": 0.0,
            "messages": [{"role": "user", "content": "Reply with the single word: OK"}],
        }
        if api_key:
            kwargs["api_key"] = api_key
        if base_url:
            kwargs["api_base"] = base_url
        resp = litellm.completion(**kwargs)
        reply = str(resp.choices[0].message.content or "")
        return {"ok": True, "reply": reply[:200]}
    except Exception as e:
        msg = str(e).lower()
        category = "unknown"
        if "api key" in msg or "unauthorized" in msg or "401" in msg:
            category = "auth"
        elif "rate limit" in msg or "429" in msg or "quota" in msg:
            category = "rate_limit"
        elif "connection" in msg or "refused" in msg or "could not connect" in msg:
            category = "connection"
        return {"ok": False, "category": category, "error": str(e)[:300]}
