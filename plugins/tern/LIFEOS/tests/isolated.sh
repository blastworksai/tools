#!/usr/bin/env bash
# Isolated Life OS plugin test. Usage: isolated.sh [--e2e]
#
# Two roles in one file.
#  * The wrapper (no LIFEOS_WORKER_* variables) makes its own private scratch root
#    with mktemp, writes a nonce file into it, starts the worker inside a uniquely
#    named systemd user scope and removes only that root on exit, interrupt or
#    termination. It refuses an inherited LIFEOS_UNDER_SCOPE or LIFEOS_SCRATCH.
#  * The worker refuses to run unless its own cgroup is the scope the wrapper named
#    and the scratch root holds the wrapper's nonce. An inherited variable alone
#    never lets it act, so it cannot reach an existing Tern config or socket.
# The worker sets HOME and every Tern path before its first Tern command.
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

refuse() { echo "refusing: $*" >&2; echo FAIL; exit 64; }

# cgroup_in_scope UNIT FILE: true when one whole path component of a cgroup line equals UNIT.scope.
# A longer name that merely starts or ends the same way does not match.
cgroup_in_scope() {
  awk -F: -v want="$1.scope" '
    { p = $0; sub(/^[^:]*:[^:]*:/, "", p); n = split(p, a, "/")
      for (i = 1; i <= n; i++) if (a[i] == want) found = 1 }
    END { exit found ? 0 : 1 }' "$2"
}
cgroup_selftest() {
  local u="lifeos-tern-00000000-0000-0000-0000-000000000000" f
  f="$(mktemp -p "${TMPDIR:-/tmp}" lifeos-cg.XXXXXX)"
  printf '0::/user.slice/%s.scope\n' "$u" >"$f"
  cgroup_in_scope "$u" "$f" || { rm -f -- "$f"; refuse "cgroup self-test: exact scope not matched"; }
  printf '0::/user.slice/x/%s.scope/sub\n' "$u" >"$f"
  cgroup_in_scope "$u" "$f" || { rm -f -- "$f"; refuse "cgroup self-test: scope with child not matched"; }
  for bad in "0::/user.slice/%s.scope-evil" "0::/user.slice/x-%s.scope" "0::/user.slice/%s.scopes/a" "0::/user.slice/a%s.scope"; do
    # shellcheck disable=SC2059
    printf "$bad\n" "$u" >"$f"
    if cgroup_in_scope "$u" "$f"; then rm -f -- "$f"; refuse "cgroup self-test: accepted $bad"; fi
  done
  rm -f -- "$f"
}
cgroup_selftest

if [ -z "${LIFEOS_WORKER_UNIT:-}" ]; then
  # ---- wrapper ----
  for v in LIFEOS_UNDER_SCOPE LIFEOS_SCRATCH LIFEOS_WORKER_NONCE; do
    [ -z "${!v:-}" ] || refuse "inherited $v; this script makes its own scratch root and scope"
  done
  scratch="$(mktemp -d -p /var/tmp lifeos-tern.XXXXXX)"
  nonce="$(cat /proc/sys/kernel/random/uuid)"
  unit="lifeos-tern-$(cat /proc/sys/kernel/random/uuid)"
  (umask 077; printf '%s\n' "$nonce" >"$scratch/.nonce")
  rc=0
  sp=
  wrapper_cleanup() {
    trap - EXIT INT TERM
    # The unit name is unique to this run, so stopping it can only stop this run's processes.
    systemctl --user stop "$unit.scope" >/dev/null 2>&1 || true
    if [ -n "$sp" ]; then wait "$sp" 2>/dev/null || true; fi
    # Only the path this wrapper made with mktemp.
    case "$scratch" in /var/tmp/lifeos-tern.??????) rm -rf -- "$scratch" ;; esac
  }
  trap wrapper_cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  systemd-run --user --scope --collect --quiet --unit="$unit" \
    --property=RuntimeMaxSec=420s \
    env LIFEOS_WORKER_UNIT="$unit" LIFEOS_WORKER_NONCE="$nonce" LIFEOS_SCRATCH="$scratch" \
    bash "$here/isolated.sh" "$@" &
  sp=$!
  wait "$sp" || rc=$?
  sp=
  exit "$rc"
fi

