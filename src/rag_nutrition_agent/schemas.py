"""Pydantic models — EP02 shapes + EP03 RAG additions.

EP03 additions are OPTIONAL fields on existing responses:
  - `rag_mode`     ("normal" | "agentic") — echoed back on chat/run/nudge
  - `source_pages` (list[int]) — PDF pages that grounded the answer
PDF-management endpoints get their own request/response models.

All EP03 fields default to safe nulls so EP01 / EP02 clients see them
silently. Frontend feature-detects via /api/health.episode.
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


# ---------- shared sub-shapes (compatible with EP01 / EP02) ----------

class Coords(BaseModel):
    lat: float
    lon: float
    country: str = ""


class Weather(BaseModel):
    temp_c: Optional[float] = None
    feels_like_c: Optional[float] = None
    humidity_pct: Optional[float] = None
    wind_kmh: Optional[float] = None
    precip_mm: Optional[float] = None


class Pollution(BaseModel):
    european_aqi: Optional[float] = None
    pm2_5: Optional[float] = None
    pm10: Optional[float] = None
    no2: Optional[float] = None
    o3: Optional[float] = None
    co: Optional[float] = None


RagMode = Literal["normal", "agentic"]


# ---------- /api/run ----------

class RunRequest(BaseModel):
    city: str = Field(..., min_length=1, max_length=80, example="Chennai")
    rag_mode: Optional[RagMode] = None       # default resolved from prefs


class RunResponse(BaseModel):
    city: str
    coords: Optional[Coords] = None
    weather: Weather
    pollution: Pollution
    aqi_level: str
    meme: str
    kind: str = "chat"
    feedback_enabled: bool = True
    tip_id: Optional[str] = None
    swap_reason: Optional[str] = None
    # EP03 additions
    rag_mode: Optional[RagMode] = None
    source_pages: List[int] = []


# ---------- /api/chat ----------

class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=400)
    rag_mode: Optional[RagMode] = None       # default resolved from prefs


class ChatResponse(BaseModel):
    message: str
    kind: str
    intent_source: Optional[str] = None
    city: Optional[str] = None
    coords: Optional[Coords] = None
    weather: Optional[Weather] = None
    pollution: Optional[Pollution] = None
    aqi_level: Optional[str] = None
    feedback_enabled: bool = False
    tip_id: Optional[str] = None
    swap_reason: Optional[str] = None
    # EP03 additions
    rag_mode: Optional[RagMode] = None
    source_pages: List[int] = []


# ---------- /api/feedback ----------

class FeedbackRequest(BaseModel):
    food: str = Field(..., min_length=1, max_length=200)
    signal: Literal["up", "down", "skip"]
    tip_id: Optional[str] = None
    city: Optional[str] = None


# ---------- /api/test-llm and geocode ----------

class TestLLMRequest(BaseModel):
    provider: str
    model: str = ""
    api_key: str = ""
    base_url: str = ""


class GeocodeRequest(BaseModel):
    city: str


# ---------- /api/pdfs ----------

class PdfRecordOut(BaseModel):
    id: str
    filename: str
    pages: int
    chunks_count: int
    uploaded_at: float


class UploadResponse(BaseModel):
    id: str
    filename: str
    pages: int
    chunks_count: int


# ---------- helpers ----------

def aqi_band(aqi: Optional[float]) -> str:
    """European AQI band per EEA. >100 is the safety threshold."""
    if aqi is None:
        return "unknown"
    if aqi < 20:
        return "good"
    if aqi < 40:
        return "fair"
    if aqi < 60:
        return "moderate"
    if aqi < 80:
        return "poor"
    if aqi < 100:
        return "very_poor"
    return "extremely_poor"
