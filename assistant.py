import logging

import httpx

from config import GEMINI_API_KEY

logger = logging.getLogger(__name__)

# Bepul tarifda ishlaydi. Xohlasangiz "gemini-2.5-flash-lite" ham qo'yishingiz mumkin.
MODEL = "gemini-2.5-flash"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"


async def ask_claude(text: str) -> str:
    """Admin bot bilan oddiy yozishganda, har qanday savolga Gemini orqali
    javob qaytaradi (ish e'loni klassifikatsiyasidan mustaqil, alohida).
    Funksiya nomi main.py bilan mos qolishi uchun o'zgartirilmagan."""
    if not GEMINI_API_KEY:
        return "Gemini API kaliti sozlanmagan (GEMINI_API_KEY)."

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                URL,
                headers={
                    "x-goog-api-key": GEMINI_API_KEY,
                    "content-type": "application/json",
                },
                json={
                    "contents": [{"role": "user", "parts": [{"text": text}]}],
                    "generationConfig": {"maxOutputTokens": 1024},
                },
            )
            if resp.status_code >= 400:
                body = (getattr(resp, "text", "") or "")[:300]
                logger.error("Gemini HTTP %s: %s", resp.status_code, body)
                return f"Gemini xatosi (HTTP {resp.status_code}):\n{body}"
            data = resp.json()

        parts = (
            data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        )
        reply = "".join(p.get("text", "") for p in parts).strip()
        return reply or "Javob ololmadim."
    except Exception:
        logger.exception("Gemini API chat so'rovi muvaffaqiyatsiz")
        return "Kechirasiz, hozir javob bera olmadim. Birozdan so'ng qayta urinib ko'ring."
