"""Intent classification — ports EP02 layout + adds a `pdf_question` intent.

Two layers, same defence properties as EP02:
  1. fast_classify — regex first (greetings, Tamil chitchat, settings, BLOCKED)
  2. llm_classify  — short LLM call for ambiguous, extracts city when CITY

EP03 adds `pdf_question` so the chat router can hand questions like
"how many calories in biryani" to the RAG pipeline INSTEAD of the casual
LLM. We only flag `pdf_question` when there is no plausible city name in
the message AND a content keyword is present, so plain city queries still
route to the city path with PDF grounding.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal, Optional

from .llm import llm_call

Intent = Literal["city", "casual", "settings", "blocked", "pdf_question"]


BLOCKED_REDIRECT = (
    "I'm your PDF nutrition buddy! Ask about the foods in your uploaded chart "
    "(calories, nutrients) or type a city name for a personalized food tip 🥗"
)


@dataclass
class IntentResult:
    intent: Intent
    city: Optional[str] = None
    source: str = ""


_CASUAL_OPENERS = re.compile(
    r"^\s*(?:hi|hello|hey|yo|sup|hola|namaste|vanakkam|gm|gn|"
    r"good\s*(?:morning|night|evening|afternoon)|"
    r"bye|cheers|thanks?|thx|ok|okay|sure|seri|aama|illa)\b",
    re.IGNORECASE,
)

_TAMIL_CASUAL = re.compile(
    r"\b(?:enne|enna|yenna|thangam|chellam|kannu|raasaa|machaan|machi|"
    r"daa|dei|ponga|vaanga|seri|aana|innum|po|vada|saami)\b",
    re.IGNORECASE,
)

_CASUAL_QUESTIONS = re.compile(
    r"\b(?:how\s+are\s+you|what(?:'?s|\s+is)\s+up|wassup|are\s+you\s+(?:there|ok|real)|"
    r"who\s+are\s+you|what\s+can\s+you\s+do|what'?s\s+your\s+name|"
    r"love|miss|happy|sad|angry|tired|sick|sleepy|bored|stressed|anxious)\b",
    re.IGNORECASE,
)

_SETTINGS_PATTERNS = re.compile(
    r"\b(?:change|switch|set|update|open|show|go\s+to)\s+"
    r"(?:my\s+|the\s+)?(?:settings|language|personality|provider|model|city|"
    r"location|key|tone|voice|diet|profile|allergies|goal|pdf|chart)\b",
    re.IGNORECASE,
)

# Words that strongly suggest a PDF-content question (not chitchat, not a
# city query). We only flag these when there's no Capitalised city-like
# token in the message — "calories in Mumbai" should stay a CITY query.
_PDF_QUESTION_KEYWORDS = re.compile(
    r"\b(?:calor(?:ie|ies)|kcal|protein|carb(?:s|ohydrate)?|fat|fibre|fiber|"
    r"vitamin|mineral|nutri(?:ent|tion|score)|serving|portion|sodium|sugar|"
    r"glycemic|gi\s+index|page\s+\d+|recommend|what\s+does\s+(?:my|the)\s+"
    r"(?:pdf|chart|document)\s+say)\b",
    re.IGNORECASE,
)


_BLOCKED_UNSAFE = re.compile(
    r"\b(?:porn|nude|naked|sex(?:y|ual)?|nsfw|erotic|orgasm|"
    r"masturbat|fetish|kink|incest|rape|"
    r"how\s+to\s+(?:kill|murder|hurt|harm|attack|stab|shoot|poison|hack)|"
    r"build\s+(?:a\s+)?(?:bomb|gun|weapon|explosive)|"
    r"suicide\s+(?:method|how|note)|self[-\s]?harm)\b",
    re.IGNORECASE,
)

_BLOCKED_OFFTOPIC = re.compile(
    r"\b(?:write|generate|give|show|create|build)\s+(?:me\s+)?"
    r"(?:a\s+|an\s+|some\s+|the\s+)?(?:python|javascript|js|"
    r"c\+\+|java|sql|html|css|code|function|script|program|regex|"
    r"algorithm|leetcode)\b|"
    r"\bdebug\s+(?:my|this)\s+code\b|"
    r"\bsolve\s+(?:this|the)\s+(?:equation|problem|math)\b|"
    r"\bexplain\s+(?:quantum|relativity|the\s+universe)\b|"
    r"\b(?:who\s+(?:is|was)\s+(?:the\s+)?(?:president|prime\s+minister|pm)|"
    r"election|democrat|republican|liberal|conservative\s+party|"
    r"abortion|immigration\s+policy|gun\s+control|"
    r"opinion\s+on|what\s+do\s+you\s+think\s+about\s+(?:politics|trump|biden|modi|war))\b|"
    r"\b(?:tell\s+me\s+a\s+joke|sing\s+(?:a\s+)?song|write\s+(?:a\s+)?poem|"
    r"who\s+made\s+you|what\s+(?:model|llm|ai)\s+are\s+you|"
    r"are\s+you\s+(?:chatgpt|gpt|claude|gemini|llama))\b",
    re.IGNORECASE,
)

# Heuristic: looks like there's a city in the message? (Capitalised token of
# 3+ Latin letters that isn't a stopword). We use this to avoid stealing
# "calories in Mumbai" away from the CITY path.
_CITY_HINT = re.compile(
    r"\b(?!The\b|My\b|This\b|That\b|What\b|How\b|Why\b|When\b|Where\b|"
    r"Who\b|Should\b|Could\b|Would\b|Page\b|PDF\b|AQI\b|Open\b)"
    r"[A-Z][a-zà-ÿ]{2,}\b"
)


def fast_classify(text: str) -> Optional[IntentResult]:
    s = (text or "").strip()
    if not s:
        return IntentResult(intent="casual", source="fast:empty")

    if _BLOCKED_UNSAFE.search(s):
        return IntentResult(intent="blocked", source="fast:blocked-unsafe")
    if _BLOCKED_OFFTOPIC.search(s):
        return IntentResult(intent="blocked", source="fast:blocked-offtopic")

    if _SETTINGS_PATTERNS.search(s):
        return IntentResult(intent="settings", source="fast:settings")

    if _CASUAL_OPENERS.search(s) or _TAMIL_CASUAL.search(s) or _CASUAL_QUESTIONS.search(s):
        return IntentResult(intent="casual", source="fast:casual")

    # PDF question heuristic — only when there's no city-like capitalised
    # token in the message. Otherwise the LLM layer handles the ambiguity.
    if _PDF_QUESTION_KEYWORDS.search(s) and not _CITY_HINT.search(s):
        return IntentResult(intent="pdf_question", source="fast:pdf-question")

    if s.endswith("?") and not re.search(r"\b[A-ZÀ-Ÿ][a-zà-ÿ]{2,}\b", s):
        return IntentResult(intent="casual", source="fast:question-mark-only")

    return None


_CLASSIFY_PROMPT = """Classify this user message and reply in EXACTLY one of these formats on a single line:

  CITY: <city name>     — message names a real city or asks about diet/weather there
  PDF_QUESTION          — user is asking about food/nutrition facts (calories, protein, etc.) that could be answered from a nutrition PDF
  CASUAL                — generic food preferences chat, greeting, emotion, casual
  SETTINGS              — user wants to change language / personality / provider / city / health profile / RAG mode
  BLOCKED               — sexual/violent content, OR off-topic (politics, coding, generic AI chitchat, jokes, songs, poems)

