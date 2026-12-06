import os


def _int(name: str, default: int = 0) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


API_ID = _int("API_ID")
API_HASH = os.getenv("API_HASH", "")
SESSION_STRING = os.getenv("SESSION_STRING", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
DEST_CHANNEL = os.getenv("DEST_CHANNEL", "")

# ADMIN_IDS="123456,789012" ko'rinishida (vergul bilan)
ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()
}

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
