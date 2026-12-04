"""Muse Code adapter for TODO watch (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Evidence (CP1, Muse Code 1.4.25, Linux; TUI and `muse acp`):
- The running process is `/opt/agents/muse/muse-bin-<version>` (comm `muse-bin-1.4.25`, the
  first 15 bytes); `/usr/bin/muse` is a bash launcher that execs it. `muse acp` is the same
  binary with `acp` in argv.
- The live session is the one whose `~/.local/share/muse/sessions/YYYY/MM/DD/<sid>/.session.lock`
  the process holds with a FLOCK WRITE now: matched by dev:inode in /proc/locks for this pid,
  or by an fd of this pid whose fdinfo carries a lock. /clear releases the old lock and takes
  the new session's. The registry `~/.local/share/muse/runtime/muse/sessions/<sid>.json` and
  the lock file's text carry a pid only (no start time) and stay behind after a kill, so they
  are never evidence on their own; this adapter does not read them.
- Records: `<session dir>/session.jsonl`, mostly one JSON event per line; a
  `retained_frame` line nests events as escaped JSON in `children[].record_json`.
- Todos: the latest `runtime.session` event `todo_snapshot_updated` (highest `revision`) holds
  the FULL list `items[{text, status}]`; the `write_todos` call arguments are never read.
- Trusted plan invocation: the user's own prompt text in the run `started` event
  (`event.prompt`) of this session's stream, when it starts with `/glitch-execute`. The model's
  `read_skill` call and the `skill_read_observed` event are never trusted.
- Boundary: a `session.end` event, or the new session's start (`runtime.command_intake.received`
  with command kind `session_start` carrying `previous_session_stream`, or any record with
  `activation_source: "clear"`). /clear writes a new session folder, so the boundary seen in
  the located file is that session's own start.
- plan_touch (CP6, captured 4 Dec 2026): `assistant_tool_calls_committed` `tool_calls[]` with name
  `read_file` / `edit_file` / `write_file` and JSON-string `args.path`, usually RELATIVE to the
  session's workspace (`plans/x.md`); it is joined onto the session cwd (never with `..`).
  A call counts only with a successful result: a `tool_result_batch_committed` event whose `results[]` names the call by
  `tool_call_id` and carries no failure. The touch is dated by that result. REAL result shape (Muse Code 1.4.25, einh's
  `/glitch-execute` run, tests/adapters/muse/session-cp6-real.jsonl): each `results[]` entry, as kept in
  the trimmed fixture, is `{text, tool_call_id, tool_call_index}` with NO `is_error`, `outcome` or `status`
  (trimming removed other fields, e.g. `estimated_prompt_tokens`; this is not the whole wire shape). A successful `read_file` text starts
  `Read text file `<path>`.`; a failed call (seen on a `bash` call) has the text `tool failed: <reason>`. So a result fails
  when its text starts `tool failed` (case-insensitive); `is_error` true, an `error`, or a non-success `outcome`/`status`
  also fail it (those keys are fail-closed guesses, never seen). The `tool failed` wording is real for `bash`; that a failed
  `read_file` writes the same wording is inferred, not captured. A call with no result, or a failed one, is no touch.
- Mid-sentence `Please run /glitch-execute <arg> now` (CP6): Muse's skill load is the MODEL's
  `read_skill {name}` tool call, which carries no argument; the CLI then writes a `skill_read_observed`
  event (`evidence_kind: read_skill_tool`, `skill_id`) in the same run. The user's token in the run's
  own `started` prompt plus that CLI event in the same run is the weak source `skill_read` (see below);
  the arg is the user's text, never the model's. No read event, or another skill, is not trusted. This weak form is emitted
  as source `skill_read` (never `user_text`) and only when the prompt holds exactly ONE `/glitch-execute`
  token, not preceded in its sentence by a negation word, and the CLI event carries the same non-empty run id
  as the prompt (a different run's read never confirms). The reader does not open such a plan across accounts.
Stdlib and common only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

import common

NAME = 'muse'

_SESSION_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_DATE_PARTS = (re.compile(r'[0-9]{4}'), re.compile(r'[0-9]{2}'), re.compile(r'[0-9]{2}'))
_MAX_SCAN_ENTRIES = 8192
_HEAD_BYTES = 256 * 1024
_MAX_NESTED = 1024 * 1024
_MAX_ARGS = 64 * 1024
_COMMAND = re.compile(r'/glitch-execute(?:\s|$)')
_SKILL = 'glitch-execute'
_TOUCH_TOOLS = re.compile(r'(?:read|read_file|view|view_file|edit|edit_file|write|write_file|create_file|'
                          r'str_replace|replace|apply_patch|multi_edit)')
_PATH_KEYS = ('path', 'file_path', 'filePath', 'target_file')
_RESULT_KINDS = ('tool_result_batch_committed', 'tool_results_committed', 'tool_result_committed', 'tool_result')
_SUCCESS = ('ok', 'success', 'succeeded', 'completed')
_FAILED_TEXT = 'tool failed'  # real 1.4.25 failure text: `tool failed: <reason>`
_MAX_RUN_ID = 128


def _unknown(status: str = 'session_unknown', ref: str | None = None) -> dict:
    return {'status': status, 'ref': ref, 'proof': None, 'cwd': None, 'files': {}}


def identify(proc: dict) -> bool:
    """The muse binary by comm (`muse-bin-<ver>` or `muse`) or by argv[0] basename."""
    comm = proc.get('comm') or ''
    argv = proc.get('argv') or []
    first = os.path.basename(argv[0]) if argv and isinstance(argv[0], str) else ''
    return any(name == 'muse' or name.startswith('muse-bin-') for name in (comm, first))


# --------------------------------------------------------------------------- locate

def _lock_parts(path: str, sessions: Path) -> str | None:
    """The session id when path is sessions/YYYY/MM/DD/<sid>/.session.lock, else None."""
    prefix = str(sessions) + '/'
    if not path.startswith(prefix):
        return None
    parts = path[len(prefix):].split('/')
    if len(parts) != 5 or parts[4] != '.session.lock' or not _SESSION_ID.fullmatch(parts[3]):
        return None
    if not all(pattern.fullmatch(part) for pattern, part in zip(_DATE_PARTS, parts[:3])):
        return None
    return parts[3]


def _scan_lock_files(sessions: Path):
    """Every sessions/YYYY/MM/DD/<sid>/.session.lock, newest day first, bounded."""
    seen = 0

    def listing(folder: Path, pattern) -> list[str]:
        nonlocal seen
        try:
            with common.scan_folder(folder, [sessions]) as entries:
                names = sorted((entry.name for entry in entries if pattern.fullmatch(entry.name)), reverse=True)
        except (OSError, ValueError):
            return []
        seen += len(names)
        return names

    for year in listing(sessions, _DATE_PARTS[0]):
        for month in listing(sessions / year, _DATE_PARTS[1]):
            for day in listing(sessions / year / month, _DATE_PARTS[2]):
                for sid in listing(sessions / year / month / day, _SESSION_ID):
                    if seen > _MAX_SCAN_ENTRIES:
                        return
                    yield sessions / year / month / day / sid / '.session.lock'


def _head_cwd(path: Path, root: Path, pid: int) -> str | None:
    """cwd from the session's own route_facts (for this pid) or its session_start workspace_root."""
    try:
        fd = common.open_regular(path, [root])
    except (OSError, ValueError):
        return None
    try:
        data = os.pread(fd, _HEAD_BYTES, 0)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) == _HEAD_BYTES:
        data = data[:data.rfind(b'\n') + 1]
    workspace = None
    lines = []
    for line in data.split(b'\n'):
        try:
            value = json.loads(line.decode('utf-8')) if line.strip() else None
        except (UnicodeDecodeError, ValueError, RecursionError):
            continue
        if isinstance(value, dict):
            lines.append(value)
    for record in _expand(lines):
        payload = record.get('payload')
        if not isinstance(payload, dict):
            continue
        facts = payload.get('record') if payload.get('kind') == 'route_facts' else None
        if isinstance(facts, dict) and facts.get('pid') == pid and isinstance(facts.get('cwd'), str):
            return facts['cwd']
        command = _start_command(record)
        if workspace is None and command is not None:
            meta = command.get('session_metadata')
            root_dir = meta.get('workspace_root') if isinstance(meta, dict) else None
            if isinstance(root_dir, str) and os.path.isabs(root_dir):
                workspace = root_dir
    return workspace


