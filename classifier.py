import logging

from config import GEMINI_API_KEY
from gemini import generate

logger = logging.getLogger(__name__)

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
        answer = await generate(text[:3000], system=SYSTEM_PROMPT, max_tokens=256)
        return answer.strip().upper().startswith("YES")
    except Exception:
        logger.exception("Gemini klassifikatsiya xatosi, kalit-so'z filtriga o'tildi")
        return _keyword_fallback(text)
