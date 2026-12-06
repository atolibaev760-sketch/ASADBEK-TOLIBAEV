import hashlib
import re

_URL = re.compile(r"https?://\S+|t\.me/\S+")
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize_text(text: str) -> str:
    """Havola, emoji, tinish belgilari va katta-kichik harf farqini olib tashlaydi."""
    text = _URL.sub(" ", text or "")
    text = _NON_WORD.sub(" ", text.lower())
    return " ".join(text.split())


def content_hash(norm: str) -> str:
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()
