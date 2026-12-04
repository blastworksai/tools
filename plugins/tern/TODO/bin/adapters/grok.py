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
- `skill_read` (CP6 F1, r8): a mid-sentence `/glitch-execute <arg>` typed in a plain user_message_chunk
  (no displayAsSkill, no hostTurn). Grok 1.0.100 writes NO skill-load record for it; only the model's
  own read_file of .../glitch-execute/SKILL.md can confirm it, so the source is the weak `skill_read`
  (the reader never opens such a plan across accounts). Rules: the prompt holds exactly ONE command
  token, none negated in its sentence; the confirming `tool_call` (read_file of the skill) and its
  `tool_call_update` (kind=read, same toolCallId) both come in the same turn; `turn_completed` ends
  the turn and clears the pending request; one read confirms once. The argument is the user's text.
  The captured read update carries `locations` and NO result status, so this is ATTEMPT evidence, not proof
  the file was read: a LATER update for the confirming toolCallId that reports a status other than
  `completed`, before `turn_completed` or the next prompt, takes the request back. No failure capture exists
  yet; until one does, the failure shape (a `status` word on a tool_call_update) is assumed, not observed.
- Session boundary: /clear starts a new session folder, so a file never holds one.
- plan_touch: a read/edit call (kind read/edit, locations[].path on the call or its info update) counts only when a
  tool_call_update with the same toolCallId reports status `completed`; the touch is dated by that update.
  A failed or missing result is no touch.
  REAL shape (Grok Build, shown as 1.0.100 by the pane; no file of the capture records the version, tests/adapters/grok/PROVENANCE.md; einh's `/glitch-execute` run, tests/adapters/grok/sessions/%2Fopt%2Fglitch/...): the
  plan read is a `tool_call` (rawInput.target_file), an info `tool_call_update` (kind read, locations; no status), and
  later a bare `tool_call_update` with `status: "completed"`, `content` and `rawOutput.FileContent`; it can arrive after
  other calls' results. The FAILURE form is still a guess (any ended status other than `completed`); no failed read was captured.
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


def _typed_arg(update: dict) -> tuple[bool, str | None]:
    """(is a user prompt, its mid-sentence /glitch-execute argument or None); host turns are no prompt."""
    if update.get('sessionUpdate') != 'user_message_chunk':
        return False, None
    content = update.get('content')
    if not isinstance(content, dict):
        return True, None
    meta = content.get('_meta')
    if isinstance(meta, dict) and (meta.get('hostTurn') or meta.get('displayAsSkill') is True):
        return True, None
    if content.get('type') != 'text':
        return True, None
    return True, common.weak_plan_arg(content.get('text'))


def _is_skill_path(path: object) -> bool:
    return isinstance(path, str) and path.endswith('/glitch-execute/SKILL.md')


def _tool_name(update: dict) -> str | None:
    meta = update.get('_meta')
    tool = meta.get('x.ai/tool') if isinstance(meta, dict) else None
    return tool.get('name') if isinstance(tool, dict) else None


def _call_id(update: dict) -> str | None:
    value = update.get('toolCallId')
    return value if isinstance(value, str) and value else None


def _is_skill_call(update: dict) -> bool:
    """The start of a read_file of the skill file (tool_call; its path is rawInput.target_file)."""
    raw = update.get('rawInput')
    return update.get('sessionUpdate') == 'tool_call' and _tool_name(update) == 'read_file' \
        and isinstance(raw, dict) and _is_skill_path(raw.get('target_file')) and _call_id(update) is not None


def _is_skill_result(update: dict) -> bool:
    """The update of a read of the skill file; a status other than completed is no read."""
    if update.get('sessionUpdate') != 'tool_call_update' or update.get('kind') != 'read':
        return False
    if 'status' in update and update['status'] != 'completed':
        return False
    locations = update.get('locations')
    return any(isinstance(loc, dict) and _is_skill_path(loc.get('path'))
               for loc in (locations if isinstance(locations, list) else []))


def _typed_arg_prompt(update: dict) -> tuple[bool, str | None]:
    """(a real user prompt, its weak argument); a host turn is no prompt and never touches a turn."""
    if update.get('sessionUpdate') != 'user_message_chunk':
        return False, None
    content = update.get('content')
    meta = content.get('_meta') if isinstance(content, dict) else None
    if isinstance(meta, dict) and meta.get('hostTurn'):
        return False, None
    return _typed_arg(update)


def _flush(turn: dict | None, out: list[dict]) -> None:
    """Emit the turn's weak argument once when a skill call counts.

    A call counts when it has a correlated completed read update and no non-completed status for its id
    anywhere in the turn (a failure before or after the read update both void that call alone)."""
    if turn is None or turn['arg'] is None:
        return
    seqs = [turn['calls'][call] for call in turn['reads'] if call in turn['calls'] and call not in turn['failed']]
    if seqs:
        # Dated by the call that asked for the skill, not by its update: the model may send the skill read and the
        # plan read together, and the plan's update can arrive first (CP6 F8).
        out.append({'arg': turn['arg'], 'source': 'skill_read', 'seq': min(seqs)})


def _invocations(records: list[dict]) -> list[dict]:
    """Confirmed invocations only: typed skill commands, and mid-sentence ones a same-turn read confirms.

    One reduce per turn. A turn runs from a real user prompt (a host turn is none) to the next real prompt or
    turn_completed. Every skill-file read call of the turn is tracked by toolCallId, so one failed call
    cannot hide another that completed, whatever their order."""
    out = []
    turn = None  # {'arg', 'calls': id -> seq of the skill read call, 'reads': id -> seq of its completed update, 'failed'}
    for seq, record in enumerate(records):
        update = _update(record)
        if update is None:
            continue
        if update['sessionUpdate'] == 'turn_completed':
            _flush(turn, out)
            turn = None
            continue
        is_prompt, typed = _typed_arg_prompt(update)
        if is_prompt:
            _flush(turn, out)
            turn = {'arg': typed, 'calls': {}, 'reads': {}, 'failed': set()} if typed is not None else None
        elif turn is not None:
            call = _call_id(update)
            if call is not None and 'status' in update and update['status'] != 'completed':
                turn['failed'].add(call)
            if _is_skill_call(update):
                turn['calls'].setdefault(call, seq)
            elif _is_skill_result(update) and call is not None:
                turn['reads'].setdefault(call, seq)
        arg = _invocation_arg(update)
        if arg is not None:
            out.append({'arg': arg, 'source': 'user_command', 'seq': seq})
    _flush(turn, out)
    return sorted(out, key=lambda item: item['seq'])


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


_STREAMING = ('pending', 'in_progress')  # a status that says the call has not ended yet


def _touches(records: list[dict]) -> list[dict]:
    """A plan touch is a read/edit call whose result reports success (CONTRACT.md).

    Grok writes the call (tool_call), an info update that carries kind and locations, and, when the call ends, a bare
    tool_call_update with `status`. Paths come from the call and its info update, correlated by toolCallId. The touch
    is dated by the completed update. A call with no completed update, or any ended status other than completed for
    its id (before or after), gives no touch."""
    paths: dict[str, list[str]] = {}
    done: dict[str, int] = {}
    failed: set[str] = set()
    for seq, record in enumerate(records):
        update = _update(record)
        if update is None or update['sessionUpdate'] not in ('tool_call', 'tool_call_update'):
            continue
        call = _call_id(update)
        if call is None:
            continue
        status = update.get('status')
        if status == 'completed':
            done.setdefault(call, seq)
        elif 'status' in update and status not in _STREAMING:
            failed.add(call)
        locations = update.get('locations')
        if update.get('kind') in _TOUCH_KINDS and isinstance(locations, list):
            for location in locations:
                path = location.get('path') if isinstance(location, dict) else None
                if isinstance(path, str) and os.path.isabs(path) and len(path) <= 4096 and path not in paths.get(call, []):
                    paths.setdefault(call, []).append(path)
    out = [{'path': path, 'seq': done[call]} for call, found in paths.items() if call in done and call not in failed
           for path in found]
    return sorted(out, key=lambda touch: touch['seq'])


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    out = {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}
    updates = files.get('updates')
    if not updates:
        return out
    try:
        records = common.tail_jsonl(updates, [files['root']], limits,
                                    lambda recs: any(map(_is_plan, recs)) and bool(_invocations(recs)))
    except FileNotFoundError:
        return out  # the session has written nothing yet
    latest_plan = None
    out['invocations'] = _invocations(records)
    for record in records:
        update = _update(record)
        if update is not None and update['sessionUpdate'] == 'plan':
            latest_plan = update
    out['plan_touch'] = _touches(records)
    if latest_plan is not None:
        try:
            out['todos'] = _plan_items(latest_plan, limits)
            out['todo_status'] = 'ok' if out['todos'] else 'ok_empty'
        except common.FormatChanged:
            out['todo_status'], out['todos'] = 'format_changed', []
    return out
