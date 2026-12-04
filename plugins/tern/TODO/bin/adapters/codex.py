"""Codex CLI adapter for TODO watch (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Evidence (CP1, codex-cli 0.173.0 and the
codex-acp 2.5.0 bridge's bundled codex 0.165.0, Linux):
- The process is `codex` by comm or argv[0] basename: the TUI and the `codex app-server`
  child of codex-acp. The node wrappers (`node .../codex.js app-server`, `node codex-acp`)
  and `codex-code-mode-host` are not recognised.
- A codex that runs its core in-process (the TUI with -c overrides, the codex-acp
  app-server) holds an exclusive FLOCK WRITE on ~/.codex/thread-writer-locks/<id>.lock for
  every thread it writes. The plain/resume TUI is a thin client of the seat's app-server
  daemon, which holds those locks outside the pane: the client holds none, so its session
  is unknown (einh's ruling, 4 Dec 2026). argv `resume <id>` is never proof (/new moves on).
- Not every locked id is a conversation: only ids with a row in ~/.codex/state_5.sqlite
  `threads` (opened `mode=ro` as the owner, never `immutable=1`, which misses WAL rows)
  and an existing rollout file count. After /new the old thread's lock is held for about
  a minute beside the new one: two such ids are `ambiguous`, never a guess.
- Rollout: ~/.codex/sessions/YYYY/MM/DD/rollout-<stamp>-<id>.jsonl, one file per thread;
  /new starts a new file and writes no boundary record into the old one.
- Todos: the latest `update_plan` function_call (its `arguments` is a JSON string with the
  FULL `plan: [{step, status}]`). No such tool exists on the estate (code_mode_only
  models), so a session without one keeps no list (`none`).
- Trusted plan invocations: a role=user `input_text` whose own content-item provenance is
  `user` (the typed `$glitch-execute <path>`), or the CLI's `item_completed` UserMessage
  carrying a `{type: skill, name: glitch-execute}` element; counted once per turn.
Stdlib and common only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import urllib.parse

import common

NAME = 'codex'

_THREAD_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_LOCK_NAME = re.compile(r'(' + _THREAD_ID.pattern + r')\.lock')
_ROLLOUT_TAIL = r'/sessions/([0-9]{4})/([0-9]{2})/([0-9]{2})/(rollout-[0-9T:-]{10,40}-{id}\.jsonl)'
_MAX_LOCK_FILES = 20000
_MAX_CANDIDATES = 16
_PATCH_FILE = re.compile(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', re.MULTILINE)
_SHELL_TOOLS = ('shell', 'exec_command', 'container.exec', 'local_shell', 'exec')


def _unknown(status: str = 'session_unknown') -> dict:
    return {'status': status, 'ref': None, 'proof': None, 'cwd': None, 'files': {}}


def identify(proc: dict) -> bool:
    """`codex` by comm or argv[0] basename: the TUI or the codex-acp `codex app-server`."""
    argv = proc.get('argv') or []
    first = argv[0] if argv and isinstance(argv[0], str) else ''
    return proc.get('comm') == 'codex' or os.path.basename(first) == 'codex'


# --------------------------------------------------------------------------- locate

def _locked_thread_ids(proc: dict, view, lock_dir: Path) -> list[str]:
    """Thread ids whose writer lock this exact pid holds now (FLOCK WRITE in /proc/locks)."""
    held = {(lock['dev'], lock['inode']) for lock in view.locks()
            if lock.get('pid') == proc['pid'] and lock.get('kind') == 'FLOCK' and lock.get('mode') == 'WRITE'}
    if not held:
        return []
    found = []
    try:
        with common.scan_folder(lock_dir, [lock_dir.parent]) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAX_LOCK_FILES or len(found) >= len(held):
                    break
                match = _LOCK_NAME.fullmatch(entry.name)
                if not match:
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode) and common.dev_inode(info) in held:
                    found.append(match.group(1))
    except (OSError, ValueError):
        return []
    return sorted(found)


def _open_fds() -> set[int]:
    """The descriptors open right now. The listing's own descriptor is closed again by the time
    it is checked, so only live ones are returned (a stale number could otherwise hide a new fd)."""
    live = set()
    for name in os.listdir('/proc/self/fd'):
        if name.isdigit():
            try:
                os.fstat(int(name))
            except OSError:
                continue
            live.add(int(name))
    return live


def _only_checked_files_opened(before: set[int], checked: list[os.stat_result]) -> bool:
    """True when every descriptor that appeared since `before` is one of the checked files (same
    device and inode), whatever its name, and the main database is one of them. SQLite opening
    anything else, or a sidecar that is not the one checked, is a mismatch."""
    allowed = {(info.st_dev, info.st_ino) for info in checked}
    main = (checked[0].st_dev, checked[0].st_ino)
    seen = set()
    for fd in _open_fds() - before:
        try:
            info = os.fstat(fd)
        except OSError:
            continue
        key = (info.st_dev, info.st_ino)
        if key not in allowed:
            return False
        seen.add(key)
    return main in seen


def _thread_rows(db: Path, root: Path, ids: list[str]) -> dict[str, tuple[str, str]]:
    """{id: (rollout_path, cwd)} from state_5.sqlite, opened read-only as the owner.

    The folder, the database and its -wal and -shm files are each opened once, from "/" by an
    openat walk that refuses a link at any level (the three files relative to the one folder
    descriptor). SQLite is pointed at the database descriptor (`/proc/self/fd/<n>`) and resolves
    that name itself, so after the query every descriptor that appeared while SQLite worked, of
    any name, must be one of the files checked here, and the main database must be among them.
    Anything else raises ValueError (the caller treats it as session_unknown)."""
    folder = common.open_folder(db.parent, [root])
    opened: list[int] = [folder]
    try:
        checked: list[os.stat_result] = []
        main = -1
        for suffix in ('', '-wal', '-shm'):
            fd = common.open_in_folder(folder, db.name + suffix, missing_ok=bool(suffix))
            if fd is None:
                continue
            opened.append(fd)
            checked.append(os.fstat(fd))
            if not suffix:
                main = fd
        before = _open_fds()
        uri = 'file:' + urllib.parse.quote(f'/proc/self/fd/{main}') + '?mode=ro'
        rows = {}
        connection = sqlite3.connect(uri, uri=True, timeout=1.0)
        try:
            connection.execute('PRAGMA query_only = ON')
            for thread_id in ids:
                row = connection.execute('SELECT rollout_path, cwd FROM threads WHERE id = ?', (thread_id,)).fetchone()
                if row and isinstance(row[0], str):
                    rows[thread_id] = (row[0], row[1] if isinstance(row[1], str) else None)
            if not _only_checked_files_opened(before, checked):
                raise ValueError('the thread database changed while it was read')
        finally:
            connection.close()
        return rows
    finally:
        for fd in opened:
            os.close(fd)


def _rollout_file(root: Path, thread_id: str, recorded: str) -> Path | None:
    """The rollout under this codex home that the row names (its dated name must carry the id)."""
    match = re.search(_ROLLOUT_TAIL.replace('{id}', re.escape(thread_id)) + r'\Z', recorded)
    if not match:
        return None
    path = root / 'sessions' / match.group(1) / match.group(2) / match.group(3) / match.group(4)
    return path if path.is_file() and not path.is_symlink() else None


def locate(proc: dict, view, hint: str | None) -> dict:
    """The thread this exact pid writes, from the writer locks it holds now. hint is not used."""
    home = view.home(proc['owner'])
    root = home / '.codex'
    ids = _locked_thread_ids(proc, view, root / 'thread-writer-locks')
    if not ids:
        return _unknown()  # a thin client of the app-server daemon, or a codex that holds no thread
    ids = ids[:_MAX_CANDIDATES]
    try:
        rows = _thread_rows(root / 'state_5.sqlite', root, ids)
    except (OSError, ValueError, sqlite3.Error):
        return _unknown()
    sessions = []
    for thread_id in ids:
        if thread_id not in rows:
            continue  # a locked id without a thread row is not a conversation
        rollout = _rollout_file(root, thread_id, rows[thread_id][0])
        if rollout is not None:
            sessions.append((thread_id, rollout, rows[thread_id][1]))
    if not sessions:
        return _unknown()
    if len(sessions) > 1:
        return _unknown('ambiguous')  # e.g. the old thread's lock beside the new one after /new
    thread_id, rollout, cwd = sessions[0]
    return {'status': 'ok', 'ref': thread_id, 'proof': 'exact', 'cwd': cwd,
            'files': {'root': str(root), 'rollout': str(rollout)}}


# --------------------------------------------------------------------------- read

def _payload(record: dict) -> dict:
    payload = record.get('payload')
    return payload if isinstance(payload, dict) else {}


def _is_update_plan(record: dict) -> bool:
    payload = _payload(record)
    return record.get('type') == 'response_item' and payload.get('type') == 'function_call' \
        and payload.get('name') == 'update_plan'


def _plan_items(record: dict, limits: common.Limits) -> list[dict]:
    """The full list of one update_plan call. Raises FormatChanged on any unexpected shape."""
    arguments = _payload(record).get('arguments')
    try:
        data = json.loads(arguments) if isinstance(arguments, str) else None
    except (ValueError, RecursionError) as error:
        raise common.FormatChanged('update_plan arguments are not JSON') from error
    if not isinstance(data, dict) or not isinstance(data.get('plan'), list):
        raise common.FormatChanged('update_plan has no plan list')
    items = []
    for entry in data['plan']:
        if not isinstance(entry, dict) or not isinstance(entry.get('step'), str) or 'status' not in entry:
            raise common.FormatChanged('update_plan step shape')
        state = common.normalise_state(entry['status'])
        text = ' '.join(entry['step'].split())[:limits.max_text]
        if text and len(items) < limits.max_todos:
            items.append({'text': text, 'state': state})
    return items


def _user_command(record: dict) -> tuple[str | None, str | None]:
    """(plan argument, turn id) of a typed user message; (None, None) when not trusted."""
    payload = _payload(record)
    if record.get('type') != 'response_item' or payload.get('type') != 'message' or payload.get('role') != 'user':
        return None, None
    meta = payload.get('internal_chat_message_metadata_passthrough')
    content = payload.get('content')
    if not isinstance(meta, dict) or not isinstance(content, list):
        return None, None
    provenance = meta.get('content_item_metadata')
    if not isinstance(provenance, list) or len(provenance) != len(content):
        return None, None
    turn = meta.get('turn_id') if isinstance(meta.get('turn_id'), str) else None
    for item, item_meta in zip(content, provenance):
        origin = item_meta.get('provenance') if isinstance(item_meta, dict) else None
        if not isinstance(item, dict) or item.get('type') != 'input_text' \
                or not isinstance(origin, dict) or origin.get('type') != 'user':
            continue
        arg = common.extract_plan_arg(item.get('text'))
        if arg is not None:
            return arg, turn
    return None, None


def _skill_message(record: dict) -> tuple[str | None, str | None]:
    """(plan argument, turn id) of the CLI's own UserMessage record with the skill attached."""
    payload = _payload(record)
    if record.get('type') != 'event_msg' or payload.get('type') != 'item_completed':
        return None, None
    item = payload.get('item')
    if not isinstance(item, dict) or item.get('type') != 'UserMessage' or not isinstance(item.get('content'), list):
        return None, None
    content = [c for c in item['content'] if isinstance(c, dict)]
    if not any(c.get('type') == 'skill' and c.get('name') == 'glitch-execute' for c in content):
        return None, None
    for element in content:
        if element.get('type') == 'text':
            arg = common.extract_plan_arg(element.get('text'))
            if arg is not None:
                return arg, payload.get('turn_id') if isinstance(payload.get('turn_id'), str) else None
    return None, None


