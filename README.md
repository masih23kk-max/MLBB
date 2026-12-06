# MLBB

MLBB is a Telegram bot project with two independent bots sharing a common core:

- **MLBB GUARD** — group moderation and safety.
- **MLBB PLAYER** — group voice/video chat media playback (planned; not implemented).

## Current implementation

- Shared SQLite schema and per-group persistent settings.
- GUARD group registration, welcome messages, admin-only status/toggle commands, reply-based warnings, and optional link deletion.
- Link deletion is disabled by default. Enable it with `/antilink_on` after making the bot an administrator with delete-message permission.
- The moderation implementation is an early MVP, not a complete anti-spam/security product. Test it in a private group before using it in a live community.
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
- Reply to a member's message with `/warn [reason]` to record a warning (admins only).

The bot must be an administrator with permission to delete messages for link removal to work. Group admins are exempt from link deletion.

## Development

Run tests with `python -m unittest discover -s tests -v`.
