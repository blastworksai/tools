"""Grok Build adapter for TODO watch (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Evidence (CP1, Grok 1.0.97 TUI and
`grok agent stdio` 1.0.100, Linux):
- TUI: ~/.grok/active_sessions.json lists {session_id, pid, pid_start, cwd, opened_at};
  pid_start equals /proc/<pid>/stat field 22. One entry for pid + pid_start = exact.
  After /clear the same pid has TWO entries (the old session stays switchable). Then the
  latest `src:"grok-pager"` line in ~/.grok/logs/unified.jsonl carrying this pid names
  the foreground sid (einh's ruling, 4 Dec 2026); only a bounded tail of that shared log
  is read and only its src, pid and sid fields are used, and the sid must be one of this
  pid + pid_start's registry entries. No pager line decides -> the host's hint (last_seen),
  else ambiguous.
- `grok agent stdio` (ACP): the registry stays empty; the process holds
  ~/.grok/sessions/<url-encoded cwd>/<sid>/events.jsonl open, so /proc/<pid>/fd names it.
- Session folder: ~/.grok/sessions/<url-encoded cwd>/<sid>/updates.jsonl (ACP
  session/update records).
- Todos: the latest `sessionUpdate: "plan"` record's entries [{content, priority, status}]
  is the full list. A `todo_write` call with merge:true is a delta and is never read.
- Trusted plan invocations: a `user_message_chunk` whose content carries
  `_meta.displayAsSkill: true` (the TUI's own record of a typed skill command) and whose
  text starts with /glitch-execute. Plain typed text and ACP host turns
  (`_meta.hostTurn`, where grok answers "Unknown command") are not invocations.
- Session boundary: /clear starts a new session folder, so a file never holds one.
- plan_touch: ACP tool_call records of kind read/edit with locations[].path (ACP shape;
  no such record in the CP1 capture, so unproven on a real read/edit).
Stdlib and common only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from urllib.parse import quote, unquote

import common

NAME = 'grok'

_SESSION_ID = re.compile(r'[0-9A-Za-z][0-9A-Za-z_-]{7,127}')
_REGISTRY_BYTES = 256 * 1024
_MAX_REGISTRY = 512
_MAX_SESSION_DIRS = 4096
_PAGER_TAIL = 1024 * 1024
_TOUCH_KINDS = ('read', 'edit')


def _unknown(status: str = 'session_unknown') -> dict:
    return {'status': status, 'ref': None, 'proof': None, 'cwd': None, 'files': {}}


def identify(proc: dict) -> bool:
    """`grok` by comm or argv[0] basename; `grok agent ...` only as `grok agent ... stdio`."""
    argv = [word for word in (proc.get('argv') or []) if isinstance(word, str)]
    first = argv[0] if argv else ''
    if proc.get('comm') != 'grok' and os.path.basename(first) != 'grok':
        return False
    if len(argv) > 1 and argv[1] == 'agent':
        return 'stdio' in argv[2:]
    return True


# --------------------------------------------------------------------------- locate

def _read_small(path: Path, roots: list[Path], limit: int) -> bytes:
    fd = common.open_regular(path, roots)
    try:
        data = os.read(fd, limit + 1)
    finally:
        os.close(fd)
    if len(data) > limit:
        raise ValueError('record too large')
    return data


def _registry(root: Path, proc: dict) -> list[dict] | None:
    """This pid + start time's registry entries, oldest first; None when the file is unreadable."""
    try:
        entries = json.loads(_read_small(root / 'active_sessions.json', [root], _REGISTRY_BYTES).decode('utf-8'))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None
    if not isinstance(entries, list) or len(entries) > _MAX_REGISTRY:
        return None
    mine = []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        pid, start, sid = entry.get('pid'), entry.get('pid_start'), entry.get('session_id')
        if isinstance(pid, bool) or isinstance(start, bool) or not isinstance(pid, int) \
                or not isinstance(start, (int, str)) or not isinstance(sid, str):
            return None
        if pid != proc['pid'] or str(start) != str(proc['start_ticks']):
            continue  # another process, or a stale entry for a reused pid
        if not _SESSION_ID.fullmatch(sid):
            return None
        cwd = entry.get('cwd')
        mine.append({'sid': sid, 'cwd': cwd if isinstance(cwd, str) and os.path.isabs(cwd) else None})
    return mine


def _session_dir(sessions: Path, sid: str, cwd: str | None) -> Path | None:
    if cwd:
        candidate = sessions / quote(cwd, safe='') / sid
        if candidate.is_dir() and not candidate.is_symlink():
            return candidate
    try:
        with common.scan_folder(sessions, [sessions]) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAX_SESSION_DIRS:
                    return None
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                candidate = sessions / entry.name / sid
                if candidate.is_dir() and not candidate.is_symlink():
                    return candidate
    except (OSError, ValueError):
        return None
    return None


def _pager_sid(root: Path, pid: int, limits: common.Limits) -> str | None:
    """The sid of the latest grok-pager line for pid in a bounded tail of the shared log."""
    window = min(_PAGER_TAIL, limits.tail_bytes, limits.max_bytes)
    bounded = common.Limits(tail_bytes=window, max_bytes=window)
    try:
        records = common.tail_jsonl(root / 'logs' / 'unified.jsonl', [root], bounded, lambda recs: True)
    except (OSError, ValueError):
        return None
    for record in reversed(records):
        if record.get('src') == 'grok-pager' and record.get('pid') == pid and not isinstance(record.get('pid'), bool):
            sid = record.get('sid')
            return sid if isinstance(sid, str) and _SESSION_ID.fullmatch(sid) else None
    return None


