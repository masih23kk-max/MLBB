# MLBB

MLBB is a Telegram bot project with two independent bots sharing a small common core:

- **MLBB GUARD** — group moderation and safety.
- **MLBB PLAYER** — group voice/video chat media playback (planned; not yet implemented).

## Project status

This repository currently contains the initial Python scaffold only. The moderation rules, persistent settings UI, queues, and live media streaming are not implemented yet. In particular, ordinary Telegram Bot API polling does **not** provide live voice-chat/video-chat streaming by itself; that part requires a separately designed and tested implementation.

## Requirements

- Python 3.8+
- Telegram bot tokens created with [@BotFather](https://t.me/BotFather)
- Dependencies in `requirements.txt`

## Setup

1. Create a virtual environment.
2. Install dependencies: `pip install -r requirements.txt`
3. Copy `.env.example` to `.env`.
4. Put each bot token in its matching environment variable. Keep `.env` private; never commit real tokens.
5. Start one bot at a time:

   - GUARD: `python -m app.guard_bot`
   - PLAYER: `python -m app.player_bot`

Both bots use the same SQLite database path configured by `DATABASE_PATH`.

## Configuration

See `.env.example`. The two bot tokens are independent:
- `GUARD_BOT_TOKEN`
- `PLAYER_BOT_TOKEN`

## Development principles

- Keep GUARD and PLAYER independently runnable.
- Put shared configuration and persistence in the common core.
- Never log bot tokens or other secrets.
- Validate permissions before performing moderation actions.
- Do not advertise voice/video playback as available until it has been implemented and tested end-to-end.