def locate(proc: dict, view, hint: str | None) -> dict:
    """The session whose .session.lock this exact live pid holds now (never the registry)."""
    pid = int(proc['pid'])
    try:
        home = view.home(proc['owner'])
    except (KeyError, ValueError):
        return _unknown()
    root = home / '.local' / 'share' / 'muse'
    sessions = root / 'sessions'
    held = {(lock['dev'], lock['inode']) for lock in view.locks()
            if lock.get('pid') == pid and lock.get('kind') == 'FLOCK' and lock.get('mode') == 'WRITE'}
    fd_locked = {entry.get('target') for entry in view.fdinfo_locks(pid)}
    candidates = sorted({t for t in view.fd_targets(pid) if isinstance(t, str) and _lock_parts(t, sessions)})
    if not candidates and held:
        candidates = [str(path) for path in _scan_lock_files(sessions)]
    proven: dict[str, str] = {}
    for path in candidates:
        sid = _lock_parts(path, sessions)
        if sid is None:
            continue
        try:
            fd = common.open_regular(path, [sessions])
        except (OSError, ValueError):
            continue
        try:
            key = common.dev_inode(os.fstat(fd))
        finally:
            os.close(fd)
        if key in held or path in fd_locked:
            proven[sid] = path
    if not proven:
        return _unknown()
    if len(proven) > 1:
        return _unknown('ambiguous')
    sid, lock_path = next(iter(proven.items()))
    session_file = Path(lock_path).parent / 'session.jsonl'
    files = {'root': str(root), 'session': str(session_file)}
    if not session_file.is_file() or session_file.is_symlink():
        return {'status': 'no_session_yet', 'ref': sid, 'proof': None, 'cwd': None, 'files': {}}
    return {'status': 'ok', 'ref': sid, 'proof': 'exact', 'cwd': _head_cwd(session_file, root, pid),
            'files': files}


