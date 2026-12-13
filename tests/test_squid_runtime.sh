#!/usr/bin/env bash
# Runtime smoke test for the Squid media policy.
# This proves the running proxy rejects loopback destinations; it does not
# prove DNS-rebinding resistance or prevent a client from bypassing the proxy.
set -euo pipefail

CONFIG="${GITHUB_WORKSPACE:-$(pwd)}/deploy/squid/mlbb-media.conf"
ORIGIN_PORT=18765
PROXY_PORT=3128
TMP_DIR="$(mktemp -d)"
SQUID_PID=""
ORIGIN_PID=""

cleanup() {
  if [[ -n "$SQUID_PID" ]]; then
    sudo squid -k shutdown -f "$CONFIG" >/dev/null 2>&1 || true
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

python3 -m http.server "$ORIGIN_PORT" --bind 127.0.0.1 \
  >"$TMP_DIR/origin.log" 2>&1 &
ORIGIN_PID=$!

sudo squid -N -f "$CONFIG" >"$TMP_DIR/squid.log" 2>&1 &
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

# HTTPS CONNECT to a non-443 destination must be rejected before tunnelling.
CONNECT_STATUS="$(curl --silent --show-error --noproxy "" \
  --proxy "http://127.0.0.1:$PROXY_PORT" \
  --connect-timeout 2 --max-time 3 \
  --proxytunnel "https://127.0.0.1:$ORIGIN_PORT/" \
  -o /dev/null -w "%{http_code}" 2>/dev/null || true)"
if [[ "$CONNECT_STATUS" != "403" ]]; then
  echo "Expected Squid to deny CONNECT to non-443 port with 403; got '${CONNECT_STATUS:-no response}'"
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