def _fd_session(sessions: Path, view, pid: int) -> list[tuple[str, Path]]:
    """(sid, session folder) for every sessions/<cwd>/<sid>/events.jsonl the pid holds open."""
    found: dict[str, Path] = {}
    prefix = str(sessions) + os.sep
    for target in view.fd_targets(pid):
        if not isinstance(target, str) or not target.startswith(prefix):
            continue
        parts = target[len(prefix):].split(os.sep)
        if len(parts) != 3 or parts[2] != 'events.jsonl' or parts[0] in ('', '.', '..') \
                or not _SESSION_ID.fullmatch(parts[1]):
            continue
        found.setdefault(parts[1], sessions / parts[0] / parts[1])
    return sorted(found.items())


def _ok(root: Path, sid: str, folder: Path | None, cwd: str | None, proof: str) -> dict:
    files = {'root': str(root)}
    if folder is not None:
        files['updates'] = str(folder / 'updates.jsonl')
    return {'status': 'ok', 'ref': sid, 'proof': proof, 'cwd': cwd, 'files': files}


def locate(proc: dict, view, hint: str | None) -> dict:
    """The session this exact pid + start time runs, from Grok's own pid evidence."""
    home = view.home(proc['owner'])
    root = home / '.grok'
    sessions = root / 'sessions'
    entries = _registry(root, proc)
    if entries is None:
        return _unknown()
    if not entries:
        held = _fd_session(sessions, view, proc['pid'])  # grok agent stdio: no registry entry
        if len(held) > 1:
            return _unknown('ambiguous')
        if not held:
            return _unknown()
        sid, folder = held[0]
        if not folder.is_dir() or folder.is_symlink():
            return _unknown()
        cwd = unquote(folder.parent.name)
        return _ok(root, sid, folder, cwd if os.path.isabs(cwd) else None, 'exact')
    by_sid = {entry['sid']: entry for entry in entries}
    if len(by_sid) == 1:
        entry = entries[0]
        return _ok(root, entry['sid'], _session_dir(sessions, entry['sid'], entry['cwd']), entry['cwd'], 'exact')
    pager = _pager_sid(root, proc['pid'], common.Limits())
    if pager in by_sid:
        entry = by_sid[pager]
        return _ok(root, pager, _session_dir(sessions, pager, entry['cwd']), entry['cwd'], 'exact')
    if hint in by_sid:
        entry = by_sid[hint]
        folder = _session_dir(sessions, hint, entry['cwd'])
        if folder is not None:
            return _ok(root, hint, folder, entry['cwd'], 'last_seen')
    return _unknown('ambiguous')


# --------------------------------------------------------------------------- read

def _update(record: dict) -> dict | None:
    if record.get('method') not in ('session/update', '_x.ai/session/update'):
        return None
    params = record.get('params')
    update = params.get('update') if isinstance(params, dict) else None
    return update if isinstance(update, dict) and isinstance(update.get('sessionUpdate'), str) else None


def _is_plan(record: dict) -> bool:
    update = _update(record)
    return update is not None and update['sessionUpdate'] == 'plan'


def _invocation_arg(update: dict) -> str | None:
    if update.get('sessionUpdate') != 'user_message_chunk':
        return None
    content = update.get('content')
    if not isinstance(content, dict) or content.get('type') != 'text' or not isinstance(content.get('text'), str):
        return None
    meta = content.get('_meta')
    if not isinstance(meta, dict) or meta.get('displayAsSkill') is not True:
        return None
    text = content['text'].lstrip()
    if not text.startswith('/glitch-execute'):
        return None
    return common.extract_plan_arg(text)


def _is_invocation(record: dict) -> bool:
    update = _update(record)
    return update is not None and _invocation_arg(update) is not None


def _plan_items(update: dict, limits: common.Limits) -> list[dict]:
    entries = update.get('entries')
    if not isinstance(entries, list):
        raise common.FormatChanged('plan entries')
    items = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get('content'), str) or 'status' not in entry:
            raise common.FormatChanged('plan entry shape')
        state = common.normalise_state(entry['status'])
        text = ' '.join(entry['content'].split())[:limits.max_text]
        if text and len(items) < limits.max_todos:
            items.append({'text': text, 'state': state})
    return items


def _touches(update: dict, seq: int) -> list[dict]:
    if update.get('sessionUpdate') not in ('tool_call', 'tool_call_update') or update.get('kind') not in _TOUCH_KINDS:
        return []
    locations = update.get('locations')
    out = []
    for location in locations if isinstance(locations, list) else []:
        path = location.get('path') if isinstance(location, dict) else None
        if isinstance(path, str) and os.path.isabs(path) and len(path) <= 4096:
            out.append({'path': path, 'seq': seq})
    return out


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    out = {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}
    updates = files.get('updates')
    if not updates:
        return out
    try:
        records = common.tail_jsonl(updates, [files['root']], limits,
                                    lambda recs: any(map(_is_plan, recs)) and any(map(_is_invocation, recs)))
    except FileNotFoundError:
        return out  # the session has written nothing yet
    latest_plan = None
    for seq, record in enumerate(records):
        update = _update(record)
        if update is None:
            continue
        if update['sessionUpdate'] == 'plan':
            latest_plan = update
        arg = _invocation_arg(update)
        if arg is not None:
            out['invocations'].append({'arg': arg, 'source': 'user_command', 'seq': seq})
        out['plan_touch'] += _touches(update, seq)
    if latest_plan is not None:
        try:
            out['todos'] = _plan_items(latest_plan, limits)
            out['todo_status'] = 'ok' if out['todos'] else 'ok_empty'
        except common.FormatChanged:
            out['todo_status'], out['todos'] = 'format_changed', []
    return out
