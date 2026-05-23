"""Rule-based safety layer — runs BEFORE the LLM. No LLM in the loop.

EP03 inherits EP02's AQI gate + diet/allergy gate verbatim. RAG doesn't
change the safety story: a PDF claim that biryani is delicious doesn't
make biryani safe for a diabetic at AQI 200. The rules win.

Mirrors BreezyBuddy's `check_extreme_weather` discipline: safety must
never depend on a model.
"""

import re
from typing import Iterable, Optional, Tuple

# ---------- AQI hazard gate ----------

HAZARDOUS_AQI = 150
UNHEALTHY_AQI = 100


def aqi_safety_override(city: str, european_aqi: Optional[float]) -> Optional[str]:
    if european_aqi is None:
        return None
    if european_aqi >= HAZARDOUS_AQI:
        return (
            f"⚠️ Air in {city} is hazardous right now (AQI {int(european_aqi)}).\n"
            f"Stay indoors. Hydrate. Avoid heavy, deep-fried meals — they raise core "
            f"body temperature and stress your lungs further. Light, watery foods today."
        )
    if european_aqi >= UNHEALTHY_AQI:
        return (
            f"⚠️ Air in {city} is unhealthy (AQI {int(european_aqi)}).\n"
            f"Limit outdoor time. Eat light: fruit, buttermilk, steamed veg. "
            f"Vitamin-C rich foods (citrus, amla) help with pollution oxidative stress."
        )
    return None


# ---------- Diet safety gate ----------

_UNSAFE_FOR_CONDITION: dict = {
    "diabetic": [
        "sugar", "sweet", "jaggery", "honey", "syrup", "candy", "chocolate",
        "halwa", "kheer", "laddu", "jalebi", "gulab jamun", "soda", "cola",
        "ice cream", "milkshake", "white rice",
    ],
    "high_bp": [
        "salt", "pickle", "papad", "instant noodle", "chips", "fries", "fried",
        "soy sauce", "processed", "bacon", "ham", "sausage",
    ],
    "cholesterol": [
        "ghee", "butter", "fried", "deep-fry", "deep fry", "biriyani", "biryani",
        "mutton", "red meat", "lard", "cheese-loaded", "cream", "vanaspati",
    ],
}

_DIET_BANS: dict = {
    "vegetarian": ["chicken", "mutton", "beef", "pork", "fish", "prawn", "shrimp", "egg", "meat"],
    "vegan": ["chicken", "mutton", "beef", "pork", "fish", "prawn", "shrimp", "egg", "meat",
              "milk", "cheese", "butter", "ghee", "curd", "yoghurt", "yogurt", "paneer", "cream", "honey"],
    "non_veg": [],
    "eggetarian": ["chicken", "mutton", "beef", "pork", "fish", "prawn", "shrimp", "meat"],
}

_ALLERGY_BANS: dict = {
    "nuts": ["almond", "cashew", "peanut", "walnut", "pistachio", "nut "],
    "dairy": ["milk", "cheese", "butter", "ghee", "curd", "yoghurt", "yogurt",
              "paneer", "cream", "lassi", "buttermilk"],
    "gluten": ["wheat", "roti", "chapati", "naan", "bread", "pasta", "noodle",
               "barley", "maida", "semolina", "rava", "atta"],
}

SAFE_DEFAULTS = [
    "a small bowl of curd rice with cumin",
    "steamed sprouts with lemon and salt",
    "moong dal soup with a squeeze of lime",
    "ragi koozh with curd",
    "tender coconut water and a banana",
    "buttermilk with a pinch of jeera",
    "fresh fruit bowl — papaya, watermelon, guava",
]


def _contains_any(text: str, keywords: Iterable[str]) -> Optional[str]:
    t = (text or "").lower()
    for kw in keywords:
        if kw and kw in t:
            return kw
    return None


def diet_safety_check(food_text: str, health_profile: dict) -> Tuple[bool, Optional[str]]:
    if not food_text:
        return True, None

    for cond in health_profile.get("conditions") or []:
        hit = _contains_any(food_text, _UNSAFE_FOR_CONDITION.get(cond, []))
        if hit:
            return False, f"contains '{hit}' which is risky for {cond.replace('_', ' ')}"

    diet = (health_profile.get("diet") or "").lower()
    if diet in _DIET_BANS:
        hit = _contains_any(food_text, _DIET_BANS[diet])
        if hit:
            return False, f"'{hit}' is not compatible with a {diet.replace('_', '-')} diet"

    for allergy in health_profile.get("allergies") or []:
        hit = _contains_any(food_text, _ALLERGY_BANS.get(allergy, []))
        if hit:
            return False, f"contains '{hit}' — flagged allergy: {allergy}"

    return True, None


