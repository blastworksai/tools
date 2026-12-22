"""Devin quota, read from the Devin CLI's own `/usage` screen (Linux and macOS, needs tmux).

Devin has no quota command, only a screen. This reader starts the CLI's own
interactive screen inside tmux (a terminal emulator, so the drawn text can be
captured), types the one slash command `/usage`, reads the panel, and ends the
CLI. No model turn, no login or token file, no undocumented endpoint.

Safety model:

* tmux is only ever `<tmux> -L <socket> -f /dev/null <one of five subcommands> ...`
  in argv form. Nothing of a request reaches an argv: it is built from the
  constants here, the resolved CLI path and the user's own home.
* The only text typed is `/usage` (`TYPED`), sent literally (`-l`). The only keys
  sent are `Enter` (once, after a fresh capture proved the input line and the
  selected menu row are exactly `/usage`), then `Escape` and `C-c` to quit, and those
  only after the expected panel and its no-turn line were verified. On a trust
  question, a timeout or any unexpected screen no key is sent: the owned processes
  are stopped and nothing more.
* The CLI's trust question is never answered. The CLI's own trust list is read
  first (`trusted_workspaces.json`, a regular file of this user, at most 64 kB)
  and the run is refused when it does not name the home.
* "No usage yet in this session." must be on the panel: that line proves no
  model turn happened, otherwise the screen is refused.
* `kill-server` runs in a `finally`; its result is checked, and the pane's process
  group is killed when it failed or the pane PID is known. The socket file is
  removed only after the server is proven gone (the socket refuses a connection).
* One absolute deadline (`WHOLE_SECONDS`, from `new_deadline()`, started before the
  auth call) covers auth, screen and cleanup. The last `CLEANUP_RESERVE` seconds
  belong to cleanup alone: every call is capped to the time left, and when the
  reserve starts the polite quit is skipped for an immediate `kill-server`. A capture
  that returns after the work window is never accepted.

Outcomes, never an exception: ok, untrusted_folder, trust_unreadable,
unexpected_screen, parse_failed, timeout, no_program, bad_start_folder,
command_failed, output_too_large, no_tmux, unsupported_os. Only picked,
validated fields leave this module; the raw screen never does.
"""
from __future__ import annotations

import json
import math
import os
import re
import signal
import socket as socketlib
import stat
import time
from datetime import UTC, datetime, timedelta

from usage_service import process_supervisor

TRUST_FILE = ".local/share/devin/cli/trusted_workspaces.json"
MAX_TRUST_BYTES = 64 * 1024
MAX_RESET_DAYS = 31
NO_TURN_LINE = "No usage yet in this session."
# What the CLI draws before the selected menu row: "│" up to 3000.17, "┃" from 3000.18.
MENU_MARKS = ("│", "┃")
SESSION = "r"
# The five tmux subcommands this module may use, and nothing else.
SUBCOMMANDS = ("new-session", "send-keys", "capture-pane", "list-panes", "kill-server")
# The three key names this module may send. Text is typed with -l and is separate.
KEYS = ("Enter", "Escape", "C-c")
# The closed set of text that may be typed.
TYPED = frozenset({"/usage"})
COMMAND = "/usage"
QUIT_KEYS = ("Escape", "C-c", "C-c")

COLUMNS, ROWS = 120, 45
READY_SECONDS = 20
MENU_SECONDS = 5
PANEL_SECONDS = 10
QUIT_SECONDS = 4
# The helper is killed at 75 s (usage_service/profiles.py). The whole Devin read, auth
# call first, must end well inside it; the last CLEANUP_RESERVE seconds are for cleanup.
WHOLE_SECONDS = 58
CLEANUP_RESERVE = 8
POLL_SECONDS = 1.0
QUIT_GAP_SECONDS = 0.3
TMUX_CALL_SECONDS = 5
MAX_CAPTURE = 64 * 1024