_READERS = frozenset({'cat', 'sed', 'less', 'more', 'head', 'tail', 'vim', 'vi', 'nano', 'nl', 'bat', 'tac',
                      'view', 'emacs', 'awk', 'gawk'})
_PROGRAM_FLAGS = {
    'sed': ('-e', '-f', '--expression', '--file'),
    'awk': ('-f', '-e', '--file', '--source'),
    'gawk': ('-f', '-e', '--file', '--source'),
}
_FLAGS = {
    'cat': ('-A', '-b', '-E', '-n', '-s', '-T', '-v', '--number'),
    'sed': ('-n', '-E', '-r', '-i', '--quiet', '--silent', '--regexp-extended'),
    'head': ('-q', '-v', '--quiet', '--verbose'),
    'tail': ('-f', '-F', '-q', '-v', '--follow', '--quiet', '--verbose'),
    'less': ('-N', '-R', '-S', '-X'),
    'vim': ('-R', '-n', '-d'),
    'vi': ('-R',),
    'nano': ('-v', '--view'),
    'bat': ('-n', '-p', '--plain'),
    'emacs': ('-Q', '-q', '-nw', '--no-window-system'),
}
_VALUE_FLAGS = {
    'head': ('-n', '-c', '--lines', '--bytes'),
    'tail': ('-n', '-c', '--lines', '--bytes'),
    'nl': ('-s', '--number-separator'),
    'less': ('-P', '--prompt'),
    'awk': ('-F', '-v'),
    'gawk': ('-F', '-v', '--field-separator', '--assign'),
}


