"""ChromaDB vector store wrapper for uploaded PDF chunks.

Why ChromaDB (over Pinecone / Weaviate / FAISS):
  - Local-first; the index lives at `data/vectorstore/` — no signups.
  - The same Chroma we use for Mem0 in EP02 — one fewer dep to teach.
  - Built-in sentence-transformers default embedder. NO API KEY needed,
    which means Groq users (who have no embedding endpoint) still get RAG.

Why a per-PDF metadata filter instead of per-PDF collections:
  - One Chroma collection per PDF would balloon on disk and force re-init
    for each file. Cross-PDF retrieval ("which of my PDFs mentions zinc")
    becomes a join.
  - One shared collection + a `pdf_id` metadata filter keeps queries simple
    and lets future episodes ask cross-document questions for free.

Layout: collection `pdf_chunks` with metadata = {pdf_id, filename, page,
chunk_index, uploaded_at}.
"""

import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import chromadb
from chromadb.utils import embedding_functions

from .pdf_loader import PdfDocument
from .rag_safety import (
    MAX_REJECT_RATIO,
    SuspiciousPdfError,
    filter_chunks_for_index,
    filter_chunks_for_retrieval,
    log_rejected,
)

_EPISODE_ROOT = Path(__file__).resolve().parents[2]
_VECTORSTORE_DIR = _EPISODE_ROOT / "data" / "vectorstore"
_PDFS_INDEX = _EPISODE_ROOT / "data" / "pdfs_index.json"
# Single source of truth for the uploads location — referenced by both
# the upload endpoint AND auto_index_uploads(). Earlier this was defined
# only in api.py, which made `_UPLOADS_DIR` undefined inside
# `auto_index_uploads()` and the lifespan handler swallowed the
# resulting NameError on every boot. Hard lesson: cross-module module-
# local references via the import-magic-namespace are a footgun.
_UPLOADS_DIR = _EPISODE_ROOT / "data" / "uploads"

COLLECTION_NAME = "pdf_chunks"

# The default sentence-transformers model — ~80MB, runs on CPU, no key.
# Downloads on first use to ~/.cache/huggingface. Beginners should expect
# a one-time 30-60s setup the first time they upload a PDF.
EMBED_MODEL = "all-MiniLM-L6-v2"

_index_lock = threading.Lock()
_client = None
_collection = None


@dataclass
class PdfRecord:
    id: str
    filename: str
    pages: int
    chunks_count: int
    uploaded_at: float
    # On-disk basename inside data/uploads/. Used by `auto_index_uploads`
    # to dedupe — files whose basename is already in the sidecar are
    # skipped on startup. Legacy entries (pre auto-index feature) leave
    # this as None; they're still served correctly, just not deduped.
    source_name: Optional[str] = None


def _get_collection():
    """Lazy-init the Chroma client + collection. Idempotent.

    First call triggers a ~80MB download of `all-MiniLM-L6-v2` from
    HuggingFace into ~/.cache/huggingface/hub/. Diagnostic prints let
    learners (and us) see whether the model loaded vs. failed silently.
    """
    global _client, _collection
    if _collection is not None:
        return _collection
    _VECTORSTORE_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[rag-diag] init Chroma client at {_VECTORSTORE_DIR}")
    _client = chromadb.PersistentClient(path=str(_VECTORSTORE_DIR))
    print(f"[rag-diag] loading embedder '{EMBED_MODEL}' "
          f"(first run downloads ~80MB into ~/.cache/huggingface/)…")
    try:
        embedder = embedding_functions.SentenceTransformerEmbeddingFunction(
            model_name=EMBED_MODEL
        )
        print(f"[rag-diag] embedder loaded OK")
    except Exception as e:
        print(f"[rag-diag] EMBEDDER FAILED TO LOAD: {type(e).__name__}: {e}")
        raise
    _collection = _client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=embedder,
        metadata={"hnsw:space": "cosine"},
    )
    print(f"[rag-diag] collection '{COLLECTION_NAME}' ready — "
          f"{_collection.count()} existing chunks")
    return _collection


