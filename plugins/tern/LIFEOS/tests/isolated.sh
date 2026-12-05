#!/usr/bin/env bash
# Isolated Life OS plugin test. Usage: isolated.sh [--e2e]
# Runs under a systemd user scope with its own Tern config dir and daemon
# socket. Never touches the real Tern session.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
pkg="$(dirname "$here")"
mode="unit"
case "${1:-}" in
  "") ;;
  --e2e) mode="e2e" ;;
  *) echo "usage: isolated.sh [--e2e]" >&2; exit 64 ;;
esac

if [ "$mode" = "e2e" ]; then
  echo "e2e not implemented"
  exit 2
fi

if [ -z "${LIFEOS_UNDER_SCOPE:-}" ]; then
  scratch="$(mktemp -d -p /var/tmp lifeos-tern.XXXXXX)"
  rc=0
  systemd-run --user --scope --collect --quiet \
    --property=RuntimeMaxSec=120s \
    env LIFEOS_UNDER_SCOPE=1 LIFEOS_SCRATCH="$scratch" \
    bash "$here/isolated.sh" "$@" || rc=$?
  rm -rf "$scratch"
  exit "$rc"
fi

scratch="${LIFEOS_SCRATCH:?scratch directory}"
export TERN_CONFIG_DIR="$scratch/config"
export TERN_DAEMON_SOCKET="$scratch/daemon.sock"
export STENCIL_LOG_DIR="$scratch/logs"
export LIFEOS_PACKAGE_DIR="$pkg"
mkdir -p "$TERN_CONFIG_DIR" "$STENCIL_LOG_DIR"
serve_pid=

cleanup() {
  if [ -S "$scratch/serve.sock" ]; then
    timeout -k 1s 5s tern ctl --control "$scratch/serve.sock" quit >/dev/null 2>&1 || true
  fi
  if [ -n "$serve_pid" ]; then
    for _ in $(seq 1 50); do kill -0 "$serve_pid" 2>/dev/null || break; sleep 0.1; done
    kill -TERM "$serve_pid" 2>/dev/null || true
    wait "$serve_pid" 2>/dev/null || true
  fi
}
trap cleanup EXIT

fail() { echo "$*" >&2; echo FAIL; exit 1; }

plugin_dir="$(tern plugin dir)"
case "$plugin_dir" in
  "$TERN_CONFIG_DIR"/*) ;;
  *) fail "refusing to link; wrong plugin directory: $plugin_dir" ;;
esac
test ! -e "$TERN_DAEMON_SOCKET" || fail "stale daemon socket: $TERN_DAEMON_SOCKET"

tern plugin link "$pkg" >"$scratch/link.out" 2>&1 || { cat "$scratch/link.out" >&2; fail "plugin link failed"; }

setsid tern serve --control "$scratch/serve.sock" >"$scratch/serve.log" 2>&1 &
serve_pid=$!
ready=0
for _ in $(seq 1 100); do
  if tern ctl --control "$scratch/serve.sock" state >/dev/null 2>&1; then ready=1; break; fi
  sleep 0.1
done
[ "$ready" -eq 1 ] || { cat "$scratch/serve.log" >&2; fail "isolated session did not start"; }

tern plugin list --json >"$scratch/list.json" 2>&1 || true
grep -q '"lifeos"' "$scratch/list.json" || { cat "$scratch/list.json" >&2; fail "lifeos not in plugin list"; }
echo "plugin list: lifeos present"

# Run every tests/*_test.luau through the shot scenario.
if tern shot "$here/run.txt" --out "$scratch/shots" >"$scratch/shot.out" 2>&1 \
   && ! grep -q "run(s) failed" "$scratch/shot.out"; then
  cat "$scratch/shot.out"
  echo PASS
else
  cat "$scratch/shot.out" >&2
  fail "tests failed"
fi

# e2e hook for a later builder: open the panel block, drop a fixture command
# into a temp spool, assert the page change via `tern capture <block> --surfaces`
# and the outbox result. Not called in unit mode.
lifeos_e2e() { :; }