def _operands(name: str, words: list[str]) -> list[str]:
    """File operands of an argv list with known options. An unknown option may consume a path."""
    program_flags = _PROGRAM_FLAGS.get(name, ())
    flags = _FLAGS.get(name, ())
    value_flags = _VALUE_FLAGS.get(name, ())
    operands, program_given, options = [], not program_flags, True
    arguments = iter(words)
    for word in arguments:
        if options and word == '--':
            options = False
            continue
        if options and word.startswith('-') and word != '-':
            flag, equals, _ = word.partition('=') if word.startswith('--') else (word, '', '')
            if flag in program_flags or flag in value_flags:
                if not equals and next(arguments, None) is None:
                    return []
                program_given = program_given or flag in program_flags
            elif word not in flags:
                return []
            continue
        if program_given:
            operands.append(word)
        else:
            program_given = True
    return operands


def _argv_paths(value: object) -> list[str]:
    """Absolute .md file operands of an exec call whose command is an argv LIST that runs a reader or
    editor. A string, or any shell text (bash -lc '...'), is never parsed and never counts."""
    if not isinstance(value, list) or not value or not all(isinstance(word, str) for word in value):
        return []
    name = os.path.basename(value[0])
    if name not in _READERS:
        return []
    return [word for word in _operands(name, value[1:]) if os.path.isabs(word) and word.lower().endswith('.md')]