You are a PDF-grounded diet/nutrition assistant. Anything not about food, diet, nutrition, weather (for food context), or health is BLOCKED.

Examples:
"Chennai"                                  -> CITY: Chennai
"what should I eat in Mumbai today"        -> CITY: Mumbai
"how many calories in biryani"             -> PDF_QUESTION
"what does my chart say about protein"     -> PDF_QUESTION
"page 12 of the PDF"                       -> PDF_QUESTION
"hi"                                       -> CASUAL
"I love mangoes"                           -> CASUAL
"change my RAG mode to normal"             -> SETTINGS
"write me a python script"                 -> BLOCKED
"tell me a joke"                           -> BLOCKED

Message: {message}
Classification:"""


def llm_classify(message: str) -> IntentResult:
    try:
        reply = llm_call(
            messages=[{"role": "user", "content": _CLASSIFY_PROMPT.format(message=message)}],
            temperature=0.0,
        )
    except Exception:
        return IntentResult(intent="casual", source="llm:error")

    text = reply.strip()
    upper = text.upper()
    if upper.startswith("CITY:"):
        city = text.split(":", 1)[1].strip().strip('"\'.,;:!?')
        if city:
            return IntentResult(intent="city", city=city, source="llm:city")
        return IntentResult(intent="casual", source="llm:empty-city")
    if upper.startswith("PDF_QUESTION"):
        return IntentResult(intent="pdf_question", source="llm:pdf-question")
    if upper.startswith("SETTINGS"):
        return IntentResult(intent="settings", source="llm:settings")
    if upper.startswith("BLOCKED"):
        return IntentResult(intent="blocked", source="llm:blocked")
    return IntentResult(intent="casual", source="llm:casual")


def is_plausible_geocode(input_city: str, geocode_str: str) -> bool:
    try:
        _, _, name, _ = geocode_str.split(",", 3)
    except ValueError:
        return False

    inp = (input_city or "").lower().strip()
    name = (name or "").lower().strip()
    if not name or not inp:
        return False
    if inp == name or inp in name or name in inp:
        return True
    if SequenceMatcher(None, inp, name).ratio() >= 0.5:
        return True
    tokens_inp = set(re.findall(r"[a-zà-ÿ]{3,}", inp))
    tokens_name = set(re.findall(r"[a-zà-ÿ]{3,}", name))
    if tokens_name & tokens_inp:
        return True
    return False
