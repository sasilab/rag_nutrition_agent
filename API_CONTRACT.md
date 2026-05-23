# AgentVerse API Contract

The **stable interface** every AgentVerse backend exposes. The shared PWA
(`agentverse-frontend/`) calls these endpoints. Match the schema exactly and
your backend works with the existing frontend, no changes needed.

---

## Endpoints

### `POST /api/run`

Run the agent crew for a given city; return weather + pollution + meme + aqi level.

**Request body:**
```json
{ "city": "Chennai", "rag_mode": "agentic" }
```

| Field | Type | Required | Constraints |
|---|---|---|---|
| `city` | string | yes | 1–80 chars |
| `rag_mode` | string enum | no | **EP03+** — `"normal"` or `"agentic"`. Default resolved from saved prefs. Ignored by EP01/EP02 |

**Response — 200 OK:**
```json
{
  "city": "Chennai",
  "coords": {
    "lat": 13.08784,
    "lon": 80.27847,
    "country": "India"
  },
  "weather": {
    "temp_c": 29.9,
    "feels_like_c": 35.7,
    "humidity_pct": 81,
    "wind_kmh": 12.9,
    "precip_mm": 0.0
  },
  "pollution": {
    "european_aqi": 30,
    "pm2_5": 14.1,
    "pm10": 18.0,
    "no2": 10.5,
    "o3": 76.0,
    "co": 323.0
  },
  "aqi_level": "fair",
  "meme": "Dei thambi, Chennai la 29.9 degree thermostata nu solren..."
}
```

| Field | Type | Notes |
|---|---|---|
| `city` | string | echoed back, may be normalised |
| `coords` | object \| null | present when geocoding succeeded |
| `coords.lat` | float | decimal degrees |
| `coords.lon` | float | decimal degrees |
| `coords.country` | string | may be empty |
| `weather.temp_c` | float \| null | °C |
| `weather.feels_like_c` | float \| null | apparent temperature, °C |
| `weather.humidity_pct` | float \| null | 0–100 |
| `weather.wind_kmh` | float \| null | |
| `weather.precip_mm` | float \| null | |
| `pollution.european_aqi` | float \| null | European AQI scale (EEA) |
| `pollution.pm2_5` | float \| null | µg/m³ |
| `pollution.pm10` | float \| null | µg/m³ |
| `pollution.no2` | float \| null | µg/m³ |
| `pollution.o3` | float \| null | µg/m³ |
| `pollution.co` | float \| null | µg/m³ |
| `aqi_level` | string enum | see table below |
| `meme` | string | freeform creative output; agents can tone this however they want |
| `kind` | string enum | how the frontend should render the bubble. See enum below. Default `"chat"` if omitted |
| `feedback_enabled` | bool | **optional (EP02+)** — when `true`, the frontend renders 👍/👎/⏭️ under the bubble. Default `false` / omitted on EP01 backends |
| `tip_id` | string | **optional (EP02+)** — short stable id (10 hex chars) tying this tip to a future `/api/feedback` call. Omitted when `feedback_enabled` is false |
| `swap_reason` | string \| null | **optional (EP02+)** — populated when a deterministic safety rule swapped the suggestion before the LLM phrased it (e.g. `"contains 'sugar' which is risky for diabetic"`). `null` / omitted otherwise |
| `rag_mode` | string enum \| null | **optional (EP03+)** — `"normal"` or `"agentic"`. Echoes which RAG path produced the answer so the frontend can label / colour the bubble. EP01/EP02 backends omit it |
| `source_pages` | int[] | **optional (EP03+)** — PDF page numbers the answer was grounded in. Frontend renders `📄 Page 12, 45` under the bubble. Empty / omitted for non-RAG episodes |

**`kind` enum** — drives bubble styling on the frontend. Backwards-compatible: a frontend that doesn't recognise a value falls back to `"chat"` rendering.

