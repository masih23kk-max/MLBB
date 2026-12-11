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
- `/mute`, `/unmute`, `/ban`, `/unban`
- new-member welcome messages and the bot's own membership changes
- automatic text/media moderation filters (forward lock, blocked words, ads, links, spam, media lock)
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

1. Keep the production dependency pin unchanged while validating the migration in the isolated `requirements-aiogram3.txt` environment. The isolated CI job installs aiogram 3.34.0 on Python 3.11 and validates migration components independently.
2. **Shared access adapter started:** `app/group_access_v3.py` implements the aiogram 3 update-middleware callable contract without importing the aiogram 2 adapter. `tests/test_group_access_v3.py` covers allowed/unlisted groups, private chats, channels, callbacks, inline callbacks, edited messages, membership updates, missing group context, and registration on a real aiogram 3 Dispatcher.
3. **GUARD migration started in isolation:** `app/guard_router_v3.py` provides an aiogram 3 Router for `/start`, `/help`, `/guard_status`, `/guard_permissions`, `/guard_stats`, `/modlog`, the settings on/off commands, `/addword`, `/delword`, `/words`, `/warn`, `/warnlimit`, `/warns`, `/clearwarns`, `/mute`, `/unmute`, `/ban`, and `/unban`, plus new-member welcome and bot-membership observers and text/media moderation filters. Its command-level admin check independently verifies the configured group allowlist and Telegram membership, accepts anonymous admin identity only when `sender_chat.id` matches the group, rejects channel-originated sender chats, and fails closed on Telegram API errors. Status, group statistics, and moderation-log reads are scoped to the current group; the moderation log retains its input bounds and UTF-16-safe single-line output. Permission inspection reports Telegram's actual bot role and capabilities. Blocked-word commands use group-scoped storage, validate 60-character input, attribute anonymous-admin actions to the group sender-chat ID, and report audit failures without falsely claiming that the change was rolled back. Warning commands verify the target's live group membership, refuse bots/self/admins/inactive users, preserve per-group warning history and limits, and fail closed when Telegram cannot verify the target role. Mute/unmute preserve exact pre-mute permissions and retain snapshots when Telegram outcomes are ambiguous; ban/unban verify postconditions after ambiguous API responses. Per-target serialization prevents overlapping state changes for the same member. Their output is normalized and bounded by Telegram UTF-16 message units. `tests/test_guard_router_v3.py` covers registration, authorization boundaries, storage reads/writes, output formatting, bounded inputs, audit failures, and Telegram failures. The v3 Router and middleware remain isolated and are not attached to the production GUARD or PLAYER entry point yet.
4. Migrate remaining GUARD callbacks and complete the lifecycle/startup integration while retaining existing authorization checks and moderation semantics.
5. Complete behavior parity review for the isolated PLAYER Router and verify both v3 polling lifecycles under realistic startup/shutdown failures.
6. Replace both executor-based entry points with explicit async polling lifecycle. Confirm shutdown closes each bot session cleanly.
7. Update test fixtures and mocks to aiogram 3 models; do not delete or skip behavior tests to make the suite green.
8. Retire Python 3.8 from CI after the dependency migration; keep Python 3.11+ coverage and add the production-supported version(s).
9. Run the full suite, import checks, and mocked polling startup/shutdown tests. Then perform real Telegram acceptance tests on the VPS before production use.

## Acceptance gate

The migration is incomplete until both bot processes start independently,
all listed handlers are registered, allowlist and admin checks pass, membership
updates still work, all existing behavior tests have equivalent coverage, and
the full CI matrix is green. Live Telegram group-call tests remain a separate
VPS acceptance gate.


## Latest isolated CI validation

- Latest successful push run: #1003 at head `a6a2b643793fe6aa78005c80bb5fcc4ca5060fa6`.
- Main suite: **510 tests passed, 121 skipped** on both Python 3.8 and Python 3.11.
- Isolated aiogram 3.34.0 / Python 3.11 suite: **14 shared-access adapter tests**, **84 GUARD Router tests**, **7 GUARD lifecycle tests**, **22 PLAYER Router tests**, and **7 PLAYER lifecycle tests** passed.
- Skips in the legacy aiogram 2 matrix include tests specifically gated for aiogram 3; those run in the dedicated job.
- Both isolated v3 polling entry points exist and have startup/shutdown tests. Neither is wired into the existing production entry points yet; the production GUARD/PLAYER bots remain on aiogram 2 until the full parity and acceptance gates are met.
