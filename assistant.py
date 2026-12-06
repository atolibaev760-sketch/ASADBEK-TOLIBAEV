import logging

from config import GEMINI_API_KEY
from gemini import GeminiError, generate

logger = logging.getLogger(__name__)


async def ask_claude(text: str) -> str:
    """Admin bot bilan oddiy yozishganda, har qanday savolga Gemini orqali
    javob qaytaradi. Funksiya nomi main.py bilan mos qolishi uchun o'zgartirilmagan."""
    if not GEMINI_API_KEY:
        return "Gemini API kaliti sozlanmagan (GEMINI_API_KEY)."
    try:
        reply = await generate(text, max_tokens=2048)
        return reply or "Javob ololmadim."
    except GeminiError as e:
        logger.error("Gemini xatosi: %s", e)
        return f"Gemini xatosi (HTTP {e.status}):\n{e.body}"
    except Exception:
        logger.exception("Gemini chat so'rovi muvaffaqiyatsiz")
        return "Kechirasiz, hozir javob bera olmadim. Birozdan so'ng qayta urinib ko'ring."
