import logging

from config import GEMINI_API_KEY
from gemini import generate

logger = logging.getLogger(__name__)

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
        out = await generate(text, system=SYSTEM_PROMPT, max_tokens=8192)
        if not out or out.strip().upper() == "SAME":
            return text
        return out
    except Exception:
        logger.exception("Tarjima muvaffaqiyatsiz, asl matn joylanadi")
        return text