# --------------------------------------------------------------------------- read

def _expand(records: list[dict]) -> list[dict]:
    """Unwrap retained frames: each children[].record_json is one nested event, in order."""
    out = []
    for record in records:
        children = record.get('children') if 'retained_frame' in record else None
        if not isinstance(children, list):
            out.append(record)
            continue
        for child in children:
            text = child.get('record_json') if isinstance(child, dict) else None
            if not isinstance(text, str) or len(text) > _MAX_NESTED:
                continue
            try:
                nested = json.loads(text)
            except (ValueError, RecursionError):
                continue
            if isinstance(nested, dict):
                out.append(nested)
    return out


def _event(record: dict) -> dict | None:
    payload = record.get('payload')
    if record.get('payload_type') != 'runtime.session' or not isinstance(payload, dict):
        return None
    event = payload.get('event')
    return event if isinstance(event, dict) else None


def _start_command(record: dict) -> dict | None:
    if record.get('payload_type') != 'runtime.command_intake.received':
        return None
    payload = record.get('payload')
    intake = payload.get('record') if isinstance(payload, dict) else None
    command = intake.get('command') if isinstance(intake, dict) else None
    if isinstance(command, dict) and command.get('kind') == 'session_start':
        return command
    return None


def _has_clear(value: object, depth: int = 0) -> bool:
    if depth > 4 or not isinstance(value, dict):
        return False
    if value.get('activation_source') == 'clear':
        return True
    return any(_has_clear(v, depth + 1) for v in value.values() if isinstance(v, dict))


def _is_boundary(record: dict) -> bool:
    if record.get('payload_type') == 'session.end':
        return True
    command = _start_command(record)
    if command is not None and isinstance(command.get('previous_session_stream'), dict):
        return True
    return _has_clear(record.get('payload'))


def _snapshot(record: dict) -> dict | None:
    event = _event(record)
    return event if event is not None and event.get('kind') == 'todo_snapshot_updated' else None


def _started_prompt(record: dict) -> str | None:
    event = _event(record)
    if event is None or event.get('kind') != 'started' or record.get('payload', {}).get('kind') != 'run':
        return None
    prompt = event.get('prompt')
    return prompt if isinstance(prompt, str) else None


def _prompt_arg(record: dict) -> str | None:
    prompt = _started_prompt(record)
    if prompt is None or not _COMMAND.match(prompt.lstrip()):
        return None
    return common.extract_plan_arg(prompt.lstrip())