# ---------- PDFs index (small JSON, source of truth for the list endpoint) ----------

def _read_index() -> List[dict]:
    if not _PDFS_INDEX.exists():
        return []
    try:
        with open(_PDFS_INDEX, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def _write_index(records: List[dict]) -> None:
    _PDFS_INDEX.parent.mkdir(parents=True, exist_ok=True)
    tmp = _PDFS_INDEX.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2)
    tmp.replace(_PDFS_INDEX)


def list_pdfs() -> List[PdfRecord]:
    with _index_lock:
        # Filter to known fields so old sidecar entries without
        # `source_name` still load cleanly.
        out = []
        for rec in _read_index():
            out.append(PdfRecord(
                id=rec.get("id", ""),
                filename=rec.get("filename", ""),
                pages=int(rec.get("pages") or 0),
                chunks_count=int(rec.get("chunks_count") or 0),
                uploaded_at=float(rec.get("uploaded_at") or 0.0),
                source_name=rec.get("source_name"),
            ))
        return out


# ---------- public API ----------

def index_pdf(doc: PdfDocument, *, source_name: Optional[str] = None) -> PdfRecord:
    """Embed every (clean) chunk and upsert into Chroma. Returns the record.

    `source_name` — basename of the file inside `data/uploads/`. Recorded
    so that auto-index can skip it on subsequent startups.

    Safety pass: chunks matching the injection / blocked-content patterns
    are dropped before embedding (logged to data/safety_log.jsonl). If
    more than MAX_REJECT_RATIO of chunks are flagged, the whole PDF is
    rejected with SuspiciousPdfError.
    """
    clean, rejected = filter_chunks_for_index(
        doc.chunks, source_name=source_name or doc.filename,
    )
    total = len(doc.chunks)
    if total > 0 and (len(rejected) / total) > MAX_REJECT_RATIO:
        log_rejected({
            "type": "pdf_index",
            "reason": "too_many_suspicious_chunks",
            "source_name": source_name or doc.filename,
            "filename": doc.filename,
            "rejected": len(rejected), "total": total,
        })
        raise SuspiciousPdfError(
            f"This PDF contains suspicious content and cannot be indexed "
            f"({len(rejected)}/{total} chunks flagged — "
            f"{100*len(rejected)/total:.0f}% > {int(MAX_REJECT_RATIO*100)}% threshold)."
        )

    col = _get_collection()
    pdf_id = uuid.uuid4().hex[:12]
    uploaded_at = time.time()

    ids = [f"{pdf_id}-{c.chunk_index}" for c in clean]
    documents = [c.text for c in clean]
    metadatas = [{
        "pdf_id": pdf_id,
        "filename": doc.filename,
        "page": c.page,
        "chunk_index": c.chunk_index,
        "uploaded_at": uploaded_at,
    } for c in clean]

    if ids:
        # Chroma will hash + embed locally; for ~50-200 chunks this takes a
        # few seconds. Larger PDFs may want batched calls in future.
        col.add(ids=ids, documents=documents, metadatas=metadatas)

    rec = PdfRecord(
        id=pdf_id, filename=doc.filename, pages=doc.pages,
        chunks_count=len(clean), uploaded_at=uploaded_at,
        source_name=source_name,
    )
    with _index_lock:
        records = _read_index()
        records.append({
            "id": rec.id, "filename": rec.filename, "pages": rec.pages,
            "chunks_count": rec.chunks_count, "uploaded_at": rec.uploaded_at,
            "source_name": rec.source_name,
        })
        _write_index(records)
    return rec


def _known_source_names() -> set:
    return {(rec.get("source_name") or "") for rec in _read_index()
            if rec.get("source_name")}


MAX_PDF_BYTES = 50 * 1024 * 1024   # 50 MB
MAX_PDF_PAGES = 500


