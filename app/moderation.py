"""Pure helpers for MLBB GUARD moderation commands."""
import re

_DURATION_TOKEN = re.compile(r"(\\d+)([mhd])", re.IGNORECASE)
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
    previous_unit_rank = 4
    for match in _DURATION_TOKEN.finditer(text):
        if match.start() != position:
            return None
        unit = match.group(2).lower()
        unit_rank = {"d": 3, "h": 2, "m": 1}[unit]
        # Require each unit at most once and in descending order (e.g. 1h30m).
        if unit_rank >= previous_unit_rank:
            return None
        try:
            amount = int(match.group(1))
        except ValueError:
            # Python 3.11+ can reject extremely long decimal strings.
            return None
        if amount <= 0:
            return None
        total += amount * _DURATION_UNITS[unit]
        if total > MAX_MUTE_SECONDS:
            return None
        previous_unit_rank = unit_rank
        position = match.end()
    if position != len(text) or total < MIN_MUTE_SECONDS:
        return None
    return total


def build_unmute_permissions(default_permissions):
    """Return member send permissions matching the group's current defaults.

    Prefer Bot API 6.5+ granular media permissions. Fall back to the legacy
    can_send_media_messages field for older Telegram responses. None means
    Telegram did not provide the group's defaults; callers must fail closed.
    """
    if default_permissions is None:
        return None

    fields = (
        "can_send_messages",
        "can_send_polls",
        "can_send_other_messages",
        "can_add_web_page_previews",
    )
    base_values = {
        field: getattr(default_permissions, field, None)
        for field in fields
    }
    if any(value is None for value in base_values.values()):
        return None
    result = {field: bool(value) for field, value in base_values.items()}

    granular_media_fields = (
        "can_send_audios",
        "can_send_documents",
        "can_send_photos",
        "can_send_videos",
        "can_send_video_notes",
        "can_send_voice_notes",
    )
    granular_values = {
        field: getattr(default_permissions, field, None)
        for field in granular_media_fields
    }
    if any(value is not None for value in granular_values.values()):
        # A partial modern permission object is unsafe: omitted fields must
        # never be guessed as allowed or silently dropped during unmute.
        if any(value is None for value in granular_values.values()):
            return None
        result.update({
            field: bool(value)
            for field, value in granular_values.items()
        })
    else:
        legacy_media = getattr(default_permissions, "can_send_media_messages", None)
        if legacy_media is None:
            return None
        result["can_send_media_messages"] = bool(legacy_media)

    return result
