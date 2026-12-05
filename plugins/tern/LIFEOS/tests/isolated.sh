#!/usr/bin/env bash
# Isolated Life OS plugin test. Usage: isolated.sh [--e2e]
# Runs under a systemd user scope with its own Tern config dir and daemon
# socket. Never touches the real Tern session.
set -euo pipefail
[ -z "${LIFEOS_TRACE:-}" ] || set -x

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
pkg="$(dirname "$here")"
mode="unit"
case "${1:-}" in
  "") ;;
  --e2e) mode="e2e" ;;
  *) echo "usage: isolated.sh [--e2e]" >&2; exit 64 ;;
esac

if [ -z "${LIFEOS_UNDER_SCOPE:-}" ]; then
  scratch="$(mktemp -d -p /var/tmp lifeos-tern.XXXXXX)"
  rc=0
  unit="lifeos-tern-$$"
  systemd-run --user --scope --collect --quiet --unit="$unit" \
    --property=RuntimeMaxSec=240s \
    env LIFEOS_UNDER_SCOPE=1 LIFEOS_SCRATCH="$scratch" \
    bash "$here/isolated.sh" "$@" || rc=$?
  systemctl --user stop "$unit.scope" >/dev/null 2>&1 || true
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

win_pid=
xvfb_pid=
stop_serve() {
  if [ -S "$scratch/serve.sock" ]; then
    timeout -k 1s 5s tern ctl --control "$scratch/serve.sock" quit >/dev/null 2>&1 || true
  fi
  if [ -n "$serve_pid" ]; then
    for _ in $(seq 1 50); do kill -0 "$serve_pid" 2>/dev/null || break; sleep 0.1; done
    kill -TERM "$serve_pid" 2>/dev/null || true
    wait "$serve_pid" 2>/dev/null || true
    serve_pid=
  fi
}
cleanup() {
  stop_serve
  if [ -S "$scratch/win.sock" ]; then
    timeout -k 1s 5s tern ctl --control "$scratch/win.sock" quit >/dev/null 2>&1 || true
  fi
  if [ -n "$win_pid" ]; then
    for _ in $(seq 1 50); do kill -0 "$win_pid" 2>/dev/null || break; sleep 0.1; done
    kill -TERM "$win_pid" 2>/dev/null || true
  fi
  # The window's quit ends its isolated daemon; the scope stop in the wrapper is the backstop.
  [ -n "$xvfb_pid" ] && kill -TERM "$xvfb_pid" 2>/dev/null || true
  wait 2>/dev/null || true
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
  echo "unit tests: ok"
  if [ "$mode" = "unit" ]; then echo PASS; fi
else
  cat "$scratch/shot.out" >&2
  fail "tests failed"
fi


[ "$mode" = "e2e" ] || exit 0

# ---- e2e: a real Tern window under Xvfb, in this isolated config ----
stop_serve
export HOME="$scratch/home"
mkdir -p "$HOME"
spool="$scratch/spool"
mkdir -p "$spool/inbox" "$spool/outbox"
win="$scratch/win.sock"
shot="$scratch/shot.txt"

# The spool root is the plugin's key-value store, read at host start.
mkdir -p "$TERN_CONFIG_DIR/plugin-data/lifeos"
printf '{"lifeos.spool":"%s"}\n' "$spool" >"$TERN_CONFIG_DIR/plugin-data/lifeos/kv.json"

Xvfb -displayfd 5 -screen 0 1280x800x24 -nolisten tcp 5>"$scratch/display" >"$scratch/xvfb.log" 2>&1 &
xvfb_pid=$!
for _ in $(seq 1 50); do [ -s "$scratch/display" ] && break; sleep 0.1; done
[ -s "$scratch/display" ] || fail "Xvfb did not start"
export DISPLAY=":$(tr -d '[:space:]' <"$scratch/display")"

setsid tern --control "$win" >"$scratch/window.log" 2>&1 &
win_pid=$!
ready=0
for _ in $(seq 1 150); do
  if tern ctl --control "$win" state >/dev/null 2>&1; then ready=1; break; fi
  sleep 0.2
done
[ "$ready" -eq 1 ] || { tail -20 "$scratch/window.log" >&2; fail "window did not start"; }

# retry CMD...: the window takes a moment to see a session the daemon just made.
retry() {
  local out
  for _ in $(seq 1 25); do
    if out="$("$@" 2>&1)" && ! printf '%s' "$out" | grep -q '"ok": *false'; then return 0; fi
    sleep 0.3
  done
  echo "$out" >&2
  return 1
}
tern new session lifeos >/dev/null || fail "tern new session failed"
retry tern ctl --control "$win" session switch lifeos || fail "session switch failed"
retry tern ctl --control "$win" plugins run plugin.lifeos.open_panel || fail "open_panel failed"

block=""
for _ in $(seq 1 50); do
  block="$(tern ls --json | python3 -c '
import json, sys
def walk(o):
    if isinstance(o, dict):
        if o.get("program") == "lifeos.panel" and "id" in o:
            print(o["id"]); sys.exit(0)
        for v in o.values(): walk(v)
    elif isinstance(o, list):
        for v in o: walk(v)
walk(json.load(sys.stdin))' 2>/dev/null || true)"
  [ -n "$block" ] && break
  sleep 0.2
done
[ -n "$block" ] || { tern ls --json >&2 || true; fail "open_panel did not open the panel block"; }
echo "e2e: panel block $block opened by plugin.lifeos.open_panel"

# The surface text capture only holds plain text nodes, so read the window's DOM tree
# instead: every text node, one per line, with the selected tab marked "[tab] NAME".
capture() {
  tern ctl --control "$win" tree 2>&1 | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception as e:
    print("tree unreadable:", e); sys.exit(0)
def walk(n):
    if isinstance(n, dict):
        t = n.get("text")
        if t:
            print(("[tab] " if n.get("aria-selected") == "true" else "") + t)
        for c in n.get("children", []): walk(c)
    elif isinstance(n, list):
        for c in n: walk(c)
walk(d.get("tree", d))' >"$shot" 2>&1 || true
}
# wait_for DESCRIPTION SECONDS PATTERN [absent]
wait_for() {
  local what="$1" secs="$2" pat="$3" want="${4:-present}" end
  end=$((SECONDS + secs))
  while [ "$SECONDS" -lt "$end" ]; do
    capture
    if [ "$want" = present ]; then grep -qF -- "$pat" "$shot" && { echo "ok: $what"; grep -F -- "$pat" "$shot" | head -2 | sed 's/^/    capture: /'; return 0; }
    else grep -qF -- "$pat" "$shot" || { echo "ok: $what"; return 0; }; fi
    sleep 0.3
  done
  cat "$shot" >&2
  fail "e2e: $what (waited ${secs}s for '$pat' $want)"
}
drop_command() { # SEQ UUID ACTION ARGS-JSON
  printf '{"v": 1, "request_id": "%s", "action": "%s", "args": %s, "lang": "en"}' "$2" "$3" "$4" >"$spool/inbox/.stage-$1"
  mv "$spool/inbox/.stage-$1" "$spool/inbox/$1-$2.json"
}
wait_outbox() { # UUID PAGE
  local f="$spool/outbox/$1.json" end=$((SECONDS + 10))
  while [ "$SECONDS" -lt "$end" ]; do
    if [ -s "$f" ] && python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
assert d["status"] == "applied" and d.get("page") == sys.argv[2], d' "$f" "$2" 2>/dev/null; then
      echo "ok: outbox $1 -> $(cat "$f")"; return 0
    fi
    sleep 0.3
  done
  fail "e2e: no applied outbox result with page $2 for $1 ($(cat "$f" 2>/dev/null || echo missing))"
}

# 1. manifest published at host start
[ -s "$spool/manifest.json" ] || fail "e2e: manifest.json missing"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["v"]==1 and len(d["commands"])>=5' "$spool/manifest.json" || fail "e2e: manifest.json invalid"
echo "ok: manifest.json present ($(wc -c <"$spool/manifest.json") bytes)"
wait_for "initial page today" 10 "Morning plan"

# 2. listening
printf '{"listening": true, "last_heard": null}' >"$spool/state.json"
wait_for "status shows Listening" 8 "Listening…"
printf '{"listening": false, "last_heard": null}' >"$spool/state.json"
wait_for "Listening cleared" 8 "Listening…" absent

# 3. last_heard shows, then is gone 15 s after first seen
printf '{"listening": false, "last_heard": {"text": "show week", "at": 1760000000, "matched": true}}' >"$spool/state.json"
heard_start=$SECONDS
wait_for "status shows Heard" 8 'Heard: "show week"'
sleep 8
capture; grep -qF 'Heard: "show week"' "$shot" || fail "e2e: Heard vanished before 15 s"
echo "ok: Heard still visible $((SECONDS - heard_start)) s after first seen"
wait_for "Heard gone after 15 s" 15 'Heard: "show week"' absent
echo "ok: Heard gone $((SECONDS - heard_start)) s after first seen"

# 4. a fixture command changes the page and writes the outbox result
id1="3f6c1d9e-5b7a-4c2e-9a41-8d0e2b6f7a13"
drop_command 000000000001 "$id1" show_page '{"page": "week"}'
wait_for "page changed to week" 8 "This week"
wait_outbox "$id1" week
[ ! -e "$spool/inbox/000000000001-$id1.json" ] || fail "e2e: inbox file not claimed"

# 5. the timer still ticks after 20 s
sleep 20
id2="9b2e7a50-1c44-4f0e-8d3b-6a5f2c1e0d99"
drop_command 000000000002 "$id2" show_page '{"page": "notes"}'
wait_for "page changed to notes after 20 s idle" 8 "No notes yet"
wait_outbox "$id2" notes

echo "e2e: all assertions held"
echo PASS