| Value | When | Frontend behaviour |
|---|---|---|
| `chat` | Normal agent reply | Standard bot bubble |
| `safety` | Hardcoded health warning bypassing the LLM (e.g. AQI ≥ 100) | Bot bubble with yellow / warning tint |
| `blocked` | **EP02+ only** — input matched the content-safety classifier (unsafe / off-topic). LLM not invoked; message is a fixed friendly redirect | Bot bubble with blue tint, no feedback row |
| `casual` | Direct non-graph LLM reply (greeting / emotion / off-graph chat) | Standard bot bubble |
| `settings` | Server hints the user to open Settings (e.g. no LLM configured) | Warning-tint bubble |
| `error` | Server-side failure surfaced to the user | Red-tint bubble |

**`aqi_level` enum** (computed from `pollution.european_aqi` per EEA bands):

| Value | AQI range | Frontend fires notification? |
|---|---|---|
| `good` | 0–20 | no |
| `fair` | 20–40 | no |
| `moderate` | 40–60 | no |
| `poor` | 60–80 | **yes** |
| `very_poor` | 80–100 | **yes** |
| `extremely_poor` | >100 | **yes** |
| `unknown` | `european_aqi` was null | no |

**Errors:**
- `400 Bad Request` — invalid body (city missing, too long, etc.)
- `500 Internal Server Error` — backend crashed during the agent run; response body has a `detail` field

### `POST /api/feedback`  *(EP02+ — optional)*

Record a 👍 / 👎 / ⏭️ signal on a previously delivered tip. EP02+ backends
persist the signal to Mem0 (or a JSONL fallback log). EP01 backends do not
implement this endpoint — `404` is the correct response there, and the
frontend only POSTs when `response.feedback_enabled === true`, so the
endpoint is never called against an EP01 backend in practice.

**Request body:**
```json
{
  "food": "Coconut water with a banana, perfect for 32°C",
  "signal": "down",
  "tip_id": "a1b2c3d4e5",
  "city": "Chennai"
}
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `food` | string | yes | The tip text the user reacted to. Drives semantic recall; can be the full `meme` text or a normalised category |
| `signal` | string enum | yes | One of `"up"`, `"down"`, `"skip"` |
| `tip_id` | string | no | The `tip_id` echoed from a previous `/api/run` response — ties the signal to a specific recommendation |
| `city` | string | no | The city the tip was for. Lets future episodes do city-scoped recall |

**Response — 200 OK:**
```json
{ "ok": true, "stored_in": "mem0" }
```

| `stored_in` | When |
|---|---|
| `"mem0"` | Mem0 client healthy; signal persisted to the vector store |
| `"fallback_jsonl"` | Mem0 init failed; signal appended to `data/feedback_log.jsonl` instead |

**Errors:**
- `400 Bad Request` — empty `food` after sanitization, or `signal` not in the enum

### `health_profile` field on `/api/settings`  *(EP02+ — optional)*

EP02 extends the Settings shape with a `health_profile` block. EP01
backends ignore the field (it round-trips through the JSON store but
isn't read by any EP01 code). The frontend renders the Health Profile UI
section against any backend that returns the field.

```json
{
  "health_profile": {
    "conditions": ["diabetic", "high_bp"],
    "diet": "vegetarian",
    "goal": "lose_weight",
    "allergies": ["nuts"]
  }
}
```

| Field | Type | Allowed values |
|---|---|---|
| `conditions` | string[] | subset of `{"diabetic", "high_bp", "cholesterol"}` |
| `diet` | string | one of `""`, `"vegetarian"`, `"vegan"`, `"non_veg"`, `"eggetarian"` |
| `goal` | string | one of `""`, `"lose_weight"`, `"gain_muscle"`, `"maintain"` |
| `allergies` | string[] | subset of `{"nuts", "dairy", "gluten"}` |

EP02 uses these to drive the rule-based `nutrition_analyst` gate (see
`safety.py::diet_safety_check`). Adding a new condition is one dict
entry server-side + one checkbox in `index.html`.

### `POST /api/upload-pdf`  *(EP03+ — optional)*

Upload a PDF for RAG indexing. EP01/EP02 backends do not implement this; the frontend feature-detects via `/api/health.episode` and only shows the upload UI for EP03 backends.

**Request:** `multipart/form-data` with one part:
- `file`: the PDF file (only `.pdf` extensions accepted).

**Response — 200 OK:**
```json
{
  "id": "a1b2c3d4e5f6",
  "filename": "nutrition_chart.pdf",
  "pages": 24,
  "chunks_count": 87
}
```

| Field | Type | Notes |
|---|---|---|
| `id` | string | 12-char hex id used by `DELETE /api/pdfs/{id}` and the metadata filter |
| `filename` | string | sanitised filename echoed back |
| `pages` | int | total page count |
| `chunks_count` | int | how many chunks were embedded |

**Errors:**
- `400 Bad Request` — file extension was not `.pdf`
- `500 Internal Server Error` — PDF couldn't be parsed or indexed; the partial upload is cleaned up

### `GET /api/pdfs`  *(EP03+ — optional)*

List uploaded PDFs available for retrieval.

**Response — 200 OK:**
```json
[
  {
    "id": "a1b2c3d4e5f6",
    "filename": "nutrition_chart.pdf",
    "pages": 24,
    "chunks_count": 87,
    "uploaded_at": 1748102400.0
  }
]
```

### `DELETE /api/pdfs/{id}`  *(EP03+ — optional)*

Remove a PDF's vectors from the index. The original PDF file on disk is **not** removed automatically (gitignored anyway).

**Response — 200 OK:**
```json
{ "ok": true, "id": "a1b2c3d4e5f6" }
```

### `rag_mode` field on `/api/settings`  *(EP03+ — optional)*

EP03 extends `preferences` with `rag_mode` ("normal" | "agentic"). EP01/EP02 ignore the field. The frontend toggle above the chat composer overrides this per-message via `rag_mode` in the request body.

### `GET /api/health`

Liveness + provider info. The frontend can call this on boot to confirm the backend is up.

**Response — 200 OK:**
```json
{
  "status": "ok",
  "llm": "groq/llama-3.3-70b-versatile",
  "provider": "groq",
  "source": "user settings",
  "episode": "EP02 — diet_memory_agent (LangGraph + Mem0)"
}
```

| Field | Type | Notes |
|---|---|---|
| `status` | string | `"ok"` when healthy |
| `llm` | string \| null | full LiteLLM model string |
| `provider` | string \| null | short provider name |
| `source` | string \| null | where the provider config came from (`"user settings"`, env var name, …) |
| `episode` | string | **optional (EP02+)** — short human-readable episode label; useful for the frontend to detect which backend it's talking to |

---

## Examples

**cURL:**
```bash
curl -X POST http://localhost:8000/api/run \
  -H "content-type: application/json" \
  -d '{"city":"Chennai"}'
