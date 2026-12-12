# PLAYER media egress security design

Status: design investigation only. This document is not proof of an enforced or tested SSRF control. Keep the PLAYER live-call service disabled until the acceptance gates below pass.

## Current execution path

Untrusted media URLs are stored in the PLAYER queue and passed to the PyTgCalls engine. The current application-level validator rejects unsupported schemes, embedded credentials, local host suffixes, non-global literal IP addresses, and legacy IPv4 spellings. It does not control the address actually opened by FFmpeg.

PyTgCalls' FFmpeg integration uses FFmpeg subprocesses for stream inspection and playback. The upstream implementation builds both `ffprobe` and `ffmpeg` commands with the media path as input. Its `MediaStream` interface exposes `ffmpeg_parameters` in the upstream example, including an explicit `-http_proxy` option. The upstream `check_stream` path passes the same `ffmpeg_parameters` into `ffprobe` command construction; playback passes them into `ffmpeg`. FFmpeg documents an `http_proxy` option for HTTP and HTTPS tunnelling (HTTPS uses HTTP CONNECT). The current upstream source snapshot identifies itself as PyTgCalls 3.0.1, matching the pinned Python package version.

Upstream references:
- PyTgCalls MediaStream / ffmpeg_parameters example: https://github.com/pytgcalls/pytgcalls/blob/master/example/additional_ffmpeg_parameters/additional_ffmpeg_parameters.py
- PyTgCalls FFmpeg command construction: https://github.com/pytgcalls/pytgcalls/blob/master/pytgcalls/ffmpeg.py
- FFmpeg HTTP protocol options: https://ffmpeg.org/ffmpeg-protocols.html

The references above describe upstream sources, not a verified guarantee for the exact `py-tgcalls==3.0.1` and native FFmpeg/NTgCalls build installed on a future VPS. Verify the pinned package and actual host binaries before relying on any option.

## Initial Squid policy template

The repository now includes `deploy/squid/mlbb-media.conf`. It binds only to
`127.0.0.1:3128`, allows proxy clients from loopback only, limits proxy ports
to HTTP 80 and HTTPS CONNECT 443, and denies a broad set of IPv4/IPv6
non-public and special-use destination ranges before allowing a request.
It disables media caching. A regression test checks the loopback bind,
destination ranges, and deny-before-allow ordering.

This is a policy template, not an installed service or a verified security
boundary. It has not yet been parsed by the target distribution's Squid
binary. Squid's `dst` ACL performs destination-IP lookups; the exact installed
Squid version's DNS cache and connect behavior must be tested under DNS
rebinding before claiming connection-time address pinning. Do not assume that
a textual ACL alone proves there is no lookup/connect race.

## Candidate architecture to validate

1. Keep Telegram polling and the Telethon/NTgCalls voice-call connection on the PLAYER control/runtime service.
2. Route every untrusted media fetch through a dedicated policy-enforcing HTTP proxy or isolated media-fetch worker. Do not treat an environment variable as enforcement.
3. MLBB now has optional `PLAYER_MEDIA_HTTP_PROXY` plumbing: when set to a loopback HTTP proxy, the engine builds a `MediaStream` with `-http_proxy` so PyTgCalls can pass it to stream inspection and playback. The setting accepts only a loopback IP and does not create or enforce a proxy. Confirm this on the exact installed native build for `ffprobe`, `ffmpeg`, HTTPS CONNECT, redirects, and HLS/DASH child requests.
4. The media-fetch process must have no direct outbound path around the policy proxy. Enforce this at the host/network boundary, not with URL parsing or DNS preflight alone.
5. The policy proxy must resolve and validate the destination at connection time, reject every non-public IPv4/IPv6 destination (including loopback, private, link-local, carrier-grade NAT, multicast, reserved, and metadata endpoints), and connect to the validated address without a second untrusted DNS resolution.
6. Reapply the same checks to every redirect and every segment/child request. Do not allow a public manifest to reference a private destination.
7. If PyTgCalls cannot reliably route all media requests through the proxy, move media retrieval/transcoding into a separately isolated worker and hand the resulting stream to the call engine over a controlled local IPC interface. Do not fall back to direct URL playback.

A proxy alone is not a security boundary if FFmpeg can bypass it. A DNS preflight is not a security boundary because of DNS rebinding and redirects. A blanket egress deny on the combined PLAYER service is also unsuitable unless Telegram MTProto and voice-call connectivity are explicitly preserved and tested.

## Required verification before VPS enablement

- Parse `deploy/squid/mlbb-media.conf` with the exact target Squid package using `squid -k parse -f /etc/squid/squid.conf`; confirm that the service listens only on loopback and that no default include opens another listener.
- Inspect the exact installed PyTgCalls 3.0.1 source and native FFmpeg build; verify how `ffmpeg_parameters` is applied to both `ffprobe` and `ffmpeg`. The repository includes optional loopback-proxy argument plumbing and unit tests, but it is not enabled by default.
- Verify explicit proxy configuration for HTTP and HTTPS, including CONNECT.
- Verify proxy use for redirects, HLS/DASH manifests, and all child segment requests.
- Demonstrate that direct TCP/UDP media egress from the media-fetch execution context is denied.
- Test redirects and DNS answers targeting loopback, RFC1918, IPv6 ULA, IPv6 link-local, carrier-grade NAT, reserved ranges, and cloud metadata addresses.
- Test DNS rebinding between Squid's destination ACL lookup and the actual upstream connection. Capture the actual remote socket address; a blocked response alone is not sufficient evidence.
- Test public CDN playback, including range requests and reconnects.
- Verify GUARD/PLAYER bot polling and Telethon group-call connectivity still work.
- Record OS image, proxy version/configuration, PyTgCalls version, FFmpeg version/build flags, firewall/network policy, and test results.

Until all checks pass, keep `mlbb-player.service` disabled. This is a deployment blocker, not a completed security control.
