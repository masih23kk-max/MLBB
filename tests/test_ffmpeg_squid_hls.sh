#!/usr/bin/env bash
# Behavioral integration test: FFmpeg/ffprobe must fetch HLS playlists and
# child segments through Squid, and must not follow redirects into loopback.
set -euo pipefail

CONFIG="${GITHUB_WORKSPACE:-$(pwd)}/deploy/squid/mlbb-media.conf"
ORIGIN_PORT=18765
PROXY_PORT=3128
TMP_DIR="$(mktemp -d)"
TEST_CONFIG="$TMP_DIR/squid.conf"
SQUID_PID=""
ORIGIN_PID=""

cleanup() {
  if [[ -n "$SQUID_PID" ]]; then
    sudo squid -k shutdown -f "$TEST_CONFIG" >/dev/null 2>&1 || true
    for _ in $(seq 1 40); do
      [[ ! -s "$TMP_DIR/squid.pid" ]] && break
      sleep 0.25
    done
    if [[ -s "$TMP_DIR/squid.pid" ]]; then
      PID="$(cat "$TMP_DIR/squid.pid" 2>/dev/null || true)"
      if [[ "$PID" =~ ^[0-9]+$ ]]; then
        sudo kill "$PID" >/dev/null 2>&1 || true
        for _ in $(seq 1 40); do
          sudo kill -0 "$PID" >/dev/null 2>&1 || break
          sleep 0.25
        done
        sudo kill -9 "$PID" >/dev/null 2>&1 || true
      fi
    fi
    sudo kill "$SQUID_PID" >/dev/null 2>&1 || true
  fi
  if [[ -n "$ORIGIN_PID" ]]; then
    kill "$ORIGIN_PID" >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

for tool in ffmpeg ffprobe squid curl python3; do
  command -v "$tool" >/dev/null || {
    echo "Required integration-test tool is missing: $tool"
    exit 1
  }
done

# Generate a tiny valid HLS audio stream and its child segments.
ffmpeg -hide_banner -loglevel error \
  -f lavfi -i "sine=frequency=880:sample_rate=44100" \
  -t 2 -c:a aac -b:a 64k -f hls -hls_time 1 -hls_list_size 0 \
  -hls_segment_filename "$TMP_DIR/segment%03d.ts" \
  "$TMP_DIR/playlist.m3u8"

# Build a test-only Squid configuration. The sole exception permits the
# loopback fixture on one dedicated port so the integration test can observe
# requests; every other private destination remains denied by the real ACL.
sed \
  -e 's/acl Safe_ports port 80 443/acl Safe_ports port 80 443 18765/' \
  -e '/http_access deny blocked_dst/i acl test_origin_dst dst 127.0.0.1/32\nacl test_origin_port port 18765\nhttp_access allow media_clients test_origin_dst test_origin_port' \
  -e "s|access_log stdio:/var/log/squid/mlbb-media-access.log|access_log stdio:$TMP_DIR/squid-access.log|" \
  -e "s|cache_log /var/log/squid/mlbb-media-cache.log|cache_log $TMP_DIR/squid-cache.log|" \
  "$CONFIG" > "$TEST_CONFIG"
printf '\npid_filename %s\n' "$TMP_DIR/squid.pid" >> "$TEST_CONFIG"

# Squid drops privileges to its proxy user when run as root. Make only this
# ephemeral test directory writable so its two log files can be created.
chmod 0777 "$TMP_DIR"
sudo systemctl stop squid.service >/dev/null 2>&1 || true
sudo squid -N -f "$TEST_CONFIG" >"$TMP_DIR/squid-runtime.log" 2>&1 &
SQUID_PID=$!

python3 - "$ORIGIN_PORT" "$TMP_DIR" "$TMP_DIR/origin-requests.log" <<'PY' >"$TMP_DIR/origin-server.log" 2>&1 &
import http.server
import pathlib
import sys

port = int(sys.argv[1])
root = pathlib.Path(sys.argv[2])
request_log = pathlib.Path(sys.argv[3])

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(root), **kwargs)

    def do_GET(self):
        with request_log.open("a", encoding="utf-8") as stream:
            stream.write(self.path + "\n")
        if self.path == "/redirect.ts":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:443/private.ts")
            self.end_headers()
            return
        return super().do_GET()

    def log_message(self, fmt, *args):
        pass

