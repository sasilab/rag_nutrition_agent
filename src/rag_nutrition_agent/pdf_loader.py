"""PDF parsing + chunking. PyMuPDF for the lift, simple char-window chunker.

Why PyMuPDF (`pymupdf` / `fitz`):
  - 10x faster than pdfplumber on text-heavy PDFs (calorie tables, food
    pyramids) — the typical EP03 input is exactly that shape.
  - Per-page text extraction is one call: `page.get_text("text")`.
  - Pure Python wheel, no system dependencies on Windows / macOS / Linux.

Why a simple char-window chunker (not LangChain's RecursiveSplitter or
LlamaIndex's NodeParser):
  - Nutrition PDFs are typically short (10-50 pages) and structured around
    food rows. Char windows with overlap recover entire rows reliably.
  - Beginner-readable: the whole chunker is ~30 lines and the logic is
    obvious. No framework abstractions to teach before the RAG pipeline.
  - The 200-line cap per file. A "proper" splitter would push us over.

Trade-off: char-window chunkers can split a sentence mid-clause. For a
nutrition chart this is fine because facts repeat across nearby chunks and
RAG retrieves the top-k — overlap covers the edge cases.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import fitz  # PyMuPDF


# Tuned for nutrition charts: ~800 chars ≈ one food category row + context.
CHUNK_SIZE = 800
CHUNK_OVERLAP = 120


@dataclass
class PdfChunk:
    text: str
    page: int           # 1-indexed page number (matches what humans see in viewers)
    chunk_index: int    # 0-indexed within the PDF, stable across re-indexes


@dataclass
class PdfDocument:
    filename: str
    pages: int
    chunks: List[PdfChunk]


def _chunk_text(text: str, *, size: int = CHUNK_SIZE,
                overlap: int = CHUNK_OVERLAP) -> List[str]:
    """Sliding-window chunker. Returns at least one chunk for any non-empty text."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    out: List[str] = []
    start = 0
    step = max(1, size - overlap)
    while start < len(text):
        end = min(start + size, len(text))
        out.append(text[start:end])
        if end == len(text):
            break
        start += step
    return out


def load_pdf(path: Path | str, *, filename: Optional[str] = None,
             max_pages: Optional[int] = None) -> PdfDocument:
    """Extract per-page text, chunk it, return a PdfDocument.

    Page numbers in the returned chunks are 1-indexed so they match what a
    user sees in their PDF viewer (and what we display in the chat bubble's
    "📄 Page N" citation).

    `max_pages` — if set, raise ValueError when the PDF exceeds it. Used by
    the upload + auto-index paths to refuse abusively large documents
    before any embedding work happens.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"PDF not found: {p}")

    doc = fitz.open(str(p))
    try:
        if max_pages is not None and doc.page_count > max_pages:
            raise ValueError(
                f"PDF has {doc.page_count} pages (max {max_pages}). Refusing to index."
            )
        chunks: List[PdfChunk] = []
        global_idx = 0
        for page_idx in range(doc.page_count):
            page_text = doc[page_idx].get_text("text") or ""
            for piece in _chunk_text(page_text):
                chunks.append(PdfChunk(
                    text=piece.strip(),
                    page=page_idx + 1,
                    chunk_index=global_idx,
                ))
                global_idx += 1
        return PdfDocument(
            filename=filename or p.name,
            pages=doc.page_count,
            chunks=chunks,
        )
    finally:
        doc.close()
