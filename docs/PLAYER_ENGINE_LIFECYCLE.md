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
- A tempting alternative is `filters.stream_frame(Direction.OUTGOING,
  Device.MICROPHONE)`. Source inspection shows this is **not** a reliable
  outgoing-audio heartbeat for normal URL/file playback: in the pinned native
  source, `StreamManager::setup_capture_callbacks` sends audio data to the
  outgoing streamer but only appends frames to the public frame callback for
  shared video. Therefore a Python `StreamFrames` handler does not receive
  normal outgoing audio frames from `MediaStream` URL playback.
  See the pinned
  [PyTgCalls frame handler](https://github.com/pytgcalls/pytgcalls/blob/8a4310a658af6426a09eb6cd33ef489550ed0d67/pytgcalls/methods/internal/handle_stream_frame.py)
  and
  [NTgCalls capture callback](https://github.com/pytgcalls/ntgcalls/blob/80e7de2308052ec64b2579c7809f6dfe3a2b97fd/ntgcalls/src/media/stream_manager.cpp#L522-L565).
- The repository now includes an opt-in observer primitive in
  `app/player_observer.py`. A separate authenticated PyTgCalls client can call
  `start_audio_observation(calls, chat_id, player_user_id)`. It registers
  incoming microphone-frame and participant-update handlers before calling
  `record(chat_id, RecordStream(audio=True))`, then seeds the map from the
  public `get_participants()` result. In the pinned 3.0.1 API,
  `GroupCallParticipant.source` is the participant's audio SSRC and incoming
  `Frame.ssrc` is the frame source identifier. JOINED/UPDATED/LEFT/KICKED
  events keep this mapping current; frame counts are attributed to PLAYER only
  when the incoming SSRC maps to the configured Telegram user ID. The monitor
  retains only counters, monotonic timestamps, and a bounded rolling window of
  at most 64 SSRC identifiers; it never retains or logs audio payloads. It ignores updates for other chats and
  exposes metadata-only health snapshots with a configurable five-second default freshness window; old frames stop counting as healthy. The monitor also tracks connection generations: disconnect immediately invalidates receive health and participant ownership, and reconnect remains unhealthy until a fresh participant snapshot and new correlated frames arrive. The CLI exits fail-closed on transport loss rather than claiming that PyTgCalls' active call survived or attempting an unsafe in-place media restart. This is an acceptance-test building
  block, not a production watchdog: missed participant updates can leave the
  cache stale, observer credentials/process lifecycle are not managed, and no
  automatic restart is triggered. Use a dedicated test group with only PLAYER
  and observer accounts for initial validation. A successful receive proves
  frames reached the observer's recording sink and correlated to PLAYER's
  reported audio source; it does not prove every participant heard intelligible
  sound. Live Telegram testing is still required.
  See the pinned
  [participant model](https://github.com/pytgcalls/pytgcalls/blob/8a4310a658af6426a09eb6cd33ef489550ed0d67/pytgcalls/types/chats/group_call_participant.py),
  [frame model](https://github.com/pytgcalls/pytgcalls/blob/8a4310a658af6426a09eb6cd33ef489550ed0d67/pytgcalls/types/stream/frame.py),
  and [participant SSRC mapping](https://github.com/pytgcalls/pytgcalls/blob/8a4310a658af6426a09eb6cd33ef489550ed0d67/pytgcalls/methods/internal/handle_request_participants.py).
- PyTgCalls 3.0.1 declares `ntgcalls>=3.0.2,<4.0.0` rather than an exact
  native dependency version. A deployment lockfile should pin the resolved
  native wheel and its hash for repeatable builds.
- PyTgCalls uses an internal native `NTgCalls` binding. Restarting or replacing
  private internals is not treated as a supported recovery strategy here.

Consequently, the current service can recover desired playback state after a
Telethon transport reconnect, but it cannot reliably detect every case where
the native media engine silently stops while Telethon remains connected.

## Running the observer acceptance harness

The repository includes `scripts/player_observer.py` for a separate Telegram
account. Install the optional PLAYER runtime on Python 3.10+ with
`pip install -r requirements-player.txt`. Configure these values in the local
`.env` file on the observer host only:

- `OBSERVER_API_ID`
- `OBSERVER_API_HASH`
- `OBSERVER_SESSION_PATH` (optional; defaults to `data/mlbb_observer`)

The observer session must belong to a separate account authorized to join the
dedicated test group's voice chat. Keep it outside source control and never
reuse PLAYER's session. Start the observer with the group's negative Telegram
chat ID and PLAYER account's numeric Telegram user ID:

```bash
python scripts/player_observer.py --chat-id -1001234567890 --player-user-id 123456789
```

Optional `--interval` (default 2 seconds) controls status output frequency;
`--stale-after` (default 5 seconds) controls how old the latest correlated
PLAYER frame may be before `player_receiving` becomes false. Participant-to-SSRC
correlation uses a bounded 256-event startup buffer. If that buffer overflows,
the monitor invalidates the mapping and refuses to report PLAYER receive health
until a fresh participant snapshot is loaded; it never silently drops old
events and trusts a potentially stale snapshot. The script prints
JSON metadata only and exits on Ctrl+C or setup failure, attempting to leave
the observer call before disconnecting. It does not restart PLAYER or alter its session. Run
PLAYER first, start a test stream, then start the observer. Use a dedicated
group with no other active speakers for the first acceptance test; after that,
verify that other participants' frames are excluded from PLAYER's counter.
No live Telegram run has been performed by CI.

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
process remains alive. The public outgoing-audio frame callback is not emitted
for normal URL/file playback, so a same-process outgoing-audio heartbeat cannot
be built from that event. The next meaningful validation is a separate
observer-account acceptance harness that measures incoming frames from the
PLAYER account in a dedicated test group. Do not claim production automatic
recovery until SSRC correlation, observer failure behavior, and full-process
restart have been tested without duplicate calls or leaked tasks. Do not use
private PyTgCalls internals as a substitute for that probe.

## Validation limits

Unit tests validate our Python lifecycle and cleanup logic only. They do not
exercise a real Telegram voice chat, native WebRTC media flow, silent native
engine failure, or supervisor restart. Those checks remain deployment
acceptance tests. PLAYER also still requires host/container outbound-network
restrictions to mitigate DNS-rebinding and redirect-based SSRF; application URL
validation alone is not a network sandbox.
