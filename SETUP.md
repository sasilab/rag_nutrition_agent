# EP03 — Setup guide

Step-by-step instructions for **AgentVerse EP03 — PDF Nutrition RAG
Agent**. Tested on Windows 11 + macOS + Linux. Python 3.10–3.12.

## 1. Prerequisites

- **Python 3.10–3.12.** Check with `python --version`.
- **`uv` package manager** (highly recommended on Windows — avoids the
  `pip install -e .` lock issues we hit in EP02).
  - Install: `pip install uv` or follow <https://docs.astral.sh/uv/>.
- An LLM key — pick ONE:
  - 🆓 **Groq** (recommended): <https://console.groq.com/keys>
  - 🆓 **Gemini**: <https://aistudio.google.com/app/apikey>
  - **OpenAI**: <https://platform.openai.com/api-keys>
  - **Anthropic**: <https://console.anthropic.com/>
  - 🏠 **Ollama** (no key needed): <https://ollama.com>

## 2. Clone + install

```bash
# From the AgentVerse root
cd rag_nutrition_agent
uv venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

uv pip install -e .
```

The install pulls a bunch of deps including ChromaDB and
sentence-transformers. First-time installs may take 1-3 minutes.

> **Windows tip:** if `pip install -e .` fails with `WinError 32`
> (file-lock on `urllib3/__pycache__`), use `uv pip install -e .`
> instead — uv doesn't have the self-uninstall race condition.

## 3. Configure your LLM

Two options — pick one.

### Option A: Settings UI (recommended)

```bash
run_api
```

Open <http://127.0.0.1:8000>, tap ⚙️, paste your key in the **🧠 LLM
Provider** section. The connection is tested automatically. Your key is
saved to `data/user_preferences.json` (gitignored).

### Option B: `.env` file

```bash
cp .env.example .env
# Edit .env and fill in one provider's key
```

The CLI (`run_rag`) and the API both honour `.env`.

## 4. Upload your first PDF

You have two equivalent ways to get a PDF into the index.

### Option A — Settings UI

1. With the server running (`run_api`) at <http://127.0.0.1:8000>:
2. Tap ⚙️ Settings.
3. Scroll to **📄 Nutrition PDFs**.
4. Click **📤 Upload PDF** and pick a `.pdf` file.
5. Wait ~10-60 seconds for the first upload — the
   `sentence-transformers/all-MiniLM-L6-v2` model (~80MB) downloads
   from HuggingFace on first use. Subsequent uploads are ~1s.
6. You'll see the PDF show up below with its page + chunk count.

### Option B — drop into `data/uploads/` and restart

1. Copy / scp / rsync any `.pdf` files into `<episode>/data/uploads/`.
2. Restart the server (`Ctrl+C`, then `run_api`).
3. On boot you'll see something like:
   ```
   [auto-index] picked up 2 new PDF(s) from data/uploads/: chart.pdf (24p), groceries.pdf (8p)
   ```
4. PDFs show up in Settings → 📄 Nutrition PDFs without any manual
   click.

> **Where the embedding model lives:** `~/.cache/huggingface/hub/`
> (Linux/macOS) or `%USERPROFILE%\.cache\huggingface\hub\` (Windows).
> Safe to delete to free space; it'll re-download next time.

> **Dedup:** auto-index keys off the on-disk filename inside
> `data/uploads/`. UI-uploaded files (named `{timestamp}-{name}.pdf`)
> and dropped files (any name) are deduped independently — no double
> indexing.

## 5. Test both RAG modes

Above the chat input you'll see two pills: `[💬 Normal] [🧠 Agentic]`.
Try the **same question** in both:

| Question | Normal RAG | Agentic RAG |
|---|---|---|
| "how many calories in biryani" | If the number is in the PDF text → cited factually with the page. If it's in an image-table → friendly "couldn't read the number from the image, but the PDF does describe biryani as…" | Same fact + personality + your health profile context + (if asked from a city) weather/AQI grounding |
| "Chennai" | Generic answer from PDF chunks closest to "Chennai" — no weather, no memory | Tip + temperature + AQI + personality + Mem0 likes/dislikes |
| "How much protein in ragi?" | Friendly acknowledgement that protein numbers are likely in image-tables, plus what the PDF text DOES say (regional names — kelvaragu / keppai / nachni — and descriptive properties) | Same grounding, wrapped in personality + language + page citation |

## 6. Smoke-test without the UI

```bash
# CLI — agentic RAG by default, asks for a city if not given
run_rag

# Normal RAG for comparison
run_rag --normal Chennai