def _text_arg(record: dict) -> str | None:
    """The argument of the ONE mid-sentence /glitch-execute token in the user's own prompt.

    Two or more tokens, or a negation word earlier in the token's sentence, give None."""
    prompt = _started_prompt(record)
    if prompt is None or _COMMAND.match(prompt.lstrip()):
        return None
    return common.weak_plan_arg(prompt)


def _run_id(record: dict) -> str | None:
    payload = record.get('payload')
    run = payload.get('run_id') if isinstance(payload, dict) else None
    return run if isinstance(run, str) and run.strip() and len(run) <= _MAX_RUN_ID else None


def _skill_read(record: dict) -> bool:
    event = _event(record)
    return event is not None and event.get('kind') == 'skill_read_observed' \
        and event.get('evidence_kind') == 'read_skill_tool' and event.get('skill_id') == _SKILL


def _todos(snapshot: dict, limits: common.Limits) -> tuple[str, list[dict]]:
    items = snapshot.get('items')
    if not isinstance(items, list):
        raise common.FormatChanged('todo snapshot without items')
    out = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('text'), str) or 'status' not in item:
            raise common.FormatChanged('todo item shape')
        state = common.normalise_state(item['status'])
        text = ' '.join(item['text'].split())[:limits.max_text]
        if text and len(out) < limits.max_todos:
            out.append({'text': text, 'state': state})
    return ('ok' if out else 'ok_empty'), out


def _touches(event: dict, cwd: str | None) -> list[tuple[str, str]]:
    """(call id, path) of every file-tool call in one committed message; a call alone proves nothing."""
    found = []
    calls = event.get('tool_calls')
    for call in calls if isinstance(calls, list) else []:
        if not isinstance(call, dict) or not isinstance(call.get('name'), str) \
                or not _TOUCH_TOOLS.fullmatch(call['name']):
            continue
        call_id = call.get('call_id')
        if not isinstance(call_id, str) or not call_id or len(call_id) > _MAX_RUN_ID:
            continue
        args = call.get('args')
        if isinstance(args, str) and len(args) <= _MAX_ARGS:
            try:
                args = json.loads(args)
            except (ValueError, RecursionError):
                continue
        if not isinstance(args, dict):
            continue
        for key in _PATH_KEYS:
            path = args.get(key)
            if not isinstance(path, str) or not path or len(path) > 4096 or '\0' in path:
                continue
            if os.path.isabs(path):
                if '..' in path.split('/'):
                    continue
            else:  # Muse names the file relative to the session's workspace
                path = common.safe_join(cwd, path) if isinstance(cwd, str) else None
            if path is not None and len(path) <= 4096:
                found.append((call_id, path))
                break
    return found


def _results(event: dict) -> list[tuple[str, bool]]:
    """(call id, succeeded) of each result in a tool-result record (event kinds in _RESULT_KINDS).

    Real 1.4.25 entries, as kept in the trimmed fixture, carry `text`, `tool_call_id` and `tool_call_index` (no flag;
    trimming removed other fields such as `estimated_prompt_tokens`, so this is not the whole wire shape); a failure is the text `tool failed: ...`.
    The other keys (`is_error`, `error`, `outcome`, `status`) were never seen and only fail safe: a result fails when
    `is_error` is true, an `error` is set, or an `outcome`/`status` word is present and not a success word."""
    if event.get('kind') not in _RESULT_KINDS:
        return []
    entries = event.get('results')
    if not isinstance(entries, list):
        entries = [event]
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        call_id = entry.get('tool_call_id', entry.get('call_id'))
        if not isinstance(call_id, str) or not call_id:
            continue
        words = [entry[k] for k in ('outcome', 'status') if k in entry]
        text = entry.get('text')
        failed_text = isinstance(text, str) and text.lstrip().lower().startswith(_FAILED_TEXT)
        ok = entry.get('is_error') is not True and not entry.get('error') and not failed_text \
            and all(isinstance(w, str) and w.lower() in _SUCCESS for w in words)
        out.append((call_id, bool(ok)))
    return out


def _loads_skill(event: dict) -> bool:
    """True when this commit holds the model's `read_skill {name: glitch-execute}` call."""
    calls = event.get('tool_calls')
    for call in calls if isinstance(calls, list) else []:
        if not isinstance(call, dict) or call.get('name') != 'read_skill':
            continue
        args = call.get('args')
        if isinstance(args, str) and len(args) <= _MAX_ARGS:
            try:
                args = json.loads(args)
            except (ValueError, RecursionError):
                continue
        if isinstance(args, dict) and args.get('name') == _SKILL:
            return True
    return False


