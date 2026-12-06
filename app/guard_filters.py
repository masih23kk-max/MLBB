"""Text normalization and conservative advertisement detection for MLBB GUARD."""
import re

LINK_RE = re.compile(
    r"(https?://|www\.|t\.me/|telegram\.me/|(?<![@\w.-])"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z]{2,63}(?::[0-9]{1,5})?(?:/[^\s]*)?)",
    re.IGNORECASE,
)
PROMOTION_TERMS = (
    "تبلیغ", "فروش", "خرید", "تخفیف", "سفارش", "قیمت ویژه",
    "عضو شو", "جوین شو", "کانال ما", "کد تخفیف",
    "advertisement", "sponsored", "discount", "buy now", "promo code",
)


def normalize_text(value):
    """Normalize Persian/Arabic letter variants and invisible separators."""
    text = (value or "").lower()
    # Normalize common Arabic keyboard variants to their Persian equivalents.
    text = text.translate(str.maketrans({
        "ي": "ی", "ى": "ی", "ئ": "ی",
        "ك": "ک", "ة": "ه", "ۀ": "ه",
        "أ": "ا", "إ": "ا", "ٱ": "ا",
        "ؤ": "و", "ـ": "",
    }))
    # Arabic vowel marks and directional controls should not split a match.
    text = re.sub(r"[\u064b-\u065f\u0670]", "", text)
    text = text.replace("\u200c", " ").replace("\u200f", "").replace("\u200e", "")
    text = re.sub(r"[^0-9a-zآ-ی]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def contains_blocked_word(message, blocked_words):
    normalized = " " + normalize_text(message) + " "
    if normalized == "  ":
        return None
    for word in blocked_words:
        candidate = normalize_text(word)
        if candidate and (" " + candidate + " ") in normalized:
            return word
    return None


def contains_link(message, entities=None):
    """Detect visible URLs and Telegram text links with hidden destinations."""
    if LINK_RE.search(message or ""):
        return True
    return any(
        getattr(entity, "type", None) == "text_link"
        and bool(getattr(entity, "url", None))
        for entity in (entities or [])
    )


def is_advertisement(message, entities=None):
    """Conservative heuristic: a visible/hidden link plus a promotion phrase."""
    text = message or ""
    if not contains_link(text, entities):
        return False
    normalized = " " + normalize_text(text) + " "
    return any(
        (" " + normalize_text(term) + " ") in normalized
        for term in PROMOTION_TERMS
    )



def is_forwarded_message(message):
    """Support the forwarding metadata exposed by aiogram 2.x."""
    return bool(
        getattr(message, "forward_date", None)
        or getattr(message, "forward_from", None)
        or getattr(message, "forward_from_chat", None)
        or getattr(message, "forward_sender_name", None)
    )
