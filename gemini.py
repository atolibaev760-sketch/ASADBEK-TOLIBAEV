import logging
import os

import httpx

from config import GEMINI_API_KEY

logger = logging.getLogger(__name__)

URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"

# Railway'da GEMINI_MODEL o'zgaruvchisi bilan birinchi modelni o'zgartirish mumkin.
# Model topilmasa (404), keyingisi sinab ko'riladi.
_MODELS = []
for _m in (
    os.getenv("GEMINI_MODEL"),
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
    "gemini-flash-latest",
):
    if _m and _m not in _MODELS:
        _MODELS.append(_m)


class GeminiError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


async def generate(text: str, system: str = None, max_tokens: int = 1024) -> str:
    """Gemini'ga so'rov yuboradi va javob matnini qaytaradi. Xatoda GeminiError."""
    payload = {
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {"maxOutputTokens": max_tokens},
    }
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}

    last = GeminiError(0, "model sozlanmagan")
    async with httpx.AsyncClient(timeout=60.0) as client:
        for model in list(_MODELS):
            resp = await client.post(
                URL.format(model),
                headers={
                    "x-goog-api-key": GEMINI_API_KEY,
                    "content-type": "application/json",
                },
                json=payload,
            )
            if resp.status_code == 404:
                logger.warning("Gemini modeli topilmadi: %s, keyingisi sinaladi", model)
                last = GeminiError(404, f"model topilmadi: {model}")
                continue
            if resp.status_code >= 400:
                body = (getattr(resp, "text", "") or "")[:300]
                logger.error("Gemini HTTP %s (%s): %s", resp.status_code, model, body)
                raise GeminiError(resp.status_code, body)

            if _MODELS[0] != model:  # ishlagan modelni keyingi safar birinchi sinaymiz
                _MODELS.remove(model)
                _MODELS.insert(0, model)
            data = resp.json()
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts).strip()
    raise last
