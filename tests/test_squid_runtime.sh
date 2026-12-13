#!/usr/bin/env bash
# Runtime smoke test for the Squid media policy.
# This proves the running proxy rejects loopback destinations; it does not
# prove DNS-rebinding resistance or prevent a client from bypassing the proxy.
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

# The package may auto-start its stock service on port 3128 during install.
# Stop it so this test exercises only the repository's policy configuration.
sudo systemctl stop squid.service >/dev/null 2>&1 || true
cp "$CONFIG" "$TEST_CONFIG"
printf '\npid_filename %s\n' "$TMP_DIR/squid.pid" >> "$TEST_CONFIG"
chmod 0777 "$TMP_DIR"

python3 -m http.server "$ORIGIN_PORT" --bind 127.0.0.1 \
  >"$TMP_DIR/origin.log" 2>&1 &
ORIGIN_PID=$!

sudo squid -N -f "$TEST_CONFIG" >"$TMP_DIR/squid.log" 2>&1 &
SQUID_PID=$!

for _ in $(seq 1 40); do
  curl --silent --show-error --noproxy "" \
    --proxy "http://127.0.0.1:$PROXY_PORT" \
    --connect-timeout 1 --max-time 2 \
    "http://127.0.0.1:$ORIGIN_PORT/" -o "$TMP_DIR/body" \
    -w "%{http_code}" >"$TMP_DIR/status" 2>/dev/null || true
  STATUS="$(cat "$TMP_DIR/status" 2>/dev/null || true)"
  if [[ "$STATUS" == "403" ]]; then
    break
  fi
  sleep 0.25
done

STATUS="$(cat "$TMP_DIR/status" 2>/dev/null || true)"
if [[ "$STATUS" != "403" ]]; then
  echo "Expected Squid to deny loopback HTTP destination with 403; got '${STATUS:-no response}'"
  cat "$TMP_DIR/squid.log"
  exit 1
fi

# Send CONNECT directly so the proxy's HTTP status can be checked even
# though curl reports a failed tunnel as status 000.
CONNECT_STATUS="$(python3 - "$PROXY_PORT" "$ORIGIN_PORT" <<'PY'
import socket
import sys

proxy_port, origin_port = map(int, sys.argv[1:])
with socket.create_connection(("127.0.0.1", proxy_port), timeout=3) as sock:
    request = (
        f"CONNECT 127.0.0.1:{origin_port} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{origin_port}\r\n"
        "Proxy-Connection: close\r\n\r\n"
    )
    sock.sendall(request.encode("ascii"))
    response = sock.recv(4096).decode("iso-8859-1", errors="replace")
    print(response.splitlines()[0] if response else "NO RESPONSE")
PY
)"
if [[ "$CONNECT_STATUS" != "HTTP/1.1 403 Forbidden" && "$CONNECT_STATUS" != "HTTP/1.0 403 Forbidden" ]]; then
  echo "Expected Squid to deny CONNECT to non-443 port with 403; got '${CONNECT_STATUS:-no response}'"
  cat "$TMP_DIR/squid.log"
  exit 1
fi

# Port 443 is normally permitted for CONNECT, so this separate assertion
# proves the destination ACL still blocks a private IP over an allowed port.
PRIVATE_CONNECT_STATUS="$(python3 - "$PROXY_PORT" <<'PY'
import socket
import sys

proxy_port = int(sys.argv[1])
with socket.create_connection(("127.0.0.1", proxy_port), timeout=3) as sock:
    request = (
        "CONNECT 127.0.0.1:443 HTTP/1.1\r\n"
        "Host: 127.0.0.1:443\r\n"
        "Proxy-Connection: close\r\n\r\n"
    )
    sock.sendall(request.encode("ascii"))
    response = sock.recv(4096).decode("iso-8859-1", errors="replace")
    print(response.splitlines()[0] if response else "NO RESPONSE")
PY
)"
if [[ "$PRIVATE_CONNECT_STATUS" != "HTTP/1.1 403 Forbidden" && "$PRIVATE_CONNECT_STATUS" != "HTTP/1.0 403 Forbidden" ]]; then
  echo "Expected Squid to deny CONNECT to loopback port 443 with 403; got '${PRIVATE_CONNECT_STATUS:-no response}'"
  cat "$TMP_DIR/squid.log"
  exit 1
fi

if grep -q "GET /" "$TMP_DIR/origin.log"; then
  echo "The loopback origin unexpectedly received a request."
  cat "$TMP_DIR/origin.log"
  exit 1
fi

echo "Squid runtime smoke test passed: loopback HTTP and non-443 CONNECT were denied."
echo "This test does not cover DNS rebinding, public CDN playback, redirects, HLS, or direct-egress bypass."
