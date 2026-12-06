# MLBB

MLBB is a Telegram bot project with two independent bots sharing a common core:

- **MLBB GUARD** — group moderation and safety.
- **MLBB PLAYER** — group voice/video chat media playback (planned; not implemented).

## Current implementation

- Shared SQLite schema and per-group persistent settings, including a configurable warning threshold (default: 3).
- GUARD group registration, welcome messages, admin-only status/toggle commands, reply-based warnings, and optional link deletion.
- Optional anti-spam checks for repeated messages and rapid message bursts. The initial flood threshold is the seventh message within ten seconds; identical messages within thirty seconds are treated as duplicates. Admins are exempt.
- Optional media lock for photos, videos, documents, animations, stickers, voice/audio messages, and video notes. Admins are exempt.
- Anti-link, anti-spam, and media lock are disabled by default and can be configured independently in each group.
- Moderation is an early MVP, not a complete anti-spam/security product. Test it in a private group before using it in a live community.
- PLAYER currently has only its independent startup scaffold. Telegram Bot API polling alone does not provide live voice/video-chat streaming; that feature needs a separately designed and end-to-end tested implementation.

## Requirements and setup

- Python 3.8+
- Install dependencies: `pip install -r requirements.txt`
- Copy `.env.example` to `.env` and set `GUARD_BOT_TOKEN` and/or `PLAYER_BOT_TOKEN` locally. Never commit real tokens.
- Start GUARD: `python -m app.guard_bot`
- Start PLAYER: `python -m app.player_bot`

Both bots use the shared SQLite database configured by `DATABASE_PATH`.

## GUARD commands

- `/guard_status` — show group settings (admins only).
- `/guard_on`, `/guard_off` — enable or disable moderation (admins only).
- `/antilink_on`, `/antilink_off` — enable or disable link deletion (admins only).
- `/antispam_on`, `/antispam_off` — enable or disable anti-spam (admins only).
- `/medialock_on`, `/medialock_off` — enable or disable media lock (admins only).
- Reply to a member's message with `/warn [reason]` to record a warning (admins only).\n- Reply with `/warns` to view warning history, or `/clearwarns` to clear it (admins only).\n- `/warnlimit 3` sets the group's warning threshold (allowed range: 2–10). Reaching the threshold is reported to admins; automatic muting is intentionally not enabled yet.

Reply to a member with /mute 10m to restrict sending for a duration from 1 minute to 30 days; combined values such as 1h30m are supported. Reply with /unmute to restore standard message permissions. Only group admins can use these commands. The bot must have Telegram's Restrict members permission. Bots and group admins cannot be targeted, and successful actions are recorded in the moderation log.\n\nThe bot must be an administrator with permission to delete messages for deletion features to work. Group admins are exempt from automated deletion.

## Development

Run tests with `python -m unittest discover -s tests -v`.
