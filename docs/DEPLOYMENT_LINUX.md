# Linux deployment preparation

These templates prepare MLBB for a later VPS installation. They do not replace
the live Telegram acceptance test, network-policy validation, or a real backup
and restore exercise. The systemd units now point to the migrated aiogram 3
GUARD/PLAYER polling entry points, while the legacy Python launchers remain
available for regression and rollback reference. Do not enable or start these units yet:
the final dependency/security review and VPS acceptance plan must pass first.

## Runtime layout

The three long-running processes are intentionally separate:

- `mlbb-guard.service`: GUARD moderation bot.
- `mlbb-player-bot.service`: PLAYER queue and group-command bot.
- `mlbb-player.service`: optional MTProto/PyTgCalls live-call engine.

All three run as the unprivileged `mlbb` account and use the same SQLite file.
The systemd templates expect the repository at `/opt/mlbb`, one Python 3.11+
virtual environment at `/opt/mlbb/.venv`, and a root-managed environment file
at `/etc/mlbb/mlbb.env`. The persistent database and Telethon session files
live under `/var/lib/mlbb`, a systemd-managed state directory with mode 0700.

## Prepare the host

1. Create a dedicated `mlbb` system user and group. Do not run the bots as root.
2. Install a supported Python 3.11+ runtime and the OS libraries required by
   the pinned PyTgCalls/NTgCalls wheel.
3. Place the repository at `/opt/mlbb`, owned by root for code integrity.
   Give the `mlbb` account read/execute access to the code, but not write
   access to the application source.
4. Create the virtual environment and install both dependency sets:

   ```bash
   cd /opt/mlbb
   python3.11 -m venv .venv
   .venv/bin/python -m pip install --upgrade pip
   .venv/bin/python -m pip install -r requirements-aiogram3.txt
   .venv/bin/python -m pip install -r requirements-player.txt
   ```

