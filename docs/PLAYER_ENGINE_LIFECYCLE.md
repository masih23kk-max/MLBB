# PLAYER engine lifecycle and recovery

## Scope

The live PLAYER runtime is pinned to `py-tgcalls[telethon]==3.0.1` and is
started by `app/player_service.py`. Telethon transport recovery and PyTgCalls
engine recovery are separate concerns.

## What the pinned PyTgCalls API exposes

The implementation was checked against the upstream source revision
[`8a4310a658af6426a09eb6cd33ef489550ed0d67`](https://github.com/pytgcalls/pytgcalls/tree/8a4310a658af6426a09eb6cd33ef489550ed0d67),
the source revision used for the pinned 3.0.1 release.

- `PyTgCalls.start()` initializes the MTProto integration and registers native
  callbacks for stream-end, connection-change, signaling, and media events.
- A second `start()` on the same instance raises
  `PyTgCallsAlreadyRunning`; it is not a restart operation.
- The inspected public `Utilities` API exposes `start()` and `run()`, but no
  public engine-wide `stop()`, `restart()`, or health-status method.
- `leave_call(chat_id)` stops one chat's native call and leaves that Telegram
  call. It does not restart the PyTgCalls engine.
- Connection-change callbacks describe an individual call's connection state;
  they are not a process-wide engine-health signal.
- PyTgCalls uses an internal native `NTgCalls` binding. Restarting or replacing
  private internals is not treated as a supported recovery strategy here.

Consequently, the current service can recover desired playback state after a
Telethon transport reconnect, but it cannot reliably detect every case where
the native media engine silently stops while Telethon remains connected.

## Recovery policy

1. **Transient Telegram transport reconnect:** keep the current best-effort
   monitor. After Telethon reconnects, reconcile the database's desired state.
   This does not prove an existing WebRTC stream survived.
2. **Fatal service exception or process exit:** let the exception propagate and
   have a process supervisor restart the whole PLAYER process. A fresh process
   recreates both the Telethon client and PyTgCalls instance.
3. **Silent native-engine failure while the process remains alive:** this is
   not automatically recoverable with the verified public 3.0.1 API. Do not
   call `start()` a second time on the same object, and do not manipulate
   private `_binding` state. A separate, trustworthy media-path health probe
   is required before automatic remediation can be claimed.
4. **Graceful shutdown:** stop controller activity, leave tracked calls through
   the controller's bounded shutdown retries, then disconnect Telethon. Do not
   independently leave the same calls from a second cleanup path.

## Deployment prerequisite (when a supported host is available)

Run PLAYER as a separate service from GUARD. On Linux, configure a process
supervisor (for example systemd) to restart the process after a non-zero exit,
use a short restart delay, retain logs, and start only one PLAYER instance for
a given account/session. Keep the Telethon session and `.env` outside the
repository with restrictive filesystem permissions.

A process supervisor alone cannot detect a silent engine failure if the Python
process remains alive. Before claiming full automatic recovery, add and validate
an independent health probe that verifies actual call/media progress, define
its failure threshold, and test the resulting full-process restart without
duplicating Telegram calls or leaking tasks. Do not use private PyTgCalls
internals as a substitute for that probe.

## Validation limits

Unit tests validate our Python lifecycle and cleanup logic only. They do not
exercise a real Telegram voice chat, native WebRTC media flow, silent native
engine failure, or supervisor restart. Those checks remain deployment
acceptance tests. PLAYER also still requires host/container outbound-network
restrictions to mitigate DNS-rebinding and redirect-based SSRF; application URL
validation alone is not a network sandbox.
