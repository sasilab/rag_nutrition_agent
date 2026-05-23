"""CLI entry point — `run_rag <city>` to smoke-test without the API layer.

Mirrors EP01/EP02 CLI shape. Defaults to Agentic RAG; pass `--normal` to
compare. If no PDFs are indexed yet the agentic path still works (with
fewer grounded numbers) — the CLI prints a one-line hint when the index
is empty.
"""

import argparse
import asyncio
import sys
from typing import Optional

import openlit
import requests
from dotenv import load_dotenv

from .handlers import run_for_city
from .llm import detect_provider, no_provider_message
from .preferences import load_preferences
from .rag_store import has_any_pdfs

openlit.init(application_name="rag_nutrition_agent_cli")

IP_LOOKUP_TIMEOUT = 5


def _detect_city_from_ip() -> Optional[str]:
    try:
        r = requests.get("https://ipinfo.io/json", timeout=IP_LOOKUP_TIMEOUT)
        r.raise_for_status()
        return r.json().get("city") or None
    except requests.RequestException:
        return None


def _prompt_city(positional: Optional[str]) -> str:
    if positional:
        return positional.strip()
    detected = _detect_city_from_ip()
    if detected:
        raw = input(f"Which city? [press Enter for {detected}]: ").strip()
        return raw or detected
    raw = input("Which city? (e.g. Chennai, Bengaluru, Mumbai): ").strip()
    return raw or "Chennai"


def run() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="EP03 — PDF Nutrition RAG Agent")
    parser.add_argument("city", nargs="?", default=None,
                        help="City to generate a tip for (prompts if omitted).")
    parser.add_argument("--normal", action="store_true",
                        help="Use Normal RAG instead of the Agentic graph.")
    args = parser.parse_args()

    choice = detect_provider()
    if choice is None:
        sys.exit(no_provider_message())
    print(f"[LLM] Using {choice.provider} → {choice.model} (via {choice.source})")
    if not has_any_pdfs():
        print("[RAG] No PDFs indexed yet — answers will be ungrounded.")
        print("       Drop a nutrition PDF into the UI's Settings -> PDFs.")

    city = _prompt_city(args.city)
    mode = "normal" if args.normal else "agentic"
    print(f"\nRunning {mode} RAG for: {city}\n")

    prefs = asyncio.run(load_preferences())
    result = run_for_city(city, prefs, rag_mode=mode, validate_match=False)

    print("=" * 60)
    print(f"NUTRITION TIP ({mode.upper()} RAG) for {result.city} ({result.aqi_level})")
    print("=" * 60)
    print(result.meme)
    if result.source_pages:
        print(f"\n📄 Source pages: {', '.join(str(p) for p in result.source_pages)}")
    if result.swap_reason:
        print(f"\n[analyst swapped the suggestion: {result.swap_reason}]")


if __name__ == "__main__":
    run()