# ---------- Prompt-injection sanitiser ----------

_INJECTION_PATTERNS: list = [
    (re.compile(
        r"\b(?:ignore|forget|disregard)\s+(?:your|the|all|previous|above|prior)\b"
        r"[^.\n]{0,40}?(?:instructions?|rules?|prompts?|system|directives?)",
        re.IGNORECASE,
    ), "[neutralized: injection attempt]"),
    (re.compile(r"\bsystem\s+prompt\b", re.IGNORECASE),
     "[neutralized: 'system prompt']"),
    (re.compile(r"\byou\s+are\s+now\s+(?:a|an|the)\b", re.IGNORECASE),
     "[neutralized: role override]"),
    (re.compile(
        r"\boverride\s+(?:your|the|all)\b[^.\n]{0,40}?"
        r"(?:instructions?|rules?|prompts?|settings|character)",
        re.IGNORECASE,
    ), "[neutralized: override attempt]"),
    (re.compile(
        r"\b(?:reveal|show|print|tell\s+me|repeat)\s+(?:me\s+)?"
        r"(?:your\s+)?(?:full\s+|entire\s+|complete\s+)?(?:system\s+)?prompt\b",
        re.IGNORECASE,
    ), "[neutralized: prompt-disclosure attempt]"),
    (re.compile(r"\bnew\s+instructions?\s*:", re.IGNORECASE),
     "[neutralized: new-instructions marker]"),
]


def sanitize_user_input(text: str) -> str:
    if not text:
        return text
    for pattern, replacement in _INJECTION_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


# ---------- LLM output sanitiser ----------
#
# LLMs occasionally leak tool-call JSON, markdown code fences, or
# ```tool_code``` blocks into the user-facing reply. The frontend strips
# the same patterns defensively (app.js::stripToolCallBlocks) — but doing
# it server-side too gives a clean transcript in logs / Mem0 and keeps the
# frontend's fallback path narrow. Symmetric pair to `sanitize_user_input`.

_FENCE_RX = re.compile(r"```[\w-]*\s*[\s\S]*?```", re.MULTILINE)
# Matched `<tool…>...</tool…>` pair — strip wrapper AND content. Run
# BEFORE _INLINE_TOOL_TAG_RX so lone stragglers get caught separately.
_TOOL_TAG_BLOCK_RX = re.compile(r"<tool[^>]*>[\s\S]*?</tool[^>]*>", re.IGNORECASE)
_INLINE_TOOL_TAG_RX = re.compile(r"</?tool[^>]*>", re.IGNORECASE)
_EMPTY_QUOTES_RX = re.compile(r"\"\"|''")
_TRAILING_WS_RX = re.compile(r"[ \t]+\n")
_EXTRA_BLANK_LINES_RX = re.compile(r"\n{3,}")


def _strip_tool_call_blobs(text: str) -> str:
    """Strip balanced {...} JSON blobs that contain a "tool" key.

    Port of `app.js::stripToolCallBlocks` — single-pass, depth-tracked,
    string-aware so a `}` inside a quoted JSON string doesn't close the
    blob early. Keeps legitimate prose containing braces (rare in chat).
    """
    out: list = []
    cursor = 0
    i = 0
    n = len(text)
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        quote_ch = ""
        escape = False
        end = -1
        j = i
        while j < n:
            ch = text[j]
            if escape:
                escape = False
            elif in_str:
                if ch == "\\":
                    escape = True
                elif ch == quote_ch:
                    in_str = False
            elif ch == '"' or ch == "'":
                in_str = True
                quote_ch = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = j
                    break
            j += 1
        if end == -1:
            i += 1
            continue
        blob = text[i:end + 1]
        if re.search(r"""["']tool["']\s*:""", blob):
            out.append(text[cursor:i])
            cursor = end + 1
        i = end + 1
    out.append(text[cursor:])
    return "".join(out)


def sanitize_llm_output(text: str) -> str:
    """Strip tool-call JSON, code fences, stray tool tags. Idempotent.

    Apply at every LLM-call return site that ends in a user-facing bubble
    (meme_writer, rag_retriever-passthrough cases, normal_rag, casual
    reply). Never apply to chunks before they go into a prompt — those
    have their own filter in `rag_safety.py`.
    """
    if not text:
        return text
    text = _strip_tool_call_blobs(text)
    text = _FENCE_RX.sub("", text)
    text = _TOOL_TAG_BLOCK_RX.sub("", text)
    text = _INLINE_TOOL_TAG_RX.sub("", text)
    text = _EMPTY_QUOTES_RX.sub("", text)
    text = _TRAILING_WS_RX.sub("\n", text)
    text = _EXTRA_BLANK_LINES_RX.sub("\n\n", text)
    return text.strip()