_DURATION = re.compile(
    r"^(?:(?P<d1>\d{1,3})d (?P<h1>\d{1,2})h|(?P<h2>\d{1,3})h (?P<m2>\d{1,2})m"
    r"|(?P<m3>\d{1,5})m|(?P<d4>\d{1,3})d|(?P<h5>\d{1,4})h)$"
)
_WINDOW = re.compile(
    r"^(?P<key>Daily|Weekly)\s+(?P<bar>\S+)\s+(?P<pct>\d{1,3}(?:\.\d{1,2})?)% used"
    r" · resets in (?P<dur>.+)$"
)


def _lines(text):
    return [line.rstrip() for line in text.splitlines()]


# -- the proofs (predicates on the captured screen text)

def is_trust(text):
    return any("Do you trust the authors of this directory?" in line for line in _lines(text))


def is_ready(text):
    lines = _lines(text)
    return (not is_trust(text)
            and any("Devin CLI" in line for line in lines)
            and any(line.strip() == "● ~/" for line in lines)
            and any(line.startswith("❭") for line in lines))


def menu_ok(text):
    """The input line is exactly `❭ /usage`, exactly one line carries a mark, it stands
    below the input (the CLI echoes a sent command above it with the same mark), and its
    command is exactly `/usage` (a skill row below it would be a model turn)."""
    lines = _lines(text)
    inputs = [line for line in lines if line.startswith("❭")]
    marked = [line for line in lines if line.lstrip().startswith(MENU_MARKS)]
    if len(inputs) != 1 or inputs[0] != "❭ /usage" or len(marked) != 1:
        return False
    if lines.index(marked[0]) < lines.index(inputs[0]):
        return False
    words = marked[0].split()
    return len(words) >= 2 and words[0] in MENU_MARKS and words[1] == "/usage"


def is_panel(text):
    lines = [line.strip() for line in _lines(text)]
    return ("Usage" in lines
            and any(line.startswith("Daily") for line in lines)
            and any(line.startswith("Weekly") for line in lines))


# -- the parser

def parse_duration(text):
    """The relative time as a timedelta, or None for any form that is not one of the five."""
    found = _DURATION.fullmatch(text.strip())
    if found is None:
        return None
    g = {k: int(v) for k, v in found.groupdict().items() if v is not None}
    if "d1" in g:
        if g["h1"] >= 24:
            return None
        delta = timedelta(days=g["d1"], hours=g["h1"])
    elif "h2" in g:
        if g["m2"] >= 60:
            return None
        delta = timedelta(hours=g["h2"], minutes=g["m2"])
    elif "m3" in g:
        delta = timedelta(minutes=g["m3"])
    elif "d4" in g:
        delta = timedelta(days=g["d4"])
    else:
        delta = timedelta(hours=g["h5"])
    return delta if delta <= timedelta(days=MAX_RESET_DAYS) else None


def _percent(text):
    value = float(text)
    if not math.isfinite(value) or not 0 <= value <= 100:
        return None
    return int(value) if value.is_integer() else value


def _reset_ms(now, delta):
    ms = int((now.astimezone(UTC) + delta).timestamp() * 1000)
    return ms - ms % 60_000  # cut to the whole minute


def parse_screen(text, now):
    """(outcome, data) of the final screen. Never raises."""
    try:
        stripped = [line.strip() for line in _lines(text)]
        if NO_TURN_LINE not in stripped:  # the no-turn trip-wire
            return "unexpected_screen", {}
        if stripped.count("Usage") != 1:
            return "parse_failed", {}
        found = {}
        for line in stripped:
            if line.startswith(("Daily", "Weekly")):
                m = _WINDOW.match(line)
                key = line.split()[0].lower()
                if m is None or key in found:
                    return "parse_failed", {}
                pct, delta = _percent(m.group("pct")), parse_duration(m.group("dur"))
                if pct is None or delta is None:
                    return "parse_failed", {}
                found[key] = {"key": key, "used_percent": pct, "resets_at_ms": _reset_ms(now, delta)}
        if set(found) != {"daily", "weekly"}:
            return "parse_failed", {}
        return "ok", {"windows": [found["daily"], found["weekly"]]}
    except Exception:
        return "parse_failed", {}


# -- the trust list