# Specific city
run_rag Coburg
```

## 7. Troubleshooting

| Issue | Fix |
|---|---|
| Browser shows the EP01/EP02 UI instead of EP03 | Hard-refresh (Ctrl+Shift+R / Cmd+Shift+R). The service worker may have cached the old shell. `sw.js` nukes caches on activate, but the first activation needs the hard refresh. |
| Upload returns 500 | Check the server logs. Most likely the PDF is encrypted / image-only (PyMuPDF can extract text from scanned PDFs only if they have an OCR layer). |
| First upload hangs for ~60s | One-time. `sentence-transformers/all-MiniLM-L6-v2` (~80MB) is downloading. Wait it out. |
| Auto-index re-indexes a file I deleted via the Settings UI | Expected. Deleting a PDF via Settings drops the vectors + sidecar entry but leaves the file on disk. Next startup the auto-indexer sees an unknown file and re-indexes it. Move the file out of `data/uploads/` if you want it gone for good. |
| Server log shows `[auto-index] FAILED chart.pdf: …` on boot | The PDF couldn't be parsed (encrypted, OCR-less scan, or corrupted). The other PDFs index normally; the bad file is skipped and not added to the sidecar, so subsequent boots will retry it. Remove the file from `data/uploads/` to stop the retry. |
| Upload returns `400 This PDF contains suspicious content and cannot be indexed` | More than 30% of the PDF's chunks matched the injection / blocked-content regexes. Most often: the PDF has a column header like "sex" that fires `_BLOCKED_UNSAFE` on every row. Inspect `data/safety_log.jsonl` to see which chunks tripped (`jq` or `grep` work fine). Either tune `MAX_REJECT_RATIO` in `rag_safety.py` or remove the trigger column from the PDF before re-uploading. |
| Upload returns `413` with "exceeds 50MB limit" or "max 500 pages" | The size / page caps in `rag_store.py` (`MAX_PDF_BYTES`, `MAX_PDF_PAGES`). Adjust those constants if your use case legitimately needs more. |
| `data/safety_log.jsonl` keeps growing | One line per rejected chunk (index time AND retrieval time). For most users this is small. Safe to delete — the file is recreated on the next rejection. |
| `ImportError: cannot import name 'capture'` | A stale `tools/__init__.py` from a previous edit. Re-run `uv pip install -e .` to refresh the entry points. |
| `aqi_level: extremely_poor` always returns the same hardcoded message | That's the safety gate doing its job. Try a city with cleaner air to see the RAG path. |
| RAG mode toggle doesn't appear | The frontend's `body[data-ep03="1"]` only gets set when `/api/health.episode` matches `/EP03|rag/i`. Confirm `curl http://127.0.0.1:8000/api/health` returns `"episode": "EP03 — …"`. |
| `404 /api/upload-pdf` against EP01 / EP02 backends | Expected — that endpoint is EP03-only. The shared frontend hides the upload UI when it's not talking to an EP03 backend, so this should only happen if you call the endpoint directly. |
| Notification 👍 / 👎 action buttons don't show on iOS Safari | Known limitation — Safari ignores `actions`. The in-chat 👍 👎 ⏭️ row is the fallback. |
| OpenLIT prints a wall of JSON on startup | No OTLP collector is reachable. Either run one locally or set `OTEL_LOG_LEVEL=error`. |

## 8. Layout of the data folder

```
data/
├── uploads/                     # original PDFs (auto-index scans this on startup)
├── vectorstore/                 # ChromaDB index for PDF chunks
├── mem0/                        # Mem0 index for likes/dislikes
├── pdfs_index.json              # quick PDFs sidecar (GET /api/pdfs)
├── safety_log.jsonl             # per-rejection audit trail (chunks + PDFs)
├── feedback_log.jsonl           # fallback log when Mem0 init fails
└── user_preferences.json        # prefs + BYO API key (PLAINTEXT)
```

**All of `data/` is gitignored.** Never `git add -f data/` — it
contains your API key in plain text and personal nutrition PDFs.

## 9. Comparing to previous episodes

If you cloned EP01 (`social_impact_crew`) or EP02 (`diet_memory_agent`)
in this repo, you can run all three with the same frontend by starting
each backend on a different port. The frontend at
<http://127.0.0.1:8000> always talks to whichever backend served it —
it feature-detects via `/api/health.episode`.

```powershell
# Terminal 1 — EP01 on 8001
cd ..\social_impact_crew ; .venv\Scripts\activate ; $env:API_PORT=8001 ; run_api

# Terminal 2 — EP02 on 8002
cd ..\diet_memory_agent ; .venv\Scripts\activate ; $env:API_PORT=8002 ; run_api

# Terminal 3 — EP03 on 8000
.venv\Scripts\activate ; run_api
```

Visit each port and watch the header copy + which UI sections appear.