5. Create `/etc/mlbb/mlbb.env` readable only by root and the service account
   policy you choose (normally mode 0600; systemd reads it before dropping
   privileges). Set at least:

   - `GUARD_BOT_TOKEN`
   - `PLAYER_BOT_TOKEN`
   - `OWNER_TELEGRAM_ID` (the sole owner's numeric Telegram user ID; required for owner-controlled activation)
   - `PLAYER_API_ID`
   - `PLAYER_API_HASH`
   - `DATABASE_PATH=/var/lib/mlbb/mlbb.sqlite3`
   - `PLAYER_SESSION_PATH=/var/lib/mlbb/mlbb_player`
   - Optional `PLAYER_MEDIA_HTTP_PROXY=http://127.0.0.1:PORT` only after a local policy proxy is installed and its egress controls are tested. This only configures FFmpeg to use the proxy; it does not block direct egress or complete the SSRF control.

   Never place real credentials in the repository or send them in chat.
   Do not configure observer credentials on production services.

   With `OWNER_TELEGRAM_ID` set, a newly added bot remains inactive in every
   group until the owner approves that group's GUARD/PLAYER entitlement in the
   shared database and activates it with the Persian owner commands. The legacy
   `ALLOWED_GROUP_IDS` list is used only when owner mode is not configured; do
   not use it as a substitute for purchase approval.

   GUARD includes a private customer store and a private owner management inbox.
   Configure the catalog before advertising sales. Only the configured owner can
   add or enable plans:
   - `/catalog` lists active plans.
   - `/catalog_add CODE DAYS AMOUNT CURRENCY SERVICES TITLE` creates a plan.
     SERVICES is `guard`, `player`, or `guard,player`.
   - `/catalog_off CODE` hides a plan from new orders; `/catalog_on CODE`
     makes it available again. Existing orders retain their recorded price and
     duration.
   - Amounts are integers in the selected currency's conventional unit:
     IRR = rial, IRT = toman, USD = cents. Set actual prices only after the
     owner has decided them; no default prices are seeded.

   Customers use a private chat with GUARD:
   - `/plans` lists the currently available plans.
   - `/buy PLAN_CODE GROUP_ID` creates an order at the server-stored price.
     The buyer must be a group owner/admin, GUARD must be an administrator with
     delete-message and restrict-member permissions, and PLAYER must also be
     present when the plan includes PLAYER.
   - `/orders` lists the customer's recent orders; `/cancel ORDER_ID` cancels
     only that customer's order while it is still unpaid.
   - Send a receipt as a photo or document with caption
     `/receipt ORDER_ID [NOTE]`. The order must belong to that Telegram user.

   The owner reviews receipts in a private chat with GUARD:
   - `/payments` lists submitted receipts and sends each available receipt
     file back as a document with order/customer/group/service details.
   - `/approve ORDER_ID` approves using the duration stored in the catalog.
     `/approve ORDER_ID DAYS` is an explicit owner override for 1–3650 days.
     Approval grants only the ordered service entitlements; it does not activate
     bots.
   - `/reject ORDER_ID` rejects the submitted receipt without granting access.

   These management commands are restricted to the configured numeric owner ID
   and private chats. Self-service purchase and receipt submission are now
   implemented in the isolated aiogram 3 GUARD router; they still require the
   current CI suite and real Telegram/VPS acceptance before being advertised as
   production-ready.

6. Before enabling any bot service, run the non-destructive Telegram preflight.
   Load the protected environment file into the current shell, then execute the
   check from the repository root:

   ```bash
   set -a
   . /etc/mlbb/mlbb.env
   set +a
   .venv/bin/python -m scripts.telegram_preflight
   result=$?
   unset GUARD_BOT_TOKEN PLAYER_BOT_TOKEN PLAYER_API_HASH
   exit "$result"
   ```

   It always verifies both bot identities. When `ALLOWED_GROUP_IDS` is
   populated, it also checks those groups' membership and GUARD delete/restrict
   permissions. In owner-controlled mode with no preconfigured group list, it
   defers group permission checks until the owner activates each group; the
   activation command checks the selected bot memberships and GUARD rights
   before enabling access. It does not validate `PLAYER_API_ID` /
   `PLAYER_API_HASH`, create or authorize the Telethon session, or prove that
   the native PyTgCalls runtime can join a real group call. Those checks belong
   to the separate live-call acceptance stage below. It sends no messages and
   changes no Telegram settings. Do not proceed if it reports a failure.

7. Copy the three unit files from `deploy/systemd/` into
   `/etc/systemd/system/`, then reload systemd:

   ```bash
   sudo systemctl daemon-reload
   ```

8. Only after the aiogram 3 migration acceptance gate is explicitly cleared,
   enable GUARD and PLAYER's queue bot. Enable the live-call service only after
   its credentials and separate Telegram account have been prepared. Do not
   run these commands before that approval:

   ```bash
   sudo systemctl enable --now mlbb-guard.service
   sudo systemctl enable --now mlbb-player-bot.service
   sudo systemctl enable --now mlbb-player.service
   ```

9. Inspect each service and its logs:

   ```bash
   sudo systemctl status mlbb-guard mlbb-player-bot mlbb-player
   sudo journalctl -u mlbb-guard -f
   sudo journalctl -u mlbb-player-bot -f
   sudo journalctl -u mlbb-player -f
   ```


### Optional local media proxy template (not yet approved for production)

The repository includes `deploy/squid/mlbb-media.conf`. It is a restrictive
starting configuration, not a complete SSRF fix and not an installed service.
Before using it on a VPS:

1. Install Squid from the operating system's supported security repository.
2. Back up the package's existing `/etc/squid/squid.conf`; review whether it
   includes other listener or access-control fragments. Do not leave a public
   listener enabled.
3. Review and install the MLBB template as the effective configuration.
4. Run `sudo squid -k parse -f /etc/squid/squid.conf` and inspect the active
   listener with `sudo ss -lntp`; it must bind only to `127.0.0.1:3128`.
5. Start Squid only for isolated acceptance tests. Configure
   `PLAYER_MEDIA_HTTP_PROXY=http://127.0.0.1:3128` only after confirming that
   the exact PyTgCalls/FFmpeg build uses it for ffprobe, ffmpeg, redirects,
   HTTPS CONNECT, and every HLS/DASH child request.
6. Test each blocked IPv4/IPv6 range, redirects, DNS rebinding, and public CDN
   playback while capturing the actual upstream socket destination.

The Squid `dst` ACL resolves request destinations, but the repository has not
yet proven that the selected package pins the validated answer through the
upstream connect under DNS rebinding. The proxy template also cannot stop a
misconfigured or compromised PLAYER process from opening direct sockets.
Do not treat this template as a completed network boundary or enable
`mlbb-player.service` on its basis.

## Important deployment caveats

- The deployment units now launch the isolated aiogram 3 entry points:
  `app.guard_bot_v3` and `app.player_bot_v3`. Install `requirements-aiogram3.txt`
  (not the legacy `requirements.txt`) in the production virtual environment.
  aiogram 3.34.0 requires Python >=3.11. The legacy `requirements.txt` remains
  pinned to aiogram 2 only for the existing compatibility/regression test
  matrix; the dedicated aiogram 3 CI job validates both migrated Routers and
  their polling lifecycles. Do not run the legacy `app.guard_bot` or
  `app.player_bot` entry points with the aiogram 3 environment.
  References:
  https://github.com/aiogram/aiogram/blob/dev-3.x/SECURITY.md
  https://docs.aiogram.dev/en/latest/

- The units use restrictive systemd sandboxing and allow writes only to
  `/var/lib/mlbb`. Validate the exact PyTgCalls native runtime on the chosen
  Linux distribution before enabling automatic restart in production.
- GitHub Actions audits the production dependency sets in
  `requirements-aiogram3.txt` and `requirements-player.txt` with `pip-audit`
  on pushes, pull requests, manual runs, and a weekly schedule. The legacy
  `requirements.txt` (aiogram 2) is retained for compatibility tests only and
  is not part of the production installation. Dependency auditing reports
  known package advisories; it does not replace OS/native-library patching or
  a review of the resolved dependency versions.
- All three processes must use exactly the same absolute `DATABASE_PATH`.
  The live-call service and queue bot must run the same code revision.
- Run only one instance of each bot token and only one PLAYER live-call
  controller for a given deployment. Multiple active pollers for the same bot
  token can conflict.
- GUARD's per-member moderation locks are process-local. Run exactly one
  GUARD process against a given bot token and shared database; two GUARD
  replicas would not share these locks and could interleave mute/unmute/ban
  operations. Persistent mute permission snapshots survive restarts, but the
  in-memory serialization does not. If horizontal GUARD scaling is introduced
  later, add a database-backed or distributed per-target lock first.
- Keep `/var/lib/mlbb` backed up with the services stopped or with a
  SQLite-consistent backup method. Test restoration before relying on it.
  Database backups and Telethon session files are sensitive.
  The repository includes an online, verified backup helper. It uses SQLite's
  backup API (so committed WAL data is included), runs integrity and foreign-key
  checks, writes a mode-0600 temporary file, and atomically publishes the result:

  ```bash
  sudo -u mlbb /opt/mlbb/.venv/bin/python -m scripts.backup_database \\
    --destination /var/lib/mlbb/backups/mlbb-$(date -u +%Y%m%dT%H%M%SZ).sqlite3
  ```

  Keep backup copies encrypted and off-host as well; this command creates a
  consistent local backup but does not provide off-site retention or encryption.
- **PLAYER media egress is a hard deployment blocker, not a completed
  control.** `app.media_source.validate_media_source` rejects non-HTTP(S)
  schemes, embedded credentials, local host suffixes, non-global literal IPs,
  and several legacy IPv4 spellings. It does not resolve and pin DNS answers,
  validate every redirect, or constrain the sockets opened by the native media
  runtime. A hostname that resolves to a private address, a DNS-rebinding
  answer, or a redirect to an internal endpoint can therefore bypass the
  application-level URL check.
- Do not treat `HTTP_PROXY` / `HTTPS_PROXY` environment variables as an
  enforced boundary until the exact PyTgCalls/NTgCalls/FFmpeg build is proven
  to honor them for every media request and redirect. Do not deploy by adding
  a broad firewall deny rule to the shared PLAYER service: its Telethon
  connection also needs Telegram connectivity, and static Telegram IP
  allowlists can break as Telegram infrastructure changes.
- Before PLAYER is enabled on a VPS, choose and verify an enforceable
  architecture that separates untrusted media retrieval from Telegram MTProto
  traffic (for example, a dedicated media-fetch worker behind a filtering
  egress proxy, with only a controlled local handoff to the live-call engine).
  If the selected media engine cannot use that handoff safely, use a
  network-level policy with explicit, maintained Telegram connectivity and
  media-egress rules. The chosen design must prevent direct media-fetch
  bypass; a DNS preflight alone is insufficient.
- The VPS acceptance test for this control must demonstrate all of the
  following: public media URLs work; redirects to loopback/private/link-local
  IPv4 and IPv6 are blocked; cloud metadata destinations are blocked; unusual
  IPv4 forms are blocked; DNS answers changing between validation and connect
  cannot reach internal addresses; direct outbound bypass is denied; and
  Telegram bot polling plus Telethon group-call connectivity still work.
  Capture the tested policy, host distribution, firewall/proxy version, and
  media-engine version in the deployment record. Until these checks pass,
  keep the PLAYER live-call service disabled.
- Configure log retention and disk-space alerts. Do not log bot tokens,
  API hashes, session contents, or audio payloads.
- These units are prepared launch configurations, not proof of deployment
  readiness. The v3 entry points are the launchers referenced by systemd, but
  their current automated coverage consists of isolated router and mocked
  lifecycle tests. They must not be enabled until migration parity and VPS
  acceptance pass. VPS acceptance still needs controlled tests for group
  onboarding, moderation permissions, queue commands, audio/video playback,
  pause/resume/skip, call closure, Telegram reconnect, process restart,
  database persistence, and backup restoration.