def auto_index_uploads() -> List[dict]:
    """Index any PDFs in data/uploads/ not already in the sidecar.

    Runs on server startup. Skips files whose basename is already recorded
    as `source_name`. Returns a list of result dicts (one per attempted
    file) so the caller can log / surface what happened.

    Safety checks per file (in order, fail-fast):
      * size <= MAX_PDF_BYTES (50 MB)
      * pages <= MAX_PDF_PAGES (500)
      * content safety filter — drop suspicious chunks, reject the PDF if
        the bad-chunk ratio exceeds MAX_REJECT_RATIO

    Errors on individual files are caught + recorded but do NOT block the
    server starting — a broken / suspicious PDF must never wedge boot.
    """
    from .pdf_loader import load_pdf  # local import — avoids circular at module-load.

    out: List[dict] = []
    print(f"[rag-diag] auto-index scanning {_UPLOADS_DIR}")
    if not _UPLOADS_DIR.exists():
        print(f"[rag-diag]   directory does not exist — nothing to index")
        return out
    known = _known_source_names()
    print(f"[rag-diag]   sidecar dedupe set ({len(known)} entries): "
          f"{sorted(known) if known else '(empty)'}")
    pdfs = sorted(p for p in _UPLOADS_DIR.glob("*.pdf") if p.is_file())
    print(f"[rag-diag]   found {len(pdfs)} *.pdf file(s) on disk: "
          f"{[p.name for p in pdfs] if pdfs else '(none)'}")
    for p in pdfs:
        if p.name in known:
            print(f"[rag-diag]   SKIP {p.name} — already in sidecar")
            continue
        try:
            size = p.stat().st_size
            print(f"[rag-diag]   INDEX {p.name} ({size / 1024:.1f} KB)…")
            if size > MAX_PDF_BYTES:
                log_rejected({"type": "pdf_index", "reason": "oversize",
                              "source_name": p.name, "size_bytes": size})
                out.append({"file": p.name, "ok": False,
                            "error": f"PDF exceeds {MAX_PDF_BYTES // (1024*1024)}MB limit."})
                print(f"[rag-diag]     OVERSIZE — skipped")
                continue
            doc = load_pdf(p, filename=p.name, max_pages=MAX_PDF_PAGES)
            print(f"[rag-diag]     parsed: {doc.pages} pages, "
                  f"{len(doc.chunks)} chunks")
            rec = index_pdf(doc, source_name=p.name)
            print(f"[rag-diag]     indexed: id={rec.id}, "
                  f"clean_chunks={rec.chunks_count}")
            out.append({"file": p.name, "ok": True, "id": rec.id,
                        "pages": rec.pages, "chunks": rec.chunks_count})
        except SuspiciousPdfError as e:
            print(f"[rag-diag]     REJECTED for safety: {e}")
            out.append({"file": p.name, "ok": False, "error": str(e)[:200],
                        "rejected_for_safety": True})
        except Exception as e:
            print(f"[rag-diag]     FAILED: {type(e).__name__}: {e}")
            out.append({"file": p.name, "ok": False, "error": str(e)[:200]})
    return out


def delete_pdf(pdf_id: str) -> bool:
    col = _get_collection()
    # Chroma supports metadata `where` filters on `delete`.
    col.delete(where={"pdf_id": pdf_id})
    with _index_lock:
        records = _read_index()
        new_records = [r for r in records if r.get("id") != pdf_id]
        _write_index(new_records)
        return len(new_records) != len(records)


@dataclass
class RetrievedChunk:
    text: str
    pdf_id: str
    filename: str
    page: int
    score: float        # Distance, lower = better with cosine.


