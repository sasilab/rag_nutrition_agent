"""FastAPI route definitions — thin wrappers around handlers + rag_store.

Endpoints (contract + EP02 extensions + EP03 RAG additions):
  GET  /api/health         — liveness + active LLM + episode label
  POST /api/run            — RAG tip for {city} (normal | agentic)
  POST /api/chat           — freeform message, intent-routed (city / pdf / casual)
  POST /api/nudge          — picks a tip for the saved city
  POST /api/feedback       — record 👍 / 👎 / ⏭️
  GET  /api/settings       — current saved preferences
  POST /api/settings       — overwrite preferences (resets Mem0)
  POST /api/test-llm       — smoke-test BYOK credentials
  POST /api/geocode        — city → {lat, lon, country}
  GET  /api/personalities  — list for Settings UI
  POST /api/upload-pdf     — accept PDF, chunk, embed, index
  GET  /api/pdfs           — list uploaded PDFs
  DELETE /api/pdfs/{id}    — drop a PDF + its vectors
  GET  /                   — serves agentverse-frontend/ (+ /sw.js)
"""

import os
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import openlit
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import memory, rag_store
from .handlers import (
    _resolve_rag_mode,
    answer_pdf_question,
    casual_reply,
    run_for_city,
)
from .intent import BLOCKED_REDIRECT, IntentResult, fast_classify, llm_classify
from .llm import (
    clear_runtime_overrides,
    detect_provider,
    set_runtime_overrides,
    test_connection,
)
from .pdf_loader import load_pdf
from .personality import list_personalities
from .preferences import load_preferences, save_preferences
from .safety import sanitize_user_input
from .schemas import (
    ChatRequest, ChatResponse, FeedbackRequest, GeocodeRequest,
    PdfRecordOut, RunRequest, RunResponse, TestLLMRequest, UploadResponse,
)
from .tools import geocode

openlit.init(application_name="rag_nutrition_agent_api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Auto-index any PDFs that the user has dropped into data/uploads/ but
    # which aren't yet in the sidecar. Triggered on every startup so the
    # workflow is: drop file, restart, it just shows up. Errors are
    # captured per-file and logged — one broken PDF doesn't block boot.
    #
    # The first run will be slow (~30-60s) because ChromaDB downloads the
    # sentence-transformers model on first use. We print progress so the
    # user knows it's working, not stuck.
    try:
        results = rag_store.auto_index_uploads()
        added = [r for r in results if r.get("ok")]
        failed = [r for r in results if not r.get("ok")]
        if added:
            print(f"[auto-index] picked up {len(added)} new PDF(s) "
                  f"from data/uploads/: " +
                  ", ".join(f"{r['file']} ({r['pages']}p)" for r in added))
        if failed:
            for r in failed:
                print(f"[auto-index] FAILED {r['file']}: {r.get('error')}")
        if not results:
            print("[auto-index] no new PDFs in data/uploads/.")
    except Exception as e:
        # Never let auto-index errors block server startup. Print the full
        # traceback though — the previous "swallow + one-line message"
        # approach hid a NameError for `_UPLOADS_DIR` for an entire
        # session. If something goes wrong here we want to see it.
        import traceback
        print(f"[auto-index] error during startup scan: {type(e).__name__}: {e}")
        traceback.print_exc()
    yield


app = FastAPI(
    title="AgentVerse — PDF Nutrition RAG Agent API",
    version="0.1.0",
    description="EP03: Normal RAG + Agentic RAG over a user-uploaded nutrition PDF.",
    lifespan=lifespan,
)

# `allow_credentials=True` is incompatible with `allow_origins=["*"]` per CORS
# spec. We don't use cookies.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

_EPISODE_ROOT = Path(__file__).resolve().parents[2]
# Re-export from rag_store so there's one canonical path; both the upload
# endpoint and auto_index_uploads() read this same Path object.
_UPLOADS_DIR = rag_store._UPLOADS_DIR


@app.get("/api/health")
def health() -> dict:
    choice = detect_provider()
    return {
        "status": "ok",
        "llm": choice.model if choice else None,
        "provider": choice.provider if choice else None,
        "source": choice.source if choice else None,
        "episode": "EP03 — rag_nutrition_agent (PDF RAG: normal + agentic)",
    }


@app.get("/api/personalities")
def personalities() -> list:
    return list_personalities()


@app.get("/api/settings")
async def get_settings() -> dict:
    prefs = await load_preferences()
    prefs["api_key_set"] = bool(prefs.get("api_key"))
    return prefs


@app.post("/api/settings")
async def post_settings(data: dict) -> dict:
    saved = await save_preferences(data)
    memory.reset()
    return {"ok": True, "preferences": saved}


@app.post("/api/test-llm")
def test_llm(req: TestLLMRequest) -> dict:
    return test_connection(req.provider, req.model, req.api_key, req.base_url)


@app.post("/api/geocode")
def geocode_endpoint(req: GeocodeRequest) -> dict:
    if not req.city.strip():
        raise HTTPException(status_code=400, detail="City name is empty.")
    try:
        g = geocode(req.city)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"city": g["name"], "country": g["country"],
            "lat": g["lat"], "lon": g["lon"]}


