import logging

import httpx

from config import GEMINI_API_KEY

logger = logging.getLogger(__name__)

MODEL = "gemini-2.5-flash"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

# Tarjima qaysi yozuvda chiqishi: "Latin" yoki "Cyrillic"
OUTPUT_SCRIPT = "Latin"

SYSTEM_PROMPT = f"""Sen Telegramdagi ish e'lonlarini qoraqalpoq tiliga tarjima qiladigan tarjimonsan.

QOIDALAR:
1. Agar matn allaqachon qoraqalpoq tilida yozilgan bo'lsa (kirill yoki lotin yozuvida, farqi yo'q) — faqat bitta so'z qaytar: SAME
2. Agar matn rus, ingliz yoki o'zbek tilida bo'lsa — qoraqalpoq tiliga ({OUTPUT_SCRIPT} yozuvida) tarjima qil.
3. Matn aralash bo'lsa (masalan, asosiy qismi qoraqalpoqcha, bir-ikki jumla ruscha) — faqat qoraqalpoqcha bo'lmagan qismlarni tarjima qil, qolganini o'zgartirma.
4. Telefon raqamlari, @username, havolalar, narxlar/maoshlar, kompaniya nomlari, emoji va matn formatlashini (qator tashlash, ro'yxat belgilari) aynan saqla.
5. Hech qanday izoh, kirish yoki qo'shimcha so'z yozma — faqat tayyor matnning o'zini yoki SAME ni qaytar."""


async def to_karakalpak(text: str) -> str:
    """Ru/En/Uz matnni qoraqalpoqchaga tarjima qiladi. Matn allaqachon
    qoraqalpoqcha bo'lsa yoki xatolik bo'lsa — asl matnni qaytaradi."""
    if not text.strip() or not GEMINI_API_KEY:
        return text

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                URL,
                headers={
                    "x-goog-api-key": GEMINI_API_KEY,
                    "content-type": "application/json",
                },
                json={
                    "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "contents": [{"role": "user", "parts": [{"text": text}]}],
                    "generationConfig": {
                        "temperature": 0.2,
                        "maxOutputTokens": 4096,
                        "thinkingConfig": {"thinkingBudget": 0},
                    },
                },
            )
            resp.raise_for_status()
            data = resp.json()

        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        out = "".join(p.get("text", "") for p in parts).strip()
        if not out or out.upper() == "SAME":
            return text
        return out
    except Exception:
        logger.exception("Tarjima muvaffaqiyatsiz, asl matn joylanadi")
        return text