# ---- worker: prove where it runs before it touches anything ----
unit="$LIFEOS_WORKER_UNIT"
nonce="${LIFEOS_WORKER_NONCE:?nonce}"
scratch="${LIFEOS_SCRATCH:?scratch directory}"
[[ "$unit" =~ ^lifeos-tern-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] \
  || refuse "bad unit name"
cgroup_in_scope "$unit" /proc/self/cgroup || refuse "not running inside scope $unit"
[[ "$scratch" =~ ^/var/tmp/lifeos-tern\.[A-Za-z0-9]{6}$ ]] || refuse "scratch is not a wrapper mktemp root"
{ [ -d "$scratch" ] && [ ! -L "$scratch" ] && [ -O "$scratch" ]; } || refuse "scratch is not a private directory of this user"
[ "$(cat -- "$scratch/.nonce" 2>/dev/null || true)" = "$nonce" ] || refuse "scratch root was not made by the wrapper"
[ ! -e "$scratch/config" ] || refuse "scratch root is not fresh"

# Every path Tern could read or write moves into the scratch root before the first Tern command.
export HOME="$scratch/home"
export XDG_CONFIG_HOME="$HOME/.config" XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state" XDG_CACHE_HOME="$HOME/.cache"
export TERN_CONFIG_DIR="$scratch/config"
export TERN_DAEMON_SOCKET="$scratch/daemon.sock"
export STENCIL_LOG_DIR="$scratch/logs"
export LIFEOS_PACKAGE_DIR="$pkg"
mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_CACHE_HOME" "$TERN_CONFIG_DIR" "$STENCIL_LOG_DIR"

serve_pid=
win_pid=
xvfb_pid=

# stop_job PID: wait for a background job of this shell, then end its process group.
# The pid is trusted only while bash lists it as a running job, so a recycled pid is never signalled.
# Each job was started with setsid, so its process group id is its pid.
stop_job() {
  local pid="$1" i
  [ -n "$pid" ] || return 0
  for i in $(seq 1 50); do jobs -rp | grep -qx "$pid" || return 0; sleep 0.1; done
  kill -TERM -- "-$pid" 2>/dev/null || true
  for i in $(seq 1 20); do jobs -rp | grep -qx "$pid" || return 0; sleep 0.1; done
  kill -KILL -- "-$pid" 2>/dev/null || true
}
stop_serve() {
  if [ -S "$scratch/serve.sock" ]; then
    timeout -k 1s 5s tern ctl --control "$scratch/serve.sock" quit >/dev/null 2>&1 || true
  fi
  stop_job "$serve_pid"
  serve_pid=
}
stop_window() {
  if [ -S "$scratch/win.sock" ]; then
    timeout -k 1s 5s tern ctl --control "$scratch/win.sock" quit >/dev/null 2>&1 || true
  fi
  stop_job "$win_pid"
  win_pid=
}
cleanup() {
  trap - EXIT INT TERM
  stop_serve
  stop_window
  # The window's quit ends its isolated daemon; the wrapper's scope stop is the backstop.
  if [ -n "$xvfb_pid" ]; then kill -TERM -- "-$xvfb_pid" 2>/dev/null || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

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
spool="$scratch/spool"
mkdir -p "$spool/inbox" "$spool/outbox"
win="$scratch/win.sock"
shot="$scratch/shot.txt"

# The spool root is the plugin's key-value store, read at host start.
mkdir -p "$TERN_CONFIG_DIR/plugin-data/lifeos"
printf '{"lifeos.spool":"%s"}\n' "$spool" >"$TERN_CONFIG_DIR/plugin-data/lifeos/kv.json"

setsid Xvfb -displayfd 5 -screen 0 1280x800x24 -nolisten tcp 5>"$scratch/display" >"$scratch/xvfb.log" 2>&1 &
xvfb_pid=$!
for _ in $(seq 1 50); do [ -s "$scratch/display" ] && break; sleep 0.1; done
[ -s "$scratch/display" ] || fail "Xvfb did not start"
export DISPLAY=":$(tr -d '[:space:]' <"$scratch/display")"

start_window() {
  setsid tern --control "$win" >>"$scratch/window.log" 2>&1 &
  win_pid=$!
  local ready=0
  for _ in $(seq 1 150); do
    if tern ctl --control "$win" state >/dev/null 2>&1; then ready=1; break; fi
    sleep 0.2
  done
  [ "$ready" -eq 1 ] || { tail -20 "$scratch/window.log" >&2; fail "window did not start"; }
}
start_window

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
  block="$(tern ls --json | python3 -I -c '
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
# A capture is valid only when the tree parses and the panel's tab strip is in it, so a
# failed capture can never satisfy an absent-text check.
capture() {
  tern ctl --control "$win" tree 2>&1 | python3 -I -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception as e:
    print("tree unreadable:", e); sys.exit(1)
lines = []
def walk(n):
    if isinstance(n, dict):
        t = n.get("text")
        if t:
            lines.append(("[tab] " if n.get("aria-selected") == "true" else "") + t)
        for c in n.get("children", []): walk(c)
    elif isinstance(n, list):
        for c in n: walk(c)
walk(d.get("tree", d) if isinstance(d, dict) else d)
print("\n".join(lines))
if not any(l.startswith("[tab] ") for l in lines):
    print("no selected panel tab in the capture", file=sys.stderr); sys.exit(1)' >"$shot" 2>&1
}
# wait_for DESCRIPTION SECONDS PATTERN [absent]
wait_for() {
  local what="$1" secs="$2" pat="$3" want="${4:-present}" end
  end=$((SECONDS + secs))
  while [ "$SECONDS" -lt "$end" ]; do
    if capture; then
      if [ "$want" = present ]; then
        grep -qF -- "$pat" "$shot" && { echo "ok: $what"; grep -F -- "$pat" "$shot" | head -2 | sed 's/^/    capture: /'; return 0; }
      else
        grep -qF -- "$pat" "$shot" || { echo "ok: $what"; return 0; }
      fi
    fi
    sleep 0.3
  done
  cat "$shot" >&2
  fail "e2e: $what (waited ${secs}s for '$pat' $want)"
}
now_ms() { echo $(( $(date +%s%N) / 1000000 )); }
drop_command() { # SEQ UUID ACTION ARGS-JSON
  printf '{"v": 1, "request_id": "%s", "action": "%s", "args": %s, "lang": "en"}' "$2" "$3" "$4" >"$spool/inbox/.stage-$1"
  mv "$spool/inbox/.stage-$1" "$spool/inbox/$1-$2.json"
}
# result_is FILE ID STATUS PAGE: explicit checks, so no optimiser flag can turn them off.
# `v` must be the integer 1 (not true) and request_id the exact fixture id.
result_is() {
  python3 -I -c '
import json, sys
f, rid, status, page = sys.argv[1:5]
try:
    d = json.load(open(f))
except Exception as e:
    print("unparsable result:", e, file=sys.stderr); sys.exit(1)
ok = (isinstance(d, dict) and type(d.get("v")) is int and d["v"] == 1 and d.get("request_id") == rid
      and d.get("status") == status and d.get("page", "") == page and "error" not in d)
if not ok:
    print("unexpected result:", d, file=sys.stderr); sys.exit(1)' "$1" "$2" "$3" "$4" 2>/dev/null
}
# The checker itself is proven first: a wrong id, `v: true`, `v: 1.0` or a stray error must be refused.
result_is_selftest() {
  local f="$scratch/selftest-result.json" rid="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" body
  printf '{"v": 1, "request_id": "%s", "status": "applied", "page": "week"}' "$rid" >"$f"
  result_is "$f" "$rid" applied week || fail "e2e: result checker refuses a good result"
  for body in \
    '{"v": 1, "request_id": "other-id", "status": "applied", "page": "week"}' \
    '{"v": true, "request_id": "RID", "status": "applied", "page": "week"}' \
    '{"v": 1.0, "request_id": "RID", "status": "applied", "page": "week"}' \
    '{"v": 1, "request_id": "RID", "status": "applied", "page": "week", "error": "x"}' \
    '{"v": 1, "request_id": "RID", "status": "failed", "page": "week"}'; do
    printf '%s' "${body//RID/$rid}" >"$f"
    if result_is "$f" "$rid" applied week; then fail "e2e: result checker accepted $body"; fi
  done
  rm -f -- "$f"
}
result_is_selftest
echo "ok: result checker self-test"
wait_outbox() { # UUID PAGE [STATUS]
  local f="$spool/outbox/$1.json" end=$((SECONDS + 10)) status="${3:-applied}"
  while [ "$SECONDS" -lt "$end" ]; do
    if [ -s "$f" ] && result_is "$f" "$1" "$status" "$2"; then
      echo "ok: outbox $1 -> $(cat "$f")"; return 0
    fi
    sleep 0.3
  done
  fail "e2e: no $status outbox result with page '$2' for $1 ($(cat "$f" 2>/dev/null || echo missing))"
}

# 1. manifest published at host start
[ -s "$spool/manifest.json" ] || fail "e2e: manifest.json missing"
python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
if not (type(d.get("v")) is int and d["v"] == 1 and len(d.get("commands", [])) >= 5):
    sys.exit(1)' "$spool/manifest.json" || fail "e2e: manifest.json invalid"
echo "ok: manifest.json present ($(wc -c <"$spool/manifest.json") bytes)"
wait_for "initial page today" 10 "Morning plan"

# 2. listening
printf '{"listening": true, "last_heard": null}' >"$spool/state.json"
wait_for "status shows Listening" 8 "Listening…"
printf '{"listening": false, "last_heard": null}' >"$spool/state.json"
wait_for "Listening cleared" 8 "Listening…" absent

# 3. last_heard shows, then is gone 15 s after the plugin first saw it
printf '{"listening": false, "last_heard": {"text": "show week", "at": 1760000000, "matched": true}}' >"$spool/state.json"
wait_for "status shows Heard" 8 'Heard: "show week"'
heard_start="$(now_ms)"
sleep 8
capture || fail "e2e: capture failed while checking Heard"
grep -qF 'Heard: "show week"' "$shot" || fail "e2e: Heard vanished before 15 s"
echo "ok: Heard still visible $(( ($(now_ms) - heard_start) / 1000 )) s after first seen"
wait_for "Heard gone" 20 'Heard: "show week"' absent
heard_ms=$(( $(now_ms) - heard_start ))
# Seen at most about a second after the plugin first saw it, gone within a poll of 15 s.
{ [ "$heard_ms" -ge 14000 ] && [ "$heard_ms" -le 16500 ]; } \
  || fail "e2e: Heard gone ${heard_ms} ms after first seen, expected 14000 to 16500"
echo "ok: Heard gone ${heard_ms} ms after first seen"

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

# 6. a request with a page that is not in the manifest is refused and shows nothing
id3="5d1b8c20-7e3f-4a6d-b2c9-0f4a9e1d7c35"
drop_command 000000000003 "$id3" show_page '{"page": "nowhere"}'
end=$((SECONDS + 10))
while [ "$SECONDS" -lt "$end" ] && [ ! -s "$spool/outbox/$id3.json" ]; do sleep 0.3; done
python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
if not (type(d.get("v")) is int and d["v"] == 1 and d.get("request_id") == sys.argv[2]
        and d.get("status") == "failed" and d.get("error") == "bad_args" and "page" not in d):
    print("unexpected result:", d, file=sys.stderr); sys.exit(1)' "$spool/outbox/$id3.json" "$id3" \
  || fail "e2e: bad page was not refused with bad_args"
echo "ok: outbox $id3 -> $(cat "$spool/outbox/$id3.json")"

# 7. restart: the seen-set survives a daemon restart, so a re-sent id is answered duplicate and not applied.
# The plugin host starts with its first command after a restart; the result file is the proof here,
# because a restored window may show either the restored or the newly opened panel.
stop_window
rm -f "$win"
start_window
retry tern ctl --control "$win" session switch lifeos || fail "session switch failed after restart"
retry tern ctl --control "$win" plugins run plugin.lifeos.open_panel || fail "open_panel failed after restart"
rm -f "$spool/outbox/$id2.json"
drop_command 000000000004 "$id2" show_page '{"page": "today"}'
wait_outbox "$id2" "" duplicate
id4="0a7c3e91-2b6d-4f58-9e14-c3d8a1b5f620"
drop_command 000000000005 "$id4" show_page '{"page": "week"}'
wait_outbox "$id4" week

echo "e2e: all assertions held"
echo PASS
