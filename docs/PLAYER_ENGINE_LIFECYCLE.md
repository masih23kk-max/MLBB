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
  public engine-wide `stop()`, `restart()`, or process-wide health method.
- `leave_call(chat_id)` stops one chat's native call and leaves that Telegram
  call. It does not restart the PyTgCalls engine.
- Connection-change callbacks describe an individual call's connection state;
  they are not a process-wide engine-health signal.
- The public async `calls` property exposes each local call's outgoing
  `capture` status (ACTIVE, PAUSED, or IDLE). The controller now samples this
  property during reconciliation. It can detect a missing/idle outgoing source
  or a mismatch between the saved desired state and the engine's paused state,
  then reapply the desired source or pause/resume it. Repeated failures of this
  status query stop the service so a process supervisor can restart it.
- This is a **source-registration consistency check**, not a media heartbeat.
  It cannot prove that audio packets are advancing, reaching Telegram, or being
  heard by participants. A native reader can remain registered while its media
  path is stalled. PyTgCalls 3.0.1 does not expose a documented public outgoing
  audio-frame counter or process-wide media-health API.
- PyTgCalls 3.0.1 declares `ntgcalls>=3.0.2,<4.0.0` rather than an exact
  native dependency version. A deployment lockfile should pin the resolved
  native wheel and its hash for repeatable builds.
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
3. **Missing or idle outgoing source:** the controller checks the public
   per-call capture status and can reapply the desired source after a short
   startup grace period. This can repair a call/source that disappeared from
   the engine's public call map.
4. **Silent native-engine/media-path failure while the process remains alive:**
   it is still not reliably detectable. A capture status of ACTIVE only confirms
   that the engine reports an outgoing source as active; it does not prove
   packets are progressing or being delivered. Do not call `start()` a second
   time on the same object, and do not manipulate private `_binding` state.
   A validated media-path heartbeat or external end-to-end probe is still
   required before claiming recovery from a silent media stall.
5. **Graceful shutdown:** stop controller activity, leave tracked calls through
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
an independent health probe that verifies actual audio/media progress, define
its failure threshold, and test the resulting full-process restart without
duplicating Telegram calls or leaking tasks. The current public capture-status
probe is deliberately not represented as that stronger heartbeat. Do not use
private PyTgCalls internals as a substitute for that probe.

## Validation limits

Unit tests validate our Python lifecycle and cleanup logic only. They do not
exercise a real Telegram voice chat, native WebRTC media flow, silent native
engine failure, or supervisor restart. Those checks remain deployment
acceptance tests. PLAYER also still requires host/container outbound-network
restrictions to mitigate DNS-rebinding and redirect-based SSRF; application URL
validation alone is not a network sandbox.
