# aiogram 3 migration plan

This document is the implementation checklist for replacing the legacy aiogram
2 adapter. It is not a claim that the migration has been completed.

## Why this is a release blocker

The current dependency is pinned to `aiogram==2.25.1`. The maintainers'
security policy says the 2.x line is no longer maintained. The production
adapter must move to a supported aiogram 3.x release and the production Python
runtime must be Python 3.11 or newer (the current 3.x release line requires
Python >=3.11).

Do not change only the dependency pin. The current bot code uses APIs removed
or redesigned in aiogram 3.

## Files and migration surface

| Current file | aiogram 2 surface | Required aiogram 3 direction |
| --- | --- | --- |
| `app/guard_bot.py` | `Bot`, `Dispatcher`, `executor.start_polling`, `@dispatcher.message_handler`, `@dispatcher.my_chat_member_handler`, `types.ContentTypes`, `aiogram.utils.exceptions` | `Dispatcher` + `Router`, router decorators/filters, `Dispatcher.start_polling(bot)`, current content-type filters and exception imports |
| `app/player_bot.py` | `Bot`, `Dispatcher`, `executor.start_polling`, `@dispatcher.message_handler`, `aiogram.utils.exceptions.TelegramAPIError` | `Router`, aiogram 3 filters, async polling lifecycle and current exception imports |
| `app/group_access.py` | `BaseMiddleware`, `CancelHandler`, `on_pre_process_update`, `on_process_message`, `on_process_my_chat_member` | Rewrite as aiogram 3 outer/inner middleware and/or router filters; explicitly preserve fail-closed allowlist behavior |
| `tests/test_group_access.py` | aiogram 2 middleware lifecycle and cancellation | Rewrite against aiogram 3 update/middleware contracts |
| `tests/test_bot_access.py` | dispatcher registration and access behavior | Exercise both routers and the shared allowlist middleware |
| `tests/test_guard_bot_import.py` | import smoke test | Keep import smoke test and add router-registration assertions |
| `tests/test_guard_handlers.py`, `tests/test_guard_moderation_commands.py`, `tests/test_guard_warning_commands.py`, `tests/test_guard_media_filters.py`, `tests/test_guard_membership.py` | handler behavior | Preserve each behavior test with aiogram 3 message/update fixtures |
| `tests/test_player_admin_identity.py`, `tests/test_player_queue_display.py` | handler behavior | Preserve authorization and output behavior with aiogram 3 fixtures |

## Handler inventory to preserve

GUARD currently registers:
- `/start` and `/help`
- new group members and the bot's own membership changes
- `/guard_status`, `/guard_permissions`, `/guard_stats`, `/modlog`
- settings toggles for guard, links, spam, media, words, ads, forwards and welcome messages
- `/warn`, `/warnlimit`, `/warns`, `/clearwarns`
- `/addword`, `/delword`, `/words`
- text and media moderation filters

PLAYER currently registers:
- `/start` and `/help`
- `/add`, `/queue`, `/remove`, `/skip`, `/clearqueue`, `/playnext`, `/now`, `/volume`
- `/pause`, `/resume`, `/stop`

## Required invariants

1. Keep GUARD and PLAYER as separate bot processes with separate bot tokens.
2. Keep the shared multi-group allowlist fail-closed. Private chats, channels,
   unlisted groups and updates without a resolvable group context must not reach
   group command handlers.
3. Preserve anonymous-admin versus channel-originated `sender_chat` handling.
   A channel post must never inherit admin privileges from a compatibility
   `from_user` field.
4. Preserve authorization checks inside every privileged handler. Middleware is
   defense in depth, not a replacement for command-level admin checks.
5. Preserve `my_chat_member` handling for GUARD and the exact allowed update
   sets used by both bots. Do not silently drop membership events.
6. Keep Telegram API failures handled at the same safety boundaries; do not
   turn a failed admin lookup into an authorization grant.
7. Keep polling startup/shutdown explicit and ensure each bot is started only
   once. Do not share one Dispatcher or bot token between GUARD and PLAYER.
8. Keep database and moderation logic independent of aiogram. The migration
   should be an adapter-layer change wherever possible.

## Implementation sequence

1. Add a dedicated migration branch/commit and update the dependency pin to a
   supported aiogram 3.x version only in that change.
2. Migrate the shared allowlist middleware first and test allowed group,
   unlisted group, private chat, channel post, callback update and membership
   update cases.
3. Introduce a Router for GUARD; move handlers in small groups while retaining
   existing authorization checks and moderation semantics.
4. Introduce a separate Router for PLAYER and migrate its queue/playback
   commands.
5. Replace both executor-based entry points with explicit async polling
   lifecycle. Confirm shutdown closes each bot session cleanly.
6. Update test fixtures and mocks to aiogram 3 models; do not delete or skip
   behavior tests to make the suite green.
7. Retire Python 3.8 from CI after the dependency migration; keep Python 3.11+
   coverage and add the production-supported version(s).
8. Run the full suite, import checks, and mocked polling startup/shutdown tests.
   Then perform real Telegram acceptance tests on the VPS before production use.

## Acceptance gate

The migration is incomplete until both bot processes start independently,
all listed handlers are registered, allowlist and admin checks pass, membership
updates still work, all existing behavior tests have equivalent coverage, and
the full CI matrix is green. Live Telegram group-call tests remain a separate
VPS acceptance gate.