```

**Frontend (already implements this — for reference only):**
```javascript
const r = await fetch(`${backend}/api/run`, {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ city }),
});
const data = await r.json();
// data.aqi_level → maybe fire a notification
// data.meme → display in chat bubble
// data.weather, data.pollution → optional details strip
```

---

## Compliance checklist for a new backend

When building a new episode backend in a different framework (LangGraph, ADK, AutoGen, DSPy, ...), you only need to:

**Required:**
- [ ] Expose `POST /api/run` returning the JSON shape above
- [ ] Compute `aqi_level` from `european_aqi` using the band table above
- [ ] Expose `GET /api/health` returning at minimum `{status, llm, provider}`
- [ ] Enable CORS for whatever origin the frontend runs from (or `*` for dev)
- [ ] Use Open-Meteo (or any keyless data source) so learners don't need a weather/AQI API key

**Optional (EP02+ enhancements — light up extra UI features for free):**
- [ ] Set `feedback_enabled: true` + `tip_id` on `/api/run` responses → frontend renders 👍/👎/⏭️ buttons
- [ ] Implement `POST /api/feedback` → frontend persists user preferences
- [ ] Accept + return `health_profile` on `/api/settings` → frontend renders the Health Profile UI section
- [ ] Add `episode` field to `/api/health` for backend identification

**Recommended:**
- [ ] `openlit.init()` at app startup for free OTLP observability

Your framework can do whatever it likes inside `/api/run` — multi-agent crew, single-shot LLM call, state-machine, RAG pipeline, mixture of experts. The contract doesn't care. If the JSON shape matches, the frontend works.

---

## Versioning

If a future episode needs extra fields, **add them as optional** — never break existing ones. If you legitimately must break the contract, bump a `version` query parameter (`/api/run?v=2`) and gate the new shape behind it. The frontend should default to v1 until updated.
