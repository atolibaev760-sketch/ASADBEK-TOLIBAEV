import os
import re

# Telefon raqami bo'lmasa ham @username bor postlarni o'tkazish uchun Railway'da
# ALLOW_USERNAME_ONLY=1 qo'ying. Standart: faqat telefon raqami bor postlar o'tadi.
ALLOW_USERNAME_ONLY = os.getenv("ALLOW_USERNAME_ONLY", "0").strip().lower() in ("1", "true", "yes")

# Raqam bo'lagi: +998 90 123 45 67, 99 680 6464, + 970126644, 90-123-45-67 ...
_PHONE_RUN = re.compile(r"(?<!\d)(?:\+[ \t]?)?\d[\d \t\-().]{6,20}\d(?!\d)")
_USERNAME = re.compile(r"(?<![\w@])@[A-Za-z][A-Za-z0-9_]{4,}")


def has_phone(text: str) -> bool:
    for m in _PHONE_RUN.finditer(text or ""):
        digits = re.sub(r"\D", "", m.group(0))
        if digits.endswith("000000"):          # "500 000 000" kabi maosh, telefon emas
            continue
        if len(digits) in (9, 12):             # 901234567 yoki 998901234567
            return True
        if len(digits) in (10, 11) and digits[0] in "078":   # 8 90..., 0 90...
            return True
    return False


def has_username(text: str) -> bool:
    return bool(_USERNAME.search(text or ""))


# Aniq zararli / 18+ / aldamchi reklama belgilari (Gemini'dan oldin, tez filtr)
_BLOCKED = (
    "bodi massaj", "body massage", "bodymassage", "erotik", "erotic", "intim",
    "eskort", "escort", "lyubboy", "lyubov xizmet", "xizmet turi bar",
    "секс", "sex", "porn", "порно", "проститу", "эскорт", "интим", "эротик",
    "casino", "kazino", "казино", "1xbet", "stavka", "ставк", "букмекер",
    "crypto", "cripto", "kripto", "крипто", "binance", "forex", "форекс",
    "наркот", "narkotik", "pul tabiw", "pul topish", "быстрый заработок",
    "заработок на телефоне", "ставки на спорт",
)


def blocked_reason(text: str):
    low = (text or "").lower()
    for w in _BLOCKED:
        if w in low:
            return f"taqiqlangan so'z: {w}"
    return None


def prefilter(text: str):
    """(o'tdimi, sabab). Gemini'dan OLDIN ishlaydi, shuning uchun limitni ham tejaydi."""
    r = blocked_reason(text)
    if r:
        return False, r
    if has_phone(text):
        return True, ""
    if ALLOW_USERNAME_ONLY and has_username(text):
        return True, ""
    return False, "aloqa raqami yo'q"
