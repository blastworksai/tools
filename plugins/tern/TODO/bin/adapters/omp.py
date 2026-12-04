"""omp adapter for TODO watch (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Evidence (CP1, omp 19.4.1, Linux TUI):
- The process is `omp` (comm and argv[0] basename).
- Exact route: /proc/<pid>/fd holds the session file
  `~/.omp/agent/sessions/<cwd slug>/<stamp>_<sid>.jsonl` open AND the owner lease
  `~/.omp/run/session-owners/<sid>.lock`, whose fd carries an OFD WRITE lock (shown in
  /proc/<pid>/fdinfo; /proc/locks prints the owner as -1, so that pid is never used).
  /new opens a new file and a new lease.
- Pointer route (used only when the fd route finds nothing): the process's own terminal
  (stat tty_nr, a /dev/pts/N) names `~/.omp/agent/terminal-sessions/pts-<N>`: line 1 cwd,
  line 2 the session path. Accepted only when the pointer was written after this process
  started and its session file exists; a reused terminal number with an older pointer is
  `session_unknown`. The path in the pointer is taken relative to `.omp/agent/sessions/` and
  re-rooted under the owner's own home.
- Todos: the latest successful `toolResult` with `toolName: "todo"`; its `details.phases[].tasks[]`
  `{content, status}` is the FULL list. The `todo` call arguments are incremental ops
  (`init`, `done`, `add`, ...) and are never read as the list.
- Trusted plan invocation: the CLI's skill-load record `custom_message` with
  `customType: "skill-prompt"`, `attribution: "user"` and `details.name: "glitch-execute"`
  (written when the user types `/skill:glitch-execute <path>`).
- Boundary: each session is its own file that opens with a `type: "session"` header; seeing
  that header means the scan reached this session's start. /new writes no link record.
Unproven: branch switches inside one file (omp's parentId tree); the latest record in the file
is taken as current.
Stdlib and common only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time

import common

NAME = 'omp'

_SESSION_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_SESSION_NAME = re.compile(r'[0-9A-Za-z:.-]{1,64}_(' + _SESSION_ID.pattern + r')\.jsonl')
_SLUG = re.compile(r'[^/\x00]{1,255}')
_SESSIONS_MARK = '/.omp/agent/sessions/'
_POINTER_BYTES = 8 * 1024
_HEAD_BYTES = 64 * 1024
_TOUCH_TOOLS = ('read', 'edit', 'write')
_PATH_KEYS = ('path', 'file_path', 'filePath')
_PTS_MAJORS = range(136, 144)


def _unknown(status: str = 'session_unknown') -> dict:
    return {'status': status, 'ref': None, 'proof': None, 'cwd': None, 'files': {}}


def identify(proc: dict) -> bool:
    argv = proc.get('argv') or []
    first = argv[0] if argv and isinstance(argv[0], str) else ''
    return proc.get('comm') == 'omp' or os.path.basename(first) == 'omp'


# --------------------------------------------------------------------------- locate

def _session_parts(path: str, sessions: Path) -> str | None:
    """The session id when path is sessions/<slug>/<stamp>_<sid>.jsonl, else None."""
    prefix = str(sessions) + '/'
    if not path.startswith(prefix):
        return None
    parts = path[len(prefix):].split('/')
    if len(parts) != 2 or not _SLUG.fullmatch(parts[0]) or parts[0] in ('.', '..'):
        return None
    match = _SESSION_NAME.fullmatch(parts[1])
    return match.group(1) if match else None


def _pts_number(tty_nr: object) -> int | None:
    if isinstance(tty_nr, bool) or not isinstance(tty_nr, int) or tty_nr <= 0:
        return None
    major = (tty_nr >> 8) & 0xfff
    minor = (tty_nr & 0xff) | ((tty_nr >> 12) & 0xfff00)
    if major not in _PTS_MAJORS:
        return None
    return (major - _PTS_MAJORS.start) * 256 + minor


def _start_epoch(proc: dict, view) -> float | None:
    """Wall-clock start of the process from stat field 22 and the boot time."""
    ticks = proc.get('start_ticks')
    if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks < 0:
        return None
    hertz = os.sysconf('SC_CLK_TCK') if hasattr(os, 'sysconf') else 100
    boot = getattr(view, 'boot_time', None)
    if callable(boot):
        boot_epoch = float(boot())
    else:
        boot_epoch = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
    return boot_epoch + ticks / hertz


def _read_head(path: Path, roots: list[Path], limit: int) -> tuple[bytes, float]:
    fd = common.open_regular(path, roots)
    try:
        mtime = os.fstat(fd).st_mtime
        data = os.pread(fd, limit, 0)
    finally:
        os.close(fd)
    return data, mtime


def _head_cwd(path: Path, root: Path) -> str | None:
    try:
        data, _ = _read_head(path, [root], _HEAD_BYTES)
    except (OSError, ValueError):
        return None
    for line in data.split(b'\n')[:8]:
        try:
            record = json.loads(line.decode('utf-8'))
        except (UnicodeDecodeError, ValueError, RecursionError):
            continue
        if isinstance(record, dict) and record.get('type') == 'session':
            cwd = record.get('cwd')
            return cwd if isinstance(cwd, str) and os.path.isabs(cwd) else None
    return None


def _found(sid: str, session_file: Path, root: Path, cwd: str | None) -> dict:
    return {'status': 'ok', 'ref': sid, 'proof': 'exact', 'cwd': cwd if cwd is not None else _head_cwd(session_file, root),
            'files': {'root': str(root), 'session': str(session_file)}}


def _pointer(proc: dict, view, root: Path, sessions: Path) -> dict:
    number = _pts_number(proc.get('tty_nr'))
    started = _start_epoch(proc, view)
    if number is None or started is None:
        return _unknown()
    pointer = root / 'agent' / 'terminal-sessions' / f'pts-{number}'
    try:
        data, mtime = _read_head(pointer, [root], _POINTER_BYTES + 1)
    except (OSError, ValueError):
        return _unknown()
    if len(data) > _POINTER_BYTES or mtime <= started:
        return _unknown()  # an older pointer belongs to an earlier process on a reused terminal
    try:
        lines = data.decode('utf-8').split('\n')
    except UnicodeDecodeError:
        return _unknown()
    if len(lines) < 2 or _SESSIONS_MARK not in lines[1]:
        return _unknown()
    relative = lines[1].rsplit(_SESSIONS_MARK, 1)[1]
    session_file = sessions / relative
    sid = _session_parts(str(session_file), sessions)
    if sid is None or not session_file.is_file() or session_file.is_symlink():
        return _unknown()
    cwd = lines[0] if os.path.isabs(lines[0]) else None
    return _found(sid, session_file, root, cwd)


def locate(proc: dict, view, hint: str | None) -> dict:
    """fd-held session file plus its held owner lease; else a fresh terminal pointer."""
    pid = int(proc['pid'])
    try:
        home = view.home(proc['owner'])
    except (KeyError, ValueError):
        return _unknown()
    root = home / '.omp'
    sessions = root / 'agent' / 'sessions'
    owners = str(root / 'run' / 'session-owners') + '/'
    open_files = {}
    for target in view.fd_targets(pid):
        sid = _session_parts(target, sessions) if isinstance(target, str) else None
        if sid is not None:
            open_files[sid] = target
    leased = set()
    for entry in view.fdinfo_locks(pid):
        target = entry.get('target') if isinstance(entry, dict) else None
        if isinstance(target, str) and target.startswith(owners) and target.endswith('.lock'):
            sid = target[len(owners):-len('.lock')]
            if _SESSION_ID.fullmatch(sid):
                leased.add(sid)
    proven = sorted(set(open_files) & leased)
    if len(proven) > 1:
        return _unknown('ambiguous')
    if proven:
        sid = proven[0]
        session_file = Path(open_files[sid])
        if session_file.is_file() and not session_file.is_symlink():
            return _found(sid, session_file, root, None)
        return _unknown()
    return _pointer(proc, view, root, sessions)


# --------------------------------------------------------------------------- read

def _message(record: dict) -> dict | None:
    message = record.get('message') if record.get('type') == 'message' else None
    return message if isinstance(message, dict) else None


def _todo_result(record: dict) -> dict | None:
    message = _message(record)
    if message is None or message.get('role') != 'toolResult' or message.get('toolName') != 'todo' \
            or message.get('isError') is True:
        return None
    return message


def _skill_arg(record: dict) -> str | None:
    if record.get('type') != 'custom_message' or record.get('customType') != 'skill-prompt' \
            or record.get('attribution') != 'user':
        return None
    details = record.get('details')
    if not isinstance(details, dict) or details.get('name') != 'glitch-execute':
        return None
    arg = common.extract_plan_arg(details.get('prompt'))
    if arg is None and isinstance(details.get('args'), str):
        arg = common.extract_plan_arg('/glitch-execute ' + details['args'])
    return arg


def _phases(message: dict, limits: common.Limits) -> tuple[str, list[dict]]:
    details = message.get('details')
    phases = details.get('phases') if isinstance(details, dict) else None
    if not isinstance(phases, list):
        raise common.FormatChanged('todo result without phases')
    out = []
    for phase in phases:
        tasks = phase.get('tasks') if isinstance(phase, dict) else None
        if not isinstance(tasks, list):
            raise common.FormatChanged('todo phase shape')
        for task in tasks:
            if not isinstance(task, dict) or not isinstance(task.get('content'), str) or 'status' not in task:
                raise common.FormatChanged('todo task shape')
            state = common.normalise_state(task['status'])
            text = ' '.join(task['content'].split())[:limits.max_text]
            if text and len(out) < limits.max_todos:
                out.append({'text': text, 'state': state})
    return ('ok' if out else 'ok_empty'), out


def _declared(message: dict) -> list | None:
    controls = message.get('requestControls')
    tools = controls.get('tools') if isinstance(controls, dict) else None
    declared = tools.get('declared') if isinstance(tools, dict) else None
    return declared if isinstance(declared, list) else None


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    out = {'todo_status': 'ok_empty', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}

    def enough(records: list[dict]) -> bool:
        if any(r.get('type') == 'session' for r in records):
            return True
        return any(_todo_result(r) for r in records) and any(_skill_arg(r) for r in records)

    records = common.tail_jsonl(files['session'], [files['root']], limits, enough)
    boundary = -1
    for seq, record in enumerate(records):
        if record.get('type') == 'session':
            boundary = seq
    out['boundary_seen'] = boundary >= 0
    latest = declared = None
    for seq, record in enumerate(records):
        if seq <= boundary:
            continue
        result = _todo_result(record)
        if result is not None:
            latest = result
            continue
        arg = _skill_arg(record)
        if arg is not None:
            out['invocations'].append({'arg': arg, 'source': 'skill_load', 'seq': seq})
            continue
        message = _message(record)
        if message is None or message.get('role') != 'assistant':
            continue
        declared = _declared(message) if _declared(message) is not None else declared
        content = message.get('content')
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get('type') != 'toolCall' or block.get('name') not in _TOUCH_TOOLS:
                continue
            arguments = block.get('arguments')
            for key in _PATH_KEYS:
                path = arguments.get(key) if isinstance(arguments, dict) else None
                if isinstance(path, str) and os.path.isabs(path) and len(path) <= 4096:
                    out['plan_touch'].append({'path': path, 'seq': seq})
                    break
    if latest is not None:
        try:
            out['todo_status'], out['todos'] = _phases(latest, limits)
        except common.FormatChanged:
            out['todo_status'], out['todos'] = 'format_changed', []
    elif declared is not None and 'todo' not in declared:
        out['todo_status'] = 'none'  # the todo tool is off in this session
    return out
