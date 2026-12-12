# MLBB

MLBB is a multi-group Telegram bot project with two independent bots sharing a common core. Each explicitly allowlisted group has independent GUARD settings, moderation history, PLAYER queue, playback state, and volume.

- Set `ALLOWED_GROUP_IDS` in the local `.env` to a comma-separated list of negative numeric Telegram group IDs (for example: `-1001111111111,-1002222222222`). The legacy `ALLOWED_GROUP_ID` key remains supported for a single group. Both bots refuse to start if the allowlist is empty, and updates from every unlisted chat are silently ignored. Only Telegram `group` and `supergroup` chat types are accepted; channels and private chats are rejected. Updates without a verifiable group context (such as inline queries and inline-mode callbacks) are also rejected. Telegram polling is limited to the update types each bot actually needs. Admin checks and PLAYER storage operations independently enforce the allowlist. In this foundation stage, adding or removing a group requires updating the local allowlist; the planned customer panel will later manage customer ownership and group connections. If a bot is removed from an authorized group, its GUARD settings and moderation history are retained for a later re-add.

- **MLBB GUARD** — group moderation and safety.
- **MLBB PLAYER** — queue management is implemented; live group-call streaming is being integrated as an optional MTProto/WebRTC component.

## Current implementation

- Shared SQLite schema with group-keyed persistent settings and isolated records for every allowlisted group.
- GUARD group registration, welcome messages, admin-only status/toggle commands, reply-based warnings, and optional link deletion.
- Optional anti-spam checks for repeated messages and rapid message bursts. The initial flood threshold is the seventh message within ten seconds; identical messages within thirty seconds are treated as duplicates. Admins are exempt.
- Optional media lock for photos, videos, documents, animations, stickers, voice/audio messages, and video notes. Admins are exempt.
- Blocked-word and phrase filtering for each allowlisted group, with admin commands to add, remove, and list terms.
- Conservative ad filtering: removes messages only when a URL appears together with a known promotional phrase; it is separate from the general anti-link switch.
- Optional forwarded-message lock for text and supported media in each allowlisted group.
- Text and media sent on behalf of another channel are included in moderation; anonymous messages sent on behalf of the group itself are treated as group-admin messages.
- Admin-role verification errors currently skip automatic moderation for that message to avoid deleting an administrator's content during a Telegram API outage. This is a deliberate fail-open tradeoff: a temporary API failure can also let a non-admin message pass filters.
- Warning history, a configurable warning threshold (default 3), and manual warning cleanup for each allowlisted group.
- Manual mute and unmute commands with validated durations from one minute to 30 days.
- PLAYER supports persistent queue metadata for each allowlisted group: `/add audio SOURCE TITLE`, `/add video SOURCE TITLE`, `/queue`, admin-only `/skip` and `/clearqueue`, plus current-item metadata commands `/playnext`, `/pause`, `/resume`, `/stop`, and `/now`. Each group queue is capped at 100 pending items and each requester is capped at 10 pending items per group; both limits are enforced inside a SQLite write transaction. These commands update the shared SQLite state. When the separate asynchronous `app/player_service.py` is running, `app/player_controller.py` applies play/pause/resume/stop/skip changes to the PyTgCalls engine and advances to the next queued item after a stream-end event. Each group's administrators can set playback volume with `/volume 0` through `/volume 200`; the saved level is applied to active and newly started tracks. The controller briefly suppresses stream-end notifications immediately after a track switch because PyTgCalls events identify the chat but not the ended queue-item ID. The service uses a Telethon MTProto client and credentials from the local `.env` plus a private session file. It watches Telethon's connection state during automatic reconnects and runs a controller reconciliation after the transport comes back; this is a best-effort state sync, not proof that an active WebRTC stream survived the interruption. The controller also samples PyTgCalls' public per-call outgoing capture status to detect missing/idle source registration and saved-state pause mismatches; this is not an audio-packet heartbeat and cannot prove that listeners receive sound. Repeated failures of this public status query stop the PLAYER service so a process supervisor can restart it. PyTgCalls' public stream-frame callback does not emit normal outgoing audio frames for URL/file playback, so it cannot be used as a same-process audio heartbeat. An opt-in observer helper now exists in `app/player_observer.py` to correlate incoming recorded audio frames to PLAYER using public participant audio-SSRC metadata; it is an acceptance-test building block, not a production watchdog, and live Telegram validation remains pending. See `docs/PLAYER_ENGINE_LIFECYCLE.md`. Queue entries accept public HTTP(S) URLs only; local paths, private literal IPs, localhost names, and embedded URL credentials are rejected. This is a conservative input filter, not a complete network sandbox: the URL is ultimately fetched by the media engine, so hostname DNS resolution and HTTP redirects are not pinned or revalidated by this application. Before exposing `/add` to untrusted members, run the PLAYER service in a separate restricted environment with no access to private, loopback, link-local, or cloud-metadata networks; enforce outbound network policy at the host/container firewall and do not rely on URL validation alone. Real deployments should also limit filesystem access to the session and application data directories. Real Telegram group-call end-to-end testing is still pending.
- The base `requirements.txt` remains compatible with the older GUARD runtime. Live-call support is optional and isolated in `requirements-player.txt`, `app/player_engine.py`, and `app/player_service.py`; it requires Python 3.10+ and a supported host. Windows 7 cannot run this live-call dependency stack, so use a supported Linux server or a newer Windows machine.
- GUARD is an early MVP, not a complete anti-spam/security product. Test it in a private group before using it in a live community.

## Purchase approval foundation (backend only)