http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
PY
ORIGIN_PID=$!

URL="http://127.0.0.1:$ORIGIN_PORT/playlist.m3u8"
for _ in $(seq 1 40); do
  STATUS="$(curl --silent --show-error --noproxy "" \
    --proxy "http://127.0.0.1:$PROXY_PORT" \
    --connect-timeout 1 --max-time 2 "$URL" -o /dev/null \
    -w "%{http_code}" 2>/dev/null || true)"
  if [[ "$STATUS" == "200" ]]; then
    break
  fi
  sleep 0.25
done
if [[ "${STATUS:-}" != "200" ]]; then
  echo "Test-only local HLS origin did not become reachable through Squid (HTTP ${STATUS:-none})."
  cat "$TMP_DIR/squid-runtime.log"
  exit 1
fi

# Both tools used by PyTgCalls must honor the same FFmpeg proxy option.
env -u no_proxy -u NO_PROXY ffprobe -v error -http_proxy "http://127.0.0.1:$PROXY_PORT" \
  -show_entries format=duration -of default=noprint_wrappers=1 "$URL" \
  >"$TMP_DIR/ffprobe.out"
env -u no_proxy -u NO_PROXY ffmpeg -hide_banner -loglevel error \
  -http_proxy "http://127.0.0.1:$PROXY_PORT" \
  -i "$URL" -f null -

# Every generated segment must appear in Squid's access log, not just the
# top-level playlist. This checks HLS child-resource retrieval behavior.
ACCESS_LOG="$TMP_DIR/squid-access.log"
sudo grep -q "playlist.m3u8" "$ACCESS_LOG" || {
  echo "Squid did not record the HLS playlist request."
  sudo cat "$ACCESS_LOG"
  exit 1
}
SEGMENT_COUNT=0
for segment in "$TMP_DIR"/segment*.ts; do
  [[ -f "$segment" ]] || continue
  name="$(basename "$segment")"
  if ! sudo grep -q "$name" "$ACCESS_LOG"; then
    echo "Squid did not record HLS child segment: $name"
    sudo cat "$ACCESS_LOG"
    exit 1
  fi
  SEGMENT_COUNT=$((SEGMENT_COUNT + 1))
done
if [[ "$SEGMENT_COUNT" -lt 1 ]]; then
  echo "The HLS fixture did not produce any child segments."
  exit 1
fi

# A redirect from the permitted fixture to loopback:443 must be rejected by
# Squid. If FFmpeg follows it directly, no TCP_DENIED record will exist.
if env -u no_proxy -u NO_PROXY ffprobe -v error -http_proxy "http://127.0.0.1:$PROXY_PORT" \
  -show_entries format=duration \
  "http://127.0.0.1:$ORIGIN_PORT/redirect.ts" \
  >"$TMP_DIR/redirect.out" 2>"$TMP_DIR/redirect.err"; then
  echo "FFprobe unexpectedly succeeded after redirecting to loopback."
  exit 1
fi
if ! sudo grep -E 'TCP_DENIED/403.*127\.0\.0\.1:443|127\.0\.0\.1:443.*TCP_DENIED/403' "$ACCESS_LOG" >/dev/null; then
  echo "Squid did not record a 403 denial for the loopback redirect target."
  sudo cat "$ACCESS_LOG"
  cat "$TMP_DIR/redirect.err"
  exit 1
fi

echo "FFmpeg/ffprobe proxy integration passed: HLS playlist and $SEGMENT_COUNT child segment(s) traversed Squid; loopback redirect was denied."
echo "This test does not prove DNS-rebinding resistance, public CDN playback, or host-level direct-egress enforcement."