# ---------- RAG endpoints ----------

@app.post("/api/run", response_model=RunResponse)
async def run(req: RunRequest) -> RunResponse:
    prefs = await load_preferences()
    city = sanitize_user_input(req.city).strip()
    if not city:
        raise HTTPException(status_code=400, detail="City is empty after sanitization.")
    mode = _resolve_rag_mode(prefs, req.rag_mode)
    return run_for_city(city, prefs, rag_mode=mode, validate_match=False)


@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    prefs = await load_preferences()
    message = sanitize_user_input(req.message).strip()
    if not message:
        return ChatResponse(message="(empty)", kind="error")

    mode = _resolve_rag_mode(prefs, req.rag_mode)
    result: Optional[IntentResult] = fast_classify(message)
    if result is None:
        set_runtime_overrides(prefs)
        if detect_provider() is None:
            clear_runtime_overrides()
            return ChatResponse(
                message="I need an LLM configured before I can chat — tap ⚙️ "
                        "Settings and paste an API key.", kind="settings")
        try:
            result = llm_classify(message)
        finally:
            clear_runtime_overrides()

    if result.intent == "blocked":
        return ChatResponse(message=BLOCKED_REDIRECT, kind="blocked",
                            intent_source=result.source)

    if result.intent == "settings":
        return ChatResponse(
            message="Tap ⚙️ at the top right — language, personality, RAG mode, "
                    "city, LLM, and health profile all live there.",
            kind="settings", intent_source=result.source)

    if result.intent == "pdf_question":
        r = answer_pdf_question(message, prefs, rag_mode=mode)
        return ChatResponse(
            message=r["answer"], kind=r.get("kind", "chat"),
            intent_source=result.source,
            feedback_enabled=r.get("feedback_enabled", False),
            tip_id=r.get("tip_id"), swap_reason=r.get("swap_reason"),
            rag_mode=r.get("rag_mode"), source_pages=r.get("source_pages") or [],
        )

    if result.intent == "city" and (result.city or result.source.startswith("fast")):
        city = result.city or message
        try:
            r = run_for_city(city, prefs, rag_mode=mode, validate_match=True,
                             question_override=message)
        except HTTPException as e:
            if e.status_code == 404:
                return ChatResponse(message=casual_reply(message, prefs),
                                    kind="casual",
                                    intent_source=result.source + "+geocode-rejected")
            raise
        return ChatResponse(
            message=r.meme, kind=r.kind, intent_source=result.source,
            city=r.city, coords=r.coords, weather=r.weather, pollution=r.pollution,
            aqi_level=r.aqi_level, feedback_enabled=True, tip_id=r.tip_id,
            swap_reason=r.swap_reason, rag_mode=r.rag_mode,
            source_pages=r.source_pages or [],
        )

    return ChatResponse(message=casual_reply(message, prefs),
                        kind="casual", intent_source=result.source)


@app.post("/api/feedback")
async def feedback(req: FeedbackRequest) -> dict:
    food = sanitize_user_input(req.food).strip()
    if not food:
        raise HTTPException(status_code=400, detail="Empty food field.")
    prefs = await load_preferences()
    set_runtime_overrides(prefs)
    try:
        result = memory.add_feedback(food=food, signal=req.signal,
                                     meta={"tip_id": req.tip_id, "city": req.city})
    finally:
        clear_runtime_overrides()
    return {"ok": True, **result}


