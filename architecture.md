# EP03 — Architecture

Two RAG modes share the same retrieval substrate, then diverge. The
Mermaid diagrams below show both flows side-by-side.

## Shared substrate

```mermaid
flowchart LR
    U[User] -->|PDF upload| API[FastAPI<br/>POST /api/upload-pdf]
    API --> LOAD[pdf_loader.py<br/>PyMuPDF → 800-char chunks w/ overlap]
    LOAD --> STORE[rag_store.py<br/>ChromaDB + sentence-transformers<br/>collection=pdf_chunks<br/>meta={pdf_id,filename,page,...}]

    Q[User question / city] -->|/api/chat or /api/run| API2[FastAPI handlers.py]
    API2 -->|retrieve top-k| STORE
```

Once a PDF is indexed, every question goes through `rag_store.retrieve()`
which returns the top-k chunks ranked by cosine similarity.

## Normal RAG flow

```mermaid
flowchart TD
    Q[User question] --> RET[rag_store.retrieve top-5]
    RET -->|chunks + pages| FMT[Format context block]
    FMT --> LLM[Single LLM call<br/>temperature 0.2<br/>system: 'answer ONLY from context, cite pages']
    LLM --> OUT[Response<br/>answer + source_pages]
```

Deliberately bland: no personality, no memory, no weather, no safety gate
(beyond the LLM's system prompt). One call, in and out. Refuses cleanly
when no PDFs are indexed (Normal RAG must NOT invent numbers).

## Agentic RAG flow

```mermaid
flowchart TD
    Q[User question / city] --> PRE[handlers.py — pre-resolve everything]
    PRE -->|geocode if city| WEATHER[Open-Meteo<br/>weather + AQI]
    PRE -->|recall| MEM[Mem0 — likes + avoid list]
    PRE -->|retrieve top-5| STORE[(ChromaDB<br/>PDF chunks)]

    PRE --> INV[graph.invoke<br/>RagState seeded with everything]

    INV --> SG{safety_gate<br/>AQI >= 100?}
    SG -->|yes| HARD[Hardcoded N95 alert<br/>kind: 'safety']
    SG -->|no| RR[rag_retriever<br/>LLM @ 0.6<br/>synthesise PDF + memory + weather → 1 tip]
    RR --> NA{nutrition_analyst<br/>rule-based: safe?}
    NA -->|no| SWAP[Swap to SAFE_DEFAULTS<br/>index = AQI % len]
    NA -->|yes| MW[meme_writer<br/>LLM @ 0.9<br/>personality + language + cite pages]
    SWAP --> MW
    MW --> OUT[Response<br/>meme + source_pages + tip_id + feedback_enabled + swap_reason]
    HARD --> OUT
```

Four nodes, rule-based safety wrapping the LLM at both ends. Compare to
EP02's diet_memory_agent — same shape, different first node:

| EP02 | EP03 |
|---|---|
| `safety_gate` | `safety_gate` |
| `diet_reporter` (LLM picks from OFF candidates) | `rag_retriever` (LLM synthesises PDF + memory + weather) |
| `nutrition_analyst` (rule-based swap) | `nutrition_analyst` (rule-based swap) — IDENTICAL |
| `meme_writer` | `meme_writer` (adds PDF page citation) |

## State schema (`RagState`)

```
Inputs (set by handlers.py BEFORE invoke):
  question        str
  city            str
  weather         dict   — {temp_c, feels_like_c, humidity_pct, ...}
  pollution       dict   — {european_aqi, pm2_5, ...}
  pdf_chunks      list   — [{text, page, filename, pdf_id, score}, ...]
  source_pages    list   — [12, 45, ...]
  avoid_foods     list   — Mem0 dislikes
  memory_notes    list   — Mem0 recall hits
  health_profile  dict
  personality_block str
  language_block    str

Node outputs:
  tip          str      — rag_retriever's anchor
  safe         bool     — nutrition_analyst verdict
  swap_reason  str?     — None if no swap
  meme         str      — meme_writer's user-facing output
  kind         str      — 'chat' | 'safety'
```

## Why a stable contract still matters here

The whole reason the frontend renders BOTH modes without forks is the
contract. Every response (Normal or Agentic) ends up as a
`ChatResponse` / `RunResponse` with the same core fields plus optional
EP03 additions:

- `rag_mode` — echoes which path produced the answer.
- `source_pages` — the pages cited under the bubble.

EP01 / EP02 backends don't set these, so EP01 / EP02 frontends still
render those responses identically to before. The shared frontend
treats them as backwards-compatible additions.

## Component boundaries

```
api.py         — only routes. No business logic. ~290 lines (over the
                 200 cap, see CLAUDE.md note on api.py exemption pattern).
handlers.py    — pre-resolves, picks Normal vs Agentic, builds the
                 contract response. No LLM I/O outside helpers.
graph.py       — LangGraph wiring. No nodes inline.
nodes.py       — pure functions over RagState. No I/O.
normal_rag.py  — one-shot RAG. Bypasses the graph entirely.
pdf_loader.py  — PyMuPDF + char-window chunker. No vectors here.
rag_store.py   — ChromaDB only. No LLM calls.
intent.py      — regex + LLM classifier. No tools, no graph.
safety.py      — pure functions. No I/O.
memory.py      — Mem0 with graceful JSONL fallback.
personality.py — strings only.
preferences.py — JSON file, async-locked.
llm.py         — LiteLLM wrapper + provider auto-detect.
tools/*        — Open-Meteo callables + ContextVar capture leaf module.
```

Each file is single-purpose. If a future episode wants to swap PyMuPDF
for a different parser, only `pdf_loader.py` changes. If a future
episode wants to add a calorie-estimator node, only `nodes.py` + `graph.py`
change. That's the whole point.