- `app/order_management.py` provides the first shared-core purchase workflow: create a group-scoped order for GUARD, PLAYER, or both; attach a Telegram receipt `file_id`; list submitted receipts for the configured owner; and approve or reject a payment.
- Payment approval and entitlement creation occur in one SQLite transaction. Approval grants only the services listed on that order, records the owner and audit event, and leaves each service inactive until the owner separately sends the activation command in that group. Paid approval requires an explicit future subscription expiry; it cannot silently create an unlimited subscription.
- Receipt storage keeps Telegram's file identifier, not a public receipt URL or downloaded image. The owner review queue includes customer ID, group ID, order amount/currency, services, and receipt reference.
- **Not yet connected:** customer-facing order creation/receipt submission screens, the owner web panel, payment-provider/card reconciliation, and Telegram message handlers that call these backend functions. The owner must independently verify that the customer controls/is an administrator of the submitted group before approving; the backend order record alone does not prove group ownership. Do not treat this backend foundation as a usable storefront yet.

## Requirements and setup

- Python 3.8+ for the base GUARD and queue-management runtime. Optional live streaming requires Python 3.10+ on a supported operating system. Python 3.10 requires Windows 8.1 or newer; Windows 7 must stay on Python 3.8, so run the live-call engine on a supported Linux server or a newer Windows machine.
- Install dependencies: `pip install -r requirements.txt`
- Copy `.env.example` to `.env` and set `ALLOWED_GROUP_IDS` to one or more comma-separated authorized group IDs, then set `GUARD_BOT_TOKEN` and/or `PLAYER_BOT_TOKEN` locally. Never commit real tokens. Until at least one group ID is configured, both bots deny all group activity.
- Start GUARD: `python -m app.guard_bot`
- Start PLAYER queue commands: `python -m app.player_bot`
- Optional live-call service (Python 3.10+ only): `pip install -r requirements-player.txt`, set `PLAYER_API_ID` and `PLAYER_API_HASH` in `.env`, then run `python -m app.player_service`. Complete any first-time Telegram login prompt in the local terminal. Keep `data/mlbb_player.session` private; never share or commit it. On POSIX hosts the service protects existing Telethon session files and uses a restrictive `umask(077)` while creating new session files, then enforces mode `0600`.
- The live-call service is separate from the queue bot process. Both processes must use the same `DATABASE_PATH`; keep the service running for queue commands to control real streams. End-to-end voice/video testing is still pending.

Both bots use the shared SQLite database configured by `DATABASE_PATH`. On POSIX hosts the application creates the database file with mode `0600`, restricts existing database files to `0600`, and refuses a database path that resolves to a symlink or non-regular file. Keep the database and its parent directory accessible only to the dedicated MLBB service account; filesystem permissions do not replace host backups or disk encryption.

## GUARD commands

- `/guard_status` — show group settings (admins only).
- `/guard_permissions` — inspect whether the bot is an administrator and has delete/restrict permissions (admins only).
- `/guard_stats` — show counts from the bot own moderation records and enabled filters (admins only; not a live Telegram member count).
- `/modlog 10` — show the latest 1–20 moderation log entries for this group (admins only).
- `/guard_on`, `/guard_off` — enable or disable moderation (admins only).
- `/antilink_on`, `/antilink_off` — enable or disable link deletion (admins only).
- `/antispam_on`, `/antispam_off` — enable or disable anti-spam (admins only).
- `/medialock_on`, `/medialock_off` — enable or disable media lock (admins only).
- `/welcome_on`, `/welcome_off` — enable or disable welcome messages in this group (admins only).
- `/wordfilter_on`, `/wordfilter_off` — enable or disable blocked-word filtering for this group.
- `/addword phrase`, `/delword phrase`, `/words` — manage this group's blocked words and phrases (admins only; each entry up to 60 characters).
- `/adfilter_on`, `/adfilter_off` — enable or disable conservative advertisement filtering for this group. It looks for a link together with promotional language; use `/antilink_on` if all links should be removed.
- `/forwardlock_on`, `/forwardlock_off` — delete forwarded text and supported media in this group (admins are exempt).
- Reply to a member's message with `/warn [reason]` to record a warning (admins only).
- Reply with `/warns` to view warning history, or `/clearwarns` to clear it (admins only).
- `/warnlimit 3` sets the group's warning threshold (allowed range: 2–10). Reaching the threshold is reported to admins; automatic muting is intentionally not enabled.
- Reply to a member with `/mute 10m` to restrict sending for 1 minute to 30 days. Combined values such as `1h30m` are supported.
- Reply with `/unmute` to restore the group's current default member permissions. If Telegram does not return those defaults, the bot refuses to unmute rather than granting unrestricted access. This restores group defaults; it does not preserve a separate custom restriction that the member had before being muted.
- Reply to a member's message with `/ban` to permanently ban them, or reply to an old message from a banned member with `/unban` to allow them to rejoin. Unban does not add the user automatically; they must use a group invite link.

Only group admins can use moderation commands. The bot must have Telegram's **Restrict members** permission for mute/unmute/ban/unban and **Delete messages** permission for deletion features. Bots, the acting moderator, the group owner, and group administrators are rejected as targets for warning, mute, ban, and unban actions. Successful moderation actions are recorded in the group moderation log. If audit logging fails after Telegram has already completed an action, the bot records the local database error and does not misreport the Telegram action as failed.

## Linux deployment preparation

The repository includes hardened systemd templates for the three separate runtime processes and a step-by-step VPS preparation guide in `docs/DEPLOYMENT_LINUX.md`. These templates are deployment starting points only; complete the documented firewall, backup/restore, and live Telegram acceptance checks before production use.

## Development

Run tests with `python -m unittest discover -s tests -v`.
