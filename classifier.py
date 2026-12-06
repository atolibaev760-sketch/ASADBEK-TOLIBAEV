import logging

import httpx

from config import GEMINI_API_KEY

logger = logging.getLogger(__name__)

MODEL = "gemini-2.5-flash"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

SYSTEM_PROMPT = """Sen Telegram postlarini tasniflaysan. Post ISH E'LONI (vakansiya: ishchi/xodim qidirilmoqda, ish taklifi) bo'lsa — faqat YES, aks holda faqat NO deb javob ber.
Post rus, ingliz, o'zbek yoki qoraqalpoq tilida bo'lishi mumkin.
NO: reklama, yangilik, sotuv e'loni, xizmat reklamasi, o'quv kursi, rezyume (ish qidirayotgan odam), shunchaki suhbat.
Faqat bitta so'z qaytar: YES yoki NO."""

# Zaxira: Gemini ishlamasa yoki kalit bo'lmasa oddiy kalit-so'z filtri
_FALLBACK_WORDS = (
    "вакансия", "требуется", "требуются", "ищем", "работа", "зарплата", "оклад",
    "vakansiya", "ish kerak emas", "xodim", "ishchi", "oylik", "maosh", "talab etiladi",
    "jumis", "jumıs", "aksha", "vacancy", "hiring", "job", "salary", "we are looking",
)


def _keyword_fallback(text: str) -> bool:
    # Avval o'zingizning keywords.py faylingiz bo'lsa, shuni urinib ko'ramiz
    try:
        import keywords  # type: ignore

        for name in ("is_job_post", "is_job", "is_vacancy", "matches", "classify"):
            fn = getattr(keywords, name, None)
            if callable(fn):
                return bool(fn(text))
    except Exception:
        pass
    low = text.lower()
    return any(w in low for w in _FALLBACK_WORDS)


async def classify_is_job(text: str) -> bool:
    if not text or not text.strip():
        return False
    if not GEMINI_API_KEY:
        return _keyword_fallback(text)

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                URL,
                headers={
                    "x-goog-api-key": GEMINI_API_KEY,
                    "content-type": "application/json",
                },
                json={
                    "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "contents": [{"role": "user", "parts": [{"text": text[:3000]}]}],
                    "generationConfig": {
                        "temperature": 0,
                        "maxOutputTokens": 10,
                        "thinkingConfig": {"thinkingBudget": 0},
                    },
                },
            )
            resp.raise_for_status()
            data = resp.json()
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        answer = "".join(p.get("text", "") for p in parts).strip().upper()
        return answer.startswith("YES")
    except Exception:
        logger.exception("Gemini klassifikatsiya xatosi, kalit-so'z filtriga o'tildi")
        return _keyword_fallback(text)