@app.post("/api/nudge")
async def nudge() -> dict:
    prefs = await load_preferences()
    city = (prefs.get("city") or "").strip()
    if not city:
        return {"skipped": True, "reason": "no city saved"}
    if not (prefs.get("api_key") or os.getenv("GROQ_API_KEY")
            or os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY")
            or os.getenv("ANTHROPIC_API_KEY")):
        return {"skipped": True, "reason": "no LLM key configured"}
    # Test Nudge + background poll always use Agentic. The user pressed a
    # button labelled "give me a tip" — that's a tip UX, not a "demonstrate
    # Normal RAG" UX. The chat composer's explicit toggle still controls
    # mode for direct city queries / PDF questions where the user IS
    # actively comparing modes.
    try:
        resp = await run(RunRequest(city=city, rag_mode="agentic"))
    except HTTPException as e:
        return {"skipped": True, "reason": e.detail}
    return resp.model_dump()


# ---------- PDF endpoints (EP03) ----------

@app.post("/api/upload-pdf", response_model=UploadResponse)
async def upload_pdf(file: UploadFile = File(...)) -> UploadResponse:
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only .pdf files are accepted.")
    # Pre-check the declared size when the client provides it (modern
    # Starlette / FastAPI populate `UploadFile.size`). Belt-and-suspenders:
    # we re-check on disk after the copy in case `size` is None.
    declared = getattr(file, "size", None)
    if declared is not None and declared > rag_store.MAX_PDF_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"PDF exceeds {rag_store.MAX_PDF_BYTES // (1024*1024)}MB limit.")

    _UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename).name
    target = _UPLOADS_DIR / f"{int(time.time())}-{safe_name}"
    with open(target, "wb") as f:
        shutil.copyfileobj(file.file, f)

    # Post-copy size check — covers the case where `file.size` was None.
    on_disk = target.stat().st_size
    if on_disk > rag_store.MAX_PDF_BYTES:
        try: target.unlink()
        except OSError: pass
        raise HTTPException(
            status_code=413,
            detail=f"PDF exceeds {rag_store.MAX_PDF_BYTES // (1024*1024)}MB limit "
                   f"(got {on_disk / (1024*1024):.1f}MB).")

    try:
        doc = load_pdf(target, filename=safe_name, max_pages=rag_store.MAX_PDF_PAGES)
        # Record the on-disk basename so the next-startup auto-index
        # knows this file is already indexed and doesn't re-add it.
        rec = rag_store.index_pdf(doc, source_name=target.name)
    except rag_store.SuspiciousPdfError as e:
        # 400 — the file isn't broken, we just refuse to index it.
        try: target.unlink()
        except OSError: pass
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        # Page-cap violation from load_pdf.
        try: target.unlink()
        except OSError: pass
        raise HTTPException(status_code=413, detail=str(e)) from e
    except Exception as e:
        # Don't leave a broken upload around if indexing failed.
        try: target.unlink()
        except OSError: pass
        raise HTTPException(status_code=500, detail=f"PDF indexing failed: {e}") from e
    return UploadResponse(id=rec.id, filename=rec.filename, pages=rec.pages,
                          chunks_count=rec.chunks_count)


@app.get("/api/pdfs", response_model=list[PdfRecordOut])
def pdfs() -> list[PdfRecordOut]:
    return [PdfRecordOut(**vars(r)) for r in rag_store.list_pdfs()]


@app.delete("/api/pdfs/{pdf_id}")
def delete_pdf(pdf_id: str) -> dict:
    ok = rag_store.delete_pdf(pdf_id)
    return {"ok": ok, "id": pdf_id}


# ---------- frontend serving ----------

_FRONTEND_DIR = _EPISODE_ROOT.parent / "agentverse-frontend"


@app.get("/sw.js")
def service_worker():
    sw_path = _FRONTEND_DIR / "sw.js"
    if not sw_path.exists():
        raise HTTPException(status_code=404, detail="sw.js not found")
    return FileResponse(sw_path, media_type="application/javascript")


if _FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True),
              name="frontend")


def main() -> None:
    load_dotenv()
    host = os.getenv("API_HOST", "127.0.0.1")
    port = int(os.getenv("API_PORT", "8000"))
    print(f"AgentVerse EP03 on http://{host}:{port}  (UI + POST /api/run)")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
