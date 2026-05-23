"""JSON-file preferences store — EP02 pattern + EP03 `rag_mode` field.

The new `rag_mode` preference ("normal" | "agentic" | "both") drives the
default RAG mode for the Test Nudge button and background poller. The
frontend toggle above the chat composer overrides this per-message via
the `rag_mode` field in the request body.

Gitignored because it contains the BYO API key in plain text.
"""

import asyncio
import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from .personality import DEFAULT_LANGUAGE, DEFAULT_PERSONALITY

# <episode>/src/rag_nutrition_agent/preferences.py
# parents: [0] package, [1] src, [2] episode root.
_EPISODE_ROOT = Path(__file__).resolve().parents[2]
_DATA_PATH = _EPISODE_ROOT / "data" / "user_preferences.json"

_lock = asyncio.Lock()

DEFAULT_HEALTH_PROFILE: dict = {
    "conditions": [],
    "diet": "",
    "goal": "",
    "allergies": [],
}

DEFAULT_PREFERENCES: dict = {
    "city": "",
    "coordinates": {"lat": None, "lon": None, "country": ""},

    "provider": "groq",
    "model": "llama-3.3-70b-versatile",
    "api_key": "",
    "base_url": "",

    "personality": DEFAULT_PERSONALITY,
    "language": DEFAULT_LANGUAGE,

    "preferences": {
        "notifications_enabled": True,
        "nudge_interval_minutes": 60,
        "notify_aqi_threshold": 100,
        "sensitive_groups": [],
        "background_mode": False,
        # EP03 — default RAG mode the poller / Test Nudge uses. "agentic" is
        # the headline experience; "normal" gives a vanilla one-shot RAG
        # answer for direct comparison. Frontend can override per request.
        "rag_mode": "agentic",
    },

    "health_profile": deepcopy(DEFAULT_HEALTH_PROFILE),
}


def _ensure_file() -> None:
    if not _DATA_PATH.exists():
        _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_DATA_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_PREFERENCES, f, indent=2)


def _read_sync() -> dict:
    _ensure_file()
    try:
        with open(_DATA_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        data = deepcopy(DEFAULT_PREFERENCES)
        _write_sync(data)

    merged = deepcopy(DEFAULT_PREFERENCES)
    merged.update({k: v for k, v in data.items() if k in DEFAULT_PREFERENCES})
    merged["preferences"] = {
        **DEFAULT_PREFERENCES["preferences"],
        **(data.get("preferences") or {}),
    }
    merged["health_profile"] = {
        **DEFAULT_HEALTH_PROFILE,
        **(data.get("health_profile") or {}),
    }
    return merged


def _write_sync(data: dict) -> None:
    _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = _DATA_PATH.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, _DATA_PATH)


async def load_preferences() -> dict:
    async with _lock:
        return _read_sync()


async def save_preferences(data: dict) -> dict:
    async with _lock:
        merged = deepcopy(DEFAULT_PREFERENCES)
        for key in DEFAULT_PREFERENCES:
            if key in data:
                merged[key] = data[key]
        if isinstance(data.get("preferences"), dict):
            merged["preferences"] = {
                **DEFAULT_PREFERENCES["preferences"],
                **data["preferences"],
            }
        if isinstance(data.get("health_profile"), dict):
            merged["health_profile"] = {
                **DEFAULT_HEALTH_PROFILE,
                **data["health_profile"],
            }
        _write_sync(merged)
        return merged


async def update_preference(key: str, value: Any) -> dict:
    async with _lock:
        data = _read_sync()
        if "." in key:
            top, sub = key.split(".", 1)
            data.setdefault(top, {})[sub] = value
        else:
            data[key] = value
        _write_sync(data)
        return data