def _touches(record: dict) -> list[str]:
    """Absolute paths a tool call of this session touched, from structured evidence only: an
    apply_patch whose headers name the path, or an exec call whose argv list runs a reader or
    editor on it. Shell text is never read, so such a session shows "Last requested plan"."""
    payload = _payload(record)
    if record.get('type') != 'response_item' or payload.get('type') not in ('function_call', 'custom_tool_call'):
        return []
    name = payload.get('name')
    raw = payload.get('input') if payload.get('type') == 'custom_tool_call' else payload.get('arguments')
    if not isinstance(raw, str) or len(raw) > 4 * 1024 * 1024:
        return []
    value: object = raw
    if payload.get('type') == 'function_call':
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return []
        if not isinstance(data, dict):
            return []
        value = data.get('input') if name == 'apply_patch' else data.get('command', data.get('cmd'))
    if name == 'apply_patch':
        text = ' '.join(v for v in value if isinstance(v, str)) if isinstance(value, list) else value
        if not isinstance(text, str):
            return []
        found = [m.strip() for m in _PATCH_FILE.findall(text)]
    elif name in _SHELL_TOOLS:
        found = _argv_paths(value)
    else:
        return []
    return [p for p in found[:64] if os.path.isabs(p) and len(p) <= 4096]


def _scan(records: list[dict], limits: common.Limits) -> dict:
    out = {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}
    latest_plan = None
    typed_turns: set[str] = set()
    for seq, record in enumerate(records):
        if _is_update_plan(record):
            latest_plan = record
            continue
        arg, turn = _user_command(record)
        if arg is not None:
            out['invocations'].append({'arg': arg, 'source': 'user_command', 'seq': seq})
            if turn:
                typed_turns.add(turn)
            continue
        arg, turn = _skill_message(record)
        if arg is not None:
            if turn is None or turn not in typed_turns:  # the typed message already counted it
                out['invocations'].append({'arg': arg, 'source': 'skill_load', 'seq': seq})
                if turn:
                    typed_turns.add(turn)
            continue
        for path in _touches(record):
            out['plan_touch'].append({'path': path, 'seq': seq})
    if latest_plan is not None:
        try:
            out['todos'] = _plan_items(latest_plan, limits)
            out['todo_status'] = 'ok' if out['todos'] else 'ok_empty'
        except common.FormatChanged:
            out['todo_status'], out['todos'] = 'format_changed', []
    return out


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    root = Path(files['root'])
    records = common.tail_jsonl(
        files['rollout'], [root], limits,
        lambda recs: any(_is_update_plan(r) for r in recs)
        and any(_user_command(r)[0] is not None or _skill_message(r)[0] is not None for r in recs))
    return _scan(records, limits)