def check_trust(home):
    """ok, untrusted_folder (a good list that lacks the home) or trust_unreadable (missing, a
    link, another owner, over 64 kB, or not the pinned shape `{"trusted_paths": [text, ...]}`)."""
    path = os.path.join(home, TRUST_FILE)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (OSError, AttributeError):
        return "trust_unreadable"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > MAX_TRUST_BYTES:
            return "trust_unreadable"
        raw = os.read(fd, MAX_TRUST_BYTES + 1)
    except OSError:
        return "trust_unreadable"
    finally:
        os.close(fd)
    if len(raw) > MAX_TRUST_BYTES:
        return "trust_unreadable"
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        return "trust_unreadable"
    if not isinstance(doc, dict) or set(doc) != {"trusted_paths"}:
        return "trust_unreadable"
    paths = doc["trusted_paths"]
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        return "trust_unreadable"
    return "ok" if home in paths else "untrusted_folder"


# -- tmux

def find_tmux(env, home):
    """The absolute tmux path, resolved once, or None."""
    if os.path.isfile("/usr/bin/tmux") and os.access("/usr/bin/tmux", os.X_OK):
        return "/usr/bin/tmux"
    try:
        return process_supervisor.resolve_executable("tmux", env, home)
    except (OSError, ValueError):
        return None


def run_tmux(argv, *, cwd, timeout, cap, environ):
    """The one process start of this module, on USAGE's own bounded runner.
    Returns (status, stdout): status is ran, timeout, too_large or failed."""
    result = process_supervisor.run_bounded(argv, environ, cwd, timeout)
    if result.error == process_supervisor.TIMEOUT:
        return "timeout", b""
    if result.error is not None or result.status != 0:
        return "failed", b""
    if len(result.stdout) > cap:
        return "too_large", b""
    return "ran", result.stdout


class _Done(Exception):
    def __init__(self, outcome):
        super().__init__(outcome)
        self.outcome = outcome


def _failure(status):
    return {"timeout": "timeout", "too_large": "output_too_large"}.get(status, "command_failed")


def _safe_path(value):
    ok = isinstance(value, str) and 0 < len(value) <= 4096 and value.isprintable() and ";" not in value  # tmux reads ";" as a command separator
    return value if ok else None


def pane_environment(home, path=None):
    """The pane's whole environment: constants and the user's own identity, nothing inherited
    except the same executable search PATH the auth call runs with (`path`, when it is printable text)."""
    import pwd
    name = pwd.getpwuid(os.getuid()).pw_name
    search = _safe_path(path) or f"{home}/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin"
    return [
        f"HOME={home}", f"USER={name}", f"LOGNAME={name}", "SHELL=/bin/bash",
        "TERM=xterm-256color", "LANG=en_US.UTF-8", f"PATH={search}",
    ]


def new_deadline(clock=None):
    """The absolute end of one whole Devin read, started before the auth call."""
    return (clock or time.monotonic)() + WHOLE_SECONDS


def _socket_path(socket, environ):
    base = (environ or {}).get("TMUX_TMPDIR") or "/tmp"
    return os.path.join(base, f"tmux-{os.getuid()}", socket)


def server_gone(socket, environ):
    """True only when the socket proves it: no file, or a socket that refuses a connection."""
    path = _socket_path(socket, environ)
    probe = socketlib.socket(socketlib.AF_UNIX, socketlib.SOCK_STREAM)
    try:
        probe.settimeout(1.0)
        probe.connect(path)
        return False
    except (FileNotFoundError, ConnectionRefusedError):
        return True
    except OSError:
        return False
    finally:
        probe.close()


