# aiogram 3 migration plan and status

## Goal

Move GUARD and PLAYER from aiogram 2 to aiogram 3 without changing their
moderation, queue, authorization, or group-isolation behavior. The migration
is staged so the existing aiogram 2 modules remain available for regression
tests and rollback reference until live VPS acceptance is complete.

## Compatibility and dependencies

- The legacy requirements.txt remains pinned to aiogram 2.25.1 for the
  existing regression matrix. It is not the dependency set for the migrated
  deployment.
- requirements-aiogram3.txt pins aiogram 3.34.0 and python-dotenv.
  aiogram 3.34.0 requires Python 3.11 or newer.
- requirements-player.txt contains the separate PyTgCalls/Telethon runtime
  dependency for the live-call engine.
- The production virtual environment must use Python 3.11+ and install
  requirements-aiogram3.txt plus requirements-player.txt. Do not install the
  legacy requirements.txt into that environment.
- The CI matrix still runs the legacy suite on Python 3.8 and Python 3.11.
  The dedicated aiogram 3.34.0 / Python 3.11 job runs the migrated routers and
  lifecycle suites. Retire the Python 3.8 legacy leg when the dependency
  switch is formally finalized.

## Migrated GUARD surface

app/guard_router_v3.py contains the isolated aiogram 3 Router. The full
legacy command set has been compared with the v3 command set; no command names
are missing. An AST-based regression test now compares every command decorator in both legacy modules against the corresponding v3 Router and checks that the GUARD membership/text/media routes remain registered.

- Basic and read-only commands: /start, /help, /guard_status,
  /guard_permissions, /guard_stats, /modlog.
- Settings: all existing on/off commands for GUARD, anti-link, anti-spam,
  media lock, word filter, ad filter, forward lock, and welcome.
- Blocked words: /addword, /delword, /words.
- Warnings: /warn, /warnlimit, /warns, /clearwarns.
- Moderation: /mute, /unmute, /ban, /unban.

The Router also handles human-only new-member welcomes, the bot's own
my_chat_member updates, text moderation, and media/caption moderation
(forward lock, word/ad/link filters, media lock, and anti-spam).

Security and behavior retained in the v3 implementation:

- The update middleware and each privileged command independently enforce
  the configured group allowlist.
- Admin commands fail closed when Telegram cannot verify an administrator.
  Anonymous group admins are accepted only when sender_chat.id equals the
  group ID; channel-originated senders cannot inherit a compatibility user.
- Automatic moderation distinguishes verified admin, verified non-admin, and
  unknown sender roles. If Telegram's admin lookup is unavailable, the result
  is explicitly `None` (unknown), not `True` (admin); destructive auto-
  moderation skips the message rather than risking deletion of an admin's
  message. Admin-only commands continue to fail closed.
- Moderation is serialized per group/target. Mute snapshots the exact
  pre-mute permissions; unmute restores only that snapshot and retains it when
  Telegram's outcome is uncertain. Ban/unban verify postconditions after
  ambiguous API responses.
- Audit failures are reported truthfully. Untrusted log and word-list output
  is normalized and bounded by Telegram UTF-16 message limits.
- Storage reads and writes remain scoped to the current group.

## Migrated PLAYER surface

app/player_router_v3.py contains the isolated aiogram 3 Router. Its command
set matches the legacy PLAYER command set:

/start, /help, /add, /queue, /remove, /skip, /clearqueue,
/playnext, /now, /volume, /pause, /resume, and /stop.

Queue and playback state remain group-scoped. The Router keeps queue limits,
admin checks, title normalization, and storage failure handling. The live
MTProto/WebRTC engine remains a separate process in app/player_service.py.

## Isolated polling runtimes

- app/guard_bot_v3.py builds a dedicated Dispatcher, attaches
  AllowedGroupMiddleware, includes only the GUARD Router, clears pending
  webhook updates, polls only message and my_chat_member, and closes its
  bot session in a finally block.
- app/player_bot_v3.py does the same for PLAYER with its own token, Router,
  and message update allowlist.
- The systemd templates now target app.guard_bot_v3 and app.player_bot_v3.
  The live-call service remains a separate process.
- The legacy app.guard_bot and app.player_bot modules remain available for
  regression testing and rollback reference. No live VPS has been switched;
  deployment still requires the acceptance gate below.

## Latest CI validation

Latest successful push run: **#1128**, head
`b77442fd9e73f06017c9b1b20bd93ce3c4fe7103`.

- Legacy regression suite: **542 tests passed, 127 version-gated skips** on
  both Python 3.8 and Python 3.11.
- Isolated aiogram 3.34.0 / Python 3.11: **139 tests passed** across the
  shared-access adapter, GUARD Router/lifecycle, and PLAYER Router/lifecycle.
- All four CI jobs passed, including the production dependency audit with no
  known vulnerabilities reported.
- GUARD moderation identity now has an explicit tri-state result: verified
  admin, verified non-admin, or unknown after a Telegram API lookup failure.
  Both legacy and aiogram 3 automatic filters skip destructive moderation for
  unknown identities; privileged commands retain fail-closed authorization.

- Legacy regression suite: **541 tests passed, 126 version-gated skips** on
  both Python 3.8 and Python 3.11. This includes six deployment-template
  regression tests and three automated command-parity/route-presence tests.
- Isolated aiogram 3.34.0 / Python 3.11:
  - **14** shared-access adapter tests
  - **86** GUARD Router tests
  - **7** GUARD polling-lifecycle tests
  - **25** PLAYER Router tests
  - **7** PLAYER polling-lifecycle tests

All four CI jobs in run #1128 completed successfully, including the production dependency audit (no known vulnerabilities). The shared database suite tests four concurrent schema initializers, and the new online-backup suite verifies committed WAL data, excludes uncommitted transactions, checks integrity/foreign keys, enforces private permissions, and refuses symlink destinations. Both Python regression suites passed. The GUARD v3 role-lookup checks now fail closed for unexpected exceptions as well as normal Telegram API exceptions; target-role verification follows the same fail-closed rule. The AST parity tests
compare the full command inventories from the legacy GUARD/PLAYER modules
with the isolated v3 Routers; the deployment tests verify the systemd entry
points, process separation, sandboxing, and explicit VPS/network/backup gates.

## Remaining acceptance gates

1. Complete a final human review of behavior parity and the deployment
   dependency set.
2. Install the v3 requirements in the target Python 3.11+ VPS environment.
3. Start GUARD, PLAYER queue bot, and PLAYER live-call service independently;
   verify they share the intended database path and do not duplicate bot-token
   pollers.
4. Test real Telegram group onboarding, admin and bot permissions, every
   moderation command and filter, queue commands, media playback, pause/resume,
   skip, call closure, Telegram reconnect, and process restart.
5. Exercise database persistence and a real backup/restore procedure.
6. Verify PLAYER's outbound network restrictions block loopback, private,
   link-local, and cloud-metadata destinations. Application URL validation
   alone is not a complete SSRF defense.

The PR remains Draft and main remains untouched. Do not merge or enable the
systemd services on a live VPS until these gates have passed.