def _ours(record: dict, ref: str) -> bool:
    stream = record.get('stream')
    return isinstance(stream, dict) and stream.get('kind') == 'session' and stream.get('id') == ref


def _confirmed_invocation(records: list[dict]) -> bool:
    """True when a typed command, or a mid-sentence token followed by its same-run skill read, is in records."""
    pending = None
    for record in records:
        if _prompt_arg(record) is not None:
            return True
        if _started_prompt(record) is not None:
            text, run = _text_arg(record), _run_id(record)
            pending = run if text is not None and run is not None else None
        elif pending is not None and _skill_read(record) and _run_id(record) == pending:
            return True
    return False


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    ref = session.get('ref')
    out = {'todo_status': 'ok_empty', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}

    def enough(records: list[dict]) -> bool:
        expanded = [r for r in _expand(records) if _ours(r, ref)]  # same session filter as the final scan
        if any(_is_boundary(r) for r in expanded):
            return True
        return any(_snapshot(r) for r in expanded) and _confirmed_invocation(expanded)

    raw = common.tail_jsonl(files['session'], [files['root']], limits, enough)
    records = [r for r in _expand(raw) if _ours(r, ref)]
    if raw and not records:
        out['todo_status'] = 'format_changed'  # records without this session's stream: the shape moved
        return out
    boundary = -1
    for seq, record in enumerate(records):
        if _is_boundary(record):
            boundary = seq
    out['boundary_seen'] = boundary >= 0
    latest, drifted = None, False
    pending: tuple[str, str] | None = None  # (run id, argument) of the latest prompt with a mid-sentence token
    calls: dict[str, dict] = {}  # call id -> {'path', 'run', 'with_skill'} of a file-tool call awaiting its result
    verdict: dict[str, tuple[int, bool]] = {}  # call id -> (seq of its first result, no result failed)
    observed: dict[str, int] = {}  # run id -> seq of the skill read observation
    for seq, record in enumerate(records):
        if seq <= boundary:
            continue
        snapshot = _snapshot(record)
        if snapshot is not None:
            revision = snapshot.get('revision')
            if isinstance(revision, bool) or not isinstance(revision, int):
                drifted = True
            elif latest is None or revision >= latest[0]:
                latest = (revision, snapshot)
            continue
        arg = _prompt_arg(record)
        if arg is not None:
            out['invocations'].append({'arg': arg, 'source': 'user_command', 'seq': seq})
            pending = None
            continue
        if _started_prompt(record) is not None:
            text, run = _text_arg(record), _run_id(record)
            pending = (run, text) if text is not None and run is not None else None
            continue
        if _skill_read(record):
            run = _run_id(record)
            if run is not None:
                observed.setdefault(run, seq)
        if pending is not None and _skill_read(record) and _run_id(record) == pending[0]:
            out['invocations'].append({'arg': pending[1], 'source': 'skill_read', 'seq': seq})
            pending = None
            continue
        event = _event(record)
        if event is None:
            continue
        if event.get('kind') == 'assistant_tool_calls_committed':
            with_skill = _loads_skill(event)
            for call_id, path in _touches(event, session.get('cwd')):
                calls.setdefault(call_id, {'path': path, 'run': _run_id(record), 'with_skill': with_skill})
        for call_id, ok in _results(event):
            first, good = verdict.get(call_id, (seq, True))
            verdict[call_id] = (first, good and ok)
    # A touch is a file-tool call whose result succeeded, dated by that result.  The CLI observes the skill read after
    # the commit that asked for it, so a plan read committed in that same message is dated no earlier than just after
    # the observation: it is never earlier than the invocation.
    for call_id, (first, good) in verdict.items():
        call = calls.get(call_id)
        if call is None or not good:
            continue
        at = first
        if call['with_skill'] and call['run'] in observed:
            at = max(at, observed[call['run']] + 1)
        out['plan_touch'].append({'path': call['path'], 'seq': at})
    out['plan_touch'].sort(key=lambda touch: touch['seq'])
    if drifted:
        out['todo_status'] = 'format_changed'
    elif latest is not None:
        try:
            out['todo_status'], out['todos'] = _todos(latest[1], limits)
        except common.FormatChanged:
            out['todo_status'], out['todos'] = 'format_changed', []
    return out