class _Driver:
    def __init__(self, tmux, socket, program, home, run, environ, sleep, clock, deadline=None):
        self.tmux, self.socket, self.program, self.home = tmux, socket, program, home
        self._run, self._environ, self._sleep, self._clock = run, environ, sleep, clock
        self.pane_pid = None
        self.started = False
        self.entered = False
        self.verified = False  # the panel and its no-turn line were both seen: quit keys may go
        self.stamp = None  # wall clock at the accepted capture
        self.deadline = deadline if deadline is not None else new_deadline(clock)
        self.work_end = self.deadline - CLEANUP_RESERVE

    def _argv(self, *sub):
        assert sub[0] in SUBCOMMANDS
        return [self.tmux, "-L", self.socket, "-f", "/dev/null", *sub]

    def _call(self, argv, cap, cleanup=False):
        """One process call, capped to the time left (work window, or the whole deadline for
        cleanup, with one second at least so the kill always gets a try)."""
        left = (self.deadline if cleanup else self.work_end) - self._clock()
        if cleanup:
            timeout = max(1.0, min(TMUX_CALL_SECONDS, left))
        else:
            timeout = min(TMUX_CALL_SECONDS, left)
            if timeout <= 0.1:
                raise _Done("timeout")
        return self._run(argv, cwd=self.home, timeout=timeout, cap=cap, environ=self._environ)

    def _tmux(self, *sub, cap=MAX_CAPTURE, cleanup=False):
        return self._call(self._argv(*sub), cap, cleanup)

    def start(self):
        program = self.program
        if not (os.path.isfile(program) and os.access(program, os.X_OK)):
            raise _Done("no_program")
        if self.work_end - self._clock() <= 0.1:
            raise _Done("timeout")
        path = (self._environ or {}).get("PATH")
        argv = self._argv(
            "new-session", "-d", "-s", SESSION, "-x", str(COLUMNS), "-y", str(ROWS),
            "-c", self.home, "--", "/usr/bin/env", "-i", *pane_environment(self.home, path), program)
        self.started = True  # from here on the finally kills the server, whatever happens
        status, _ = self._call(argv, 4096)
        if status != "ran":
            raise _Done(_failure(status))
        status, raw = self._tmux("list-panes", "-t", SESSION, "-F", "#{pane_pid}", cap=64)
        if status == "ran":
            text = raw.decode("ascii", "replace").strip()
            if text.isdigit() and int(text) > 1:
                self.pane_pid = int(text)

    def capture(self):
        status, raw = self._tmux("capture-pane", "-p", "-t", SESSION)
        if self._clock() > self.work_end:  # a capture that came back late is never accepted
            raise _Done("timeout")
        if status == "too_large":
            raise _Done("output_too_large")
        if status != "ran":
            raise _Done(_failure(status))
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise _Done("unexpected_screen") from None

    def settle(self, seconds, accept, on_timeout):
        """Capture once per poll until two captures are equal AND `accept` holds. A trust
        question on screen ends the run at once (no key). On the limit: `on_timeout`."""
        limit = min(self._clock() + seconds, self.work_end)
        previous, last = None, ""
        while True:
            last = self.capture()
            taken = datetime.now(UTC)
            if is_trust(last):
                raise _Done("untrusted_folder")
            if previous == last and accept(last):
                self.stamp = taken
                return last
            previous = last
            if self._clock() >= limit:
                break
            self._sleep(min(POLL_SECONDS, max(0.0, limit - self._clock())))
        if on_timeout == "unexpected_screen" and not last.strip():
            raise _Done("timeout")
        raise _Done(on_timeout)

    def _type(self, text):
        if text not in TYPED:
            raise _Done("unexpected_screen")
        status, _ = self._tmux("send-keys", "-t", SESSION, "-l", text, cap=64)
        if status != "ran":
            raise _Done(_failure(status))

    def _key(self, name):
        if name not in KEYS:
            raise _Done("unexpected_screen")
        if name == "Enter":
            if self.entered:
                raise _Done("unexpected_screen")
            self.entered = True
        status, _ = self._tmux("send-keys", "-t", SESSION, name, cap=64)
        if status != "ran":
            raise _Done(_failure(status))

    def drive(self):
        self.start()
        self.settle(READY_SECONDS, lambda s: is_ready(s) and not is_trust(s), "unexpected_screen")
        self._type(COMMAND)
        self.settle(MENU_SECONDS, menu_ok, "unexpected_screen")
        self._key("Enter")
        screen = self.settle(PANEL_SECONDS, is_panel, "timeout")
        if NO_TURN_LINE not in [line.strip() for line in _lines(screen)]:
            raise _Done("unexpected_screen")  # no verified panel: no key, the kill ends the CLI
        self.verified = True
        return screen

    def polite_quit(self):
        """Only after the panel and its no-turn line were verified, and only while the
        cleanup reserve has not started. Otherwise nothing is sent: the kill ends the CLI.
        Never raises."""
        if not (self.verified and self.entered) or self._clock() >= self.work_end:
            return
        try:
            for i, name in enumerate(QUIT_KEYS):
                self._key(name)
                if name == "C-c" and i < len(QUIT_KEYS) - 1:
                    self._sleep(QUIT_GAP_SECONDS)
            end = min(self._clock() + QUIT_SECONDS, self.work_end)
            while self._clock() < end:
                status, _ = self._tmux("list-panes", "-t", SESSION, "-F", "#{pane_pid}", cap=64)
                if status != "ran":
                    return
                self._sleep(0.2)
        except Exception:
            pass

    def _alive(self, pid):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def kill(self):
        """Always: kill-server (result checked), then the pane's process group when the
        kill failed or the pane PID is known and still lives. True when the server is
        proven gone (its socket refuses). Never raises."""
        if not self.started:
            return True
        try:
            status, _ = self._tmux("kill-server", cap=64, cleanup=True)
        except Exception:
            status = "failed"
        pid = self.pane_pid
        try:
            if pid is not None and (status != "ran" or self._alive(pid)):
                for _ in range(3):
                    if not self._alive(pid):
                        break
                    if pid != os.getpid() and os.getpgid(pid) == pid != os.getpgrp():
                        os.killpg(pid, signal.SIGKILL)
                    self._sleep(0.3)
            for _ in range(5):
                if server_gone(self.socket, self._environ):
                    return True
                self._sleep(0.3)
        except Exception:
            pass
        return False


