"""Kimi Code adapter for TODO watch (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Evidence (CP1, Kimi Code 2.7.3, Linux):
- Kimi rewrites its process title: comm and argv[0] are `kimi-code` (the TUI and `kimi acp`
  look the same; the original argv is gone).
- ~/.kimi-code/locks/sessions/session_<uuid>.lock is a turn-scoped LEASE:
  `{pid, token "<pid>:<uuid>", startedAt (ms, the claim time), ...}`, written when a turn
  starts and removed about 3 s after the session goes idle. A lock names this process only
  when its pid is this pid and startedAt >= this process's birth in ms (birth = boot time +
  start_ticks / clock ticks); an older startedAt is a dead process's lock on a reused pid.
  Stale locks of dead pids stay on disk and never name another process.
- Idle (no lock): the host's hint (the session this pid + birth was last proven with)
  is accepted as `last_seen` while its files exist and no other pid holds its lock (einh's
  ruling, 4 Dec 2026). No lock and no hint: `session_unknown`. `kimi acp` writes no lock at
  all, so it is always `session_unknown` (ruling).
- Session folder: ~/.kimi-code/sessions/wd_<...>/session_<uuid>/ with state.json (cwd)
  and agents/main/wire.jsonl. /clear starts a new session folder and writes nothing into
  the old wire, so there is no in-file boundary.
- Todos: the latest `tools.update_store` record with key `todo` (value = the FULL list
  `[{title, status}]`); when none is in range, the latest `TodoList` tool.call that passes
  `todos` (a call without `todos` only reads the list).
- Trusted plan invocations: a `turn.prompt` whose origin is the user with a
  `skillActivations` entry for glitch-execute, or whose origin is a `skill_activation`
  triggered by `user-slash`. Model-issued Skill tool calls are never trusted.
Stdlib and common only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

import common

NAME = 'kimi'

_SESSION_ID = re.compile(r'session_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_LOCK_NAME = re.compile(r'(' + _SESSION_ID.pattern + r')\.lock')
_MAX_LOCK_FILES = 4096
_MAX_WORKDIRS = 4096
_SMALL_JSON = 64 * 1024
_TOUCH_TOOLS = ('Read', 'Write', 'Edit')


# --------------------------------------------------------------------------- clock seam

class Clock:
    """Boot time and clock ticks of this host. A view may carry its own `clock` (tests)."""

    def boot_time_s(self) -> int:
        with open('/proc/stat', 'r', encoding='ascii', errors='replace') as stream:
            for line in stream:
                if line.startswith('btime '):
                    return int(line.split()[1])
        raise ValueError('no btime in /proc/stat')

    def ticks_per_second(self) -> int:
        return int(os.sysconf('SC_CLK_TCK'))


CLOCK = Clock()


def _birth_ms(proc: dict, view) -> int:
    """The process start in Unix ms, from its start ticks and the host boot time."""
    clock = getattr(view, 'clock', None) or CLOCK
    hz = clock.ticks_per_second()
    ticks = proc['start_ticks']
    if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks < 0 or hz <= 0:
        raise ValueError('bad start ticks')
    return clock.boot_time_s() * 1000 + ticks * 1000 // hz


# --------------------------------------------------------------------------- identify / locate

def _unknown(status: str = 'session_unknown', ref: str | None = None) -> dict:
    return {'status': status, 'ref': ref, 'proof': None, 'cwd': None, 'files': {}}


def identify(proc: dict) -> bool:
    """`kimi-code` by comm or by the (rewritten) argv[0]."""
    argv = proc.get('argv') or []
    first = argv[0].strip() if argv and isinstance(argv[0], str) else ''
    return proc.get('comm') == 'kimi-code' or os.path.basename(first) == 'kimi-code'


def _read_small_json(path: Path, roots: list[Path]) -> object:
    fd = common.open_regular(path, roots)
    try:
        data = os.read(fd, _SMALL_JSON + 1)
    finally:
        os.close(fd)
    if len(data) > _SMALL_JSON:
        raise ValueError('record too large')
    return json.loads(data.decode('utf-8'))


def _locks(root: Path) -> list[tuple[str, dict]]:
    """(session id, lock record) for every readable lock file; unreadable ones are skipped."""
    folder = root / 'locks' / 'sessions'
    found = []
    try:
        with common.scan_folder(folder, [root]) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAX_LOCK_FILES:
                    break
                match = _LOCK_NAME.fullmatch(entry.name)
                if not match:
                    continue
                try:
                    record = _read_small_json(folder / entry.name, [root])
                except (OSError, ValueError):
                    continue
                if isinstance(record, dict):
                    found.append((match.group(1), record))
    except (OSError, ValueError):
        return []
    return found


def _lock_pid(record: dict) -> int | None:
    pid = record.get('pid')
    if isinstance(pid, bool) or not isinstance(pid, int):
        return None
    token = record.get('token')
    if token is not None and (not isinstance(token, str) or not token.startswith(f'{pid}:')):
        return None  # pid and ownership nonce disagree: not a lock to trust
    return pid


def _session_dir(root: Path, session_id: str) -> Path | None:
    sessions = root / 'sessions'
    try:
        with common.scan_folder(sessions, [root]) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAX_WORKDIRS:
                    return None
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                candidate = sessions / entry.name / session_id
                if candidate.is_dir() and not candidate.is_symlink():
                    return candidate
    except (OSError, ValueError):
        return None
    return None


def _session(root: Path, session_id: str, proof: str) -> dict | None:
    folder = _session_dir(root, session_id)
    if folder is None:
        return None
    wire = folder / 'agents' / 'main' / 'wire.jsonl'
    if not wire.is_file() or wire.is_symlink():
        return None
    cwd = None
    try:
        state = _read_small_json(folder / 'state.json', [root])
        if isinstance(state, dict) and isinstance(state.get('cwd'), str) and os.path.isabs(state['cwd']):
            cwd = state['cwd']
    except (OSError, ValueError):
        pass
    return {'status': 'ok', 'ref': session_id, 'proof': proof, 'cwd': cwd,
            'files': {'root': str(root), 'wire': str(wire)}}


def locate(proc: dict, view, hint: str | None) -> dict:
    """The session whose turn lease this exact process holds; else the hint as last seen."""
    home = view.home(proc['owner'])
    root = home / '.kimi-code'
    try:
        birth = _birth_ms(proc, view)
    except (OSError, ValueError):
        return _unknown()
    locks = _locks(root)
    mine = []
    for session_id, record in locks:
        started = record.get('startedAt')
        if _lock_pid(record) != proc['pid'] or isinstance(started, bool) or not isinstance(started, int):
            continue
        if started >= birth:  # claimed by this process, not by an earlier one on the same pid
            mine.append(session_id)
    if len(mine) > 1:
        return _unknown('ambiguous')
    if mine:
        located = _session(root, mine[0], 'exact')
        return located if located is not None else _unknown('no_session_yet', mine[0])
    if not isinstance(hint, str) or not _SESSION_ID.fullmatch(hint):
        return _unknown()
    if any(session_id == hint and _lock_pid(record) != proc['pid'] for session_id, record in locks):
        return _unknown()  # another process holds (or held) the hinted session's lease now
    located = _session(root, hint, 'last_seen')
    return located if located is not None else _unknown()


# --------------------------------------------------------------------------- read

def _event(record: dict) -> dict:
    event = record.get('event') if record.get('type') == 'context.append_loop_event' else None
    return event if isinstance(event, dict) else {}


def _is_store(record: dict) -> bool:
    return record.get('type') == 'tools.update_store' and record.get('key') == 'todo'


def _is_todo_call(record: dict) -> bool:
    event = _event(record)
    if event.get('type') != 'tool.call' or event.get('name') != 'TodoList':
        return False
    args = event.get('args')
    return not isinstance(args, dict) or 'todos' in args  # a call without todos only reads


def _items(value: object, limits: common.Limits) -> list[dict]:
    if not isinstance(value, list):
        raise common.FormatChanged('the todo list is not a list')
    items = []
    for entry in value:
        if not isinstance(entry, dict) or not isinstance(entry.get('title'), str) or 'status' not in entry:
            raise common.FormatChanged('todo item shape')
        state = common.normalise_state(entry['status'])
        text = ' '.join(entry['title'].split())[:limits.max_text]
        if text and len(items) < limits.max_todos:
            items.append({'text': text, 'state': state})
    return items


def _invocation(record: dict) -> tuple[str | None, str | None]:
    """(plan argument, source) of a user-triggered glitch-execute skill activation."""
    if record.get('type') != 'turn.prompt':
        return None, None
    origin = record.get('origin')
    if not isinstance(origin, dict):
        return None, None
    if origin.get('kind') == 'user':
        activations = origin.get('skillActivations')
        for activation in activations if isinstance(activations, list) else []:
            if isinstance(activation, dict) and activation.get('skillName') == 'glitch-execute' \
                    and isinstance(activation.get('skillArgs'), str):
                return common.extract_plan_arg('/glitch-execute ' + activation['skillArgs']), 'user_command'
    elif origin.get('kind') == 'skill_activation' and origin.get('trigger') == 'user-slash' \
            and origin.get('skillName') == 'glitch-execute' and isinstance(origin.get('skillArgs'), str):
        return common.extract_plan_arg('/glitch-execute ' + origin['skillArgs']), 'skill_load'
    return None, None


def _scan(records: list[dict], limits: common.Limits) -> dict:
    out = {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}
    latest_store = latest_call = None
    for seq, record in enumerate(records):
        if _is_store(record):
            latest_store = record
            continue
        if _is_todo_call(record):
            latest_call = record
            continue
        arg, source = _invocation(record)
        if arg is not None:
            out['invocations'].append({'arg': arg, 'source': source, 'seq': seq})
            continue
        event = _event(record)
        args = event.get('args')
        if event.get('type') == 'tool.call' and event.get('name') in _TOUCH_TOOLS and isinstance(args, dict) \
                and isinstance(args.get('path'), str) and os.path.isabs(args['path']) and len(args['path']) <= 4096:
            out['plan_touch'].append({'path': args['path'], 'seq': seq})
    try:
        if latest_store is not None:
            out['todos'] = _items(latest_store.get('value'), limits)
        elif latest_call is not None:
            args = _event(latest_call).get('args')
            if not isinstance(args, dict):
                raise common.FormatChanged('TodoList args shape')
            out['todos'] = _items(args.get('todos'), limits)
        else:
            return out
        out['todo_status'] = 'ok' if out['todos'] else 'ok_empty'
    except common.FormatChanged:
        out['todo_status'], out['todos'] = 'format_changed', []
    return out


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    root = Path(files['root'])
    records = common.tail_jsonl(
        files['wire'], [root], limits,
        lambda recs: any(_is_store(r) for r in recs) and any(_invocation(r)[0] is not None for r in recs))
    return _scan(records, limits)