# Tokens we DON'T want to repeat as food candidates — generic English
# nutrition vocabulary that's already in most chunks and would skew
# retrieval if boosted. The food-name extractor below filters these.
_NON_FOOD_TOKENS = {
    # Nutrition vocabulary that's already abundant in the chunks; boosting
    # these doesn't help retrieval and just adds noise to logs.
    "much", "many", "what", "does", "have", "tell", "give", "show",
    "calories", "calorie", "kcal", "protein", "vitamin", "vitamins",
    "carb", "carbs", "carbohydrate", "carbohydrates", "fat", "fats",
    "fibre", "fiber", "mineral", "minerals", "nutrient", "nutrients",
    "nutrition", "nutritional", "good", "food", "foods", "diet",
    "from", "your", "with", "this", "that", "they", "them", "there",
    "about", "page", "pages", "chart", "table", "value", "values",
    "amount", "intake", "serving", "portion", "daily", "weekly",
    "please", "would", "could", "should", "tell", "explain", "today",
    # Generic interrogatives + verbs — extending the list keeps "How How
    # How" out of the augmented query when the user's question has no
    # actual food noun. Retrieval-wise harmless either way, but cleaner.
    "how", "why", "when", "where", "which", "who", "the", "and", "but",
    "are", "you", "can", "let", "all", "any", "got", "his", "her", "him",
    "she", "may", "off", "out", "put", "say", "see", "too", "use", "way",
    "yet", "ask", "ate", "eat", "tip", "tips", "more", "less", "best",
    "worst", "list", "show", "what",
}

_FOOD_TOKEN_RX = re.compile(r"\b[A-Za-z]{3,}\b")


def _augment_query_with_food(query: str) -> str:
    """Repeat probable food-name tokens to boost their weight in the
    embedding. Repetition is a cheap version of query reformulation —
    sentence-transformers' embedding shifts toward the repeated terms.

    Examples:
      "How much protein in ragi?"     -> "How much protein in ragi? ragi ragi"
      "calories of biryani"           -> "calories of biryani biryani biryani"
      "nutrition tip"                 -> "nutrition tip"   (nothing to boost)
    """
    tokens = [t for t in _FOOD_TOKEN_RX.findall(query)
              if t.lower() not in _NON_FOOD_TOKENS]
    if not tokens:
        return query
    # The longest non-stopword is usually the food name. If multiple,
    # prefer the one following 'in' / 'of' / 'about' / 'for'.
    m = re.search(
        r"\b(?:in|of|about|for)\s+([A-Za-z]{3,})\b", query, re.IGNORECASE,
    )
    if m and m.group(1).lower() not in _NON_FOOD_TOKENS:
        food = m.group(1)
    else:
        food = max(tokens, key=len)
    return f"{query} {food} {food}"


def retrieve(query: str, *, k: int = 5,
             pdf_id: Optional[str] = None) -> List[RetrievedChunk]:
    """Top-k chunks for `query`. Optional `pdf_id` restricts to one PDF.

    The query is automatically augmented with any food-name token
    repeated twice (see `_augment_query_with_food`) — boosts retrieval
    when the user asks about a specific food. Harmless no-op when no
    food candidate is detected.
    """
    if not query.strip():
        return []
    col = _get_collection()
    if col.count() == 0:
        return []

    augmented = _augment_query_with_food(query)
    where = {"pdf_id": pdf_id} if pdf_id else None
    res = col.query(query_texts=[augmented], n_results=k, where=where)

    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]

    out: List[RetrievedChunk] = []
    for text, meta, dist in zip(docs, metas, dists):
        out.append(RetrievedChunk(
            text=text or "",
            pdf_id=str(meta.get("pdf_id") or ""),
            filename=str(meta.get("filename") or ""),
            page=int(meta.get("page") or 0),
            score=float(dist or 0.0),
        ))
    # Defense-in-depth: re-scan retrieved chunks with the same patterns
    # used at index time. Catches anything indexed before this filter
    # existed AND any pattern tightening since then.
    return filter_chunks_for_retrieval(out)


def has_any_pdfs() -> bool:
    return bool(list_pdfs())
