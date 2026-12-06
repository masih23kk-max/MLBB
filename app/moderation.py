"""Pure helpers for MLBB GUARD moderation commands."""
import re

_DURATION_TOKEN = re.compile(r"(\d+)([mhd])", re.IGNORECASE)
_DURATION_UNITS = {"m": 60, "h": 3600, "d": 86400}
MIN_MUTE_SECONDS = 60
MAX_MUTE_SECONDS = 30 * 86400


def parse_duration(value):
    """Parse compact durations such as 10m, 2h, 1d, or 1h30m."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().lower()
    position = 0
    total = 0
    for match in _DURATION_TOKEN.finditer(text):
        if match.start() != position:
            return None
        amount = int(match.group(1))
        if amount <= 0:
            return None
        total += amount * _DURATION_UNITS[match.group(2).lower()]
        position = match.end()
    if position != len(text) or total < MIN_MUTE_SECONDS or total > MAX_MUTE_SECONDS:
        return None
    return total

def build_unmute_permissions(default_permissions):
    """Return member send permissions matching the group's current defaults.

    None means Telegram did not provide the group's defaults; callers must
    fail closed rather than granting every permission.
    """
    if default_permissions is None:
        return None

    fields = (
        "can_send_messages",
        "can_send_media_messages",
        "can_send_polls",
        "can_send_other_messages",
        "can_add_web_page_previews",
    )
    return {
        field: bool(getattr(default_permissions, field, False))
        for field in fields
    }