def remove_socket(socket, environ):
    """tmux leaves its socket file after the server ends. Remove ours: a socket of this
    user, named by this run, in tmux's own folder. Never raises."""
    try:
        path = _socket_path(socket, environ)
        info = os.lstat(path)
        if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
            os.unlink(path)
    except (OSError, AttributeError):
        pass


def run_screen(tmux, program, home, *, socket=None, run=None, environ=None, sleep=None, clock=None,
               deadline=None):
    """Drive the one script. ("screen", final_text, stamp) when the panel was drawn, else
    (outcome, "", None). `stamp` is the wall clock at the accepted capture."""
    if not os.path.isdir(home):
        return "bad_start_folder", "", None
    socket = socket or f"tern-usage-{os.getpid()}"
    driver = _Driver(tmux, socket, program, home, run or run_tmux, environ,
                     sleep or time.sleep, clock or time.monotonic, deadline)
    try:
        try:
            screen = driver.drive()
        finally:
            driver.polite_quit()
            if driver.kill() and driver.started:
                remove_socket(socket, environ)
        return "screen", screen, driver.stamp
    except _Done as done:
        return done.outcome, "", None
    except Exception:
        return "command_failed", "", None


def read(program, home, environ, *, tmux=None, now=None, deadline=None, **timing):
    """(outcome, data). Windows or no tmux: `unsupported_os` or `no_tmux`, nothing started.
    The trust list must name the home before the CLI is started. `deadline` is the
    absolute end of the whole read (from `new_deadline()`); `timing` carries `run`,
    `socket`, `sleep` and `clock` for tests only."""
    try:
        if os.name != "posix":
            return "unsupported_os", {}
        home = str(home)
        tmux = tmux or find_tmux(environ, home)
        if tmux is None:
            return "no_tmux", {}
        trust = check_trust(home)
        if trust != "ok":
            return trust, {}
        outcome, text, stamp = run_screen(tmux, program, home, environ=environ, deadline=deadline, **timing)
        if outcome != "screen":
            return outcome, {}
        return parse_screen(text, now or stamp or datetime.now(UTC))
    except Exception:
        return "command_failed", {}
