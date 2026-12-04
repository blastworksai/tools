"""Shared helpers for the TODO agent adapters and the reader (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Linux only. Stdlib only; imports nothing
from the plugin. Adapters touch /proc only through ProcView."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat

try:
    import pwd
except ImportError:  # Windows: the watcher says not_supported_os before any account lookup
    pwd = None  # type: ignore[assignment]

# --------------------------------------------------------------------------- limits


@dataclass(frozen=True)
class Limits:
    tail_bytes: int = 2 * 1024 * 1024
    max_bytes: int = 32 * 1024 * 1024
    max_todos: int = 100
    max_text: int = 240


class FormatChanged(Exception):
    """A record the adapter expects has a shape it cannot parse (renamed field, changed tool)."""


# --------------------------------------------------------------------------- file reading

_OPEN_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_CLOEXEC', 0)
_DIR_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)


def literal_parts(text: Path | str) -> list[str]:
    """The components of an absolute path as written: nothing is resolved, no link is looked through.

    Empty and "." components are dropped (the same as os.path.normpath); a ".." anywhere, a
    relative path, a NUL or a control character is refused."""
    text = os.fspath(text)
    if not isinstance(text, str) or not text.startswith('/') or any(ord(c) < 32 for c in text):
        raise ValueError('a session file path must be absolute and plain')
    raw = text.split('/')
    if '..' in raw:
        raise ValueError('the session file path has a dot-dot component')
    return [part for part in raw if part not in ('', '.')]


def _beneath(path: Path | str, allowed_roots: Iterable[Path | str], folder: bool = False) -> list[str]:
    """The literal components of path, when one allowed root is a component-prefix of it.

    Nothing is resolved (no realpath, no Path.resolve): the caller walks every component from "/"
    with O_NOFOLLOW, so a link anywhere in the path, the root's own folders included, is refused."""
    parts = literal_parts(path)
    for root in allowed_roots:
        root_parts = literal_parts(root)
        if parts[:len(root_parts)] == root_parts and (len(parts) > len(root_parts) or (folder and parts)):
            return parts
    raise ValueError('the session file is outside the agent folders')


def walk_from_root(parts: list[str], leaf_flags: int) -> int:
    """openat walk from "/": "/" is opened once, then every component (the starting folder's
    included) relative to the folder before it with O_NOFOLLOW|O_DIRECTORY; the leaf gets
    leaf_flags. No folder is ever opened by an absolute path."""
    if not parts:
        raise ValueError('nothing to open')
    current = os.open('/', os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_CLOEXEC', 0))
    try:
        for part in parts[:-1]:
            following = os.open(part, _DIR_FLAGS, dir_fd=current)
            os.close(current)
            current = following
        return os.open(parts[-1], leaf_flags, dir_fd=current)
    finally:
        os.close(current)


def open_regular(path: Path | str, allowed_roots: Iterable[Path | str]) -> int:
    """Open one regular file for reading; return the fd (caller closes it).

    The path must lie under one of allowed_roots. Every component from "/" is opened with
    openat(O_NOFOLLOW|O_DIRECTORY) from the one before it, and the leaf with
    O_NOFOLLOW|O_NONBLOCK, so a link at any level is refused and no check is separate from
    the open. fstat must show a regular file (a FIFO or device is refused; O_NONBLOCK keeps
    a FIFO from hanging)."""
    fd = walk_from_root(_beneath(path, allowed_roots), _OPEN_FLAGS)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('the session file is not a regular file')
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_folder(path: Path | str, allowed_roots: Iterable[Path | str]) -> int:
    """Open one folder (same walk as open_regular); return the fd (caller closes it)."""
    return walk_from_root(_beneath(path, allowed_roots, folder=True), _DIR_FLAGS)


@contextmanager
def scan_folder(path: Path | str, allowed_roots: Iterable[Path | str]) -> Iterator[Iterator[os.DirEntry[str]]]:
    """List a directory reached by the same link-free walk as a session file."""
    fd = open_folder(path, allowed_roots)
    try:
        with os.scandir(fd) as entries:
            yield entries
    finally:
        os.close(fd)


def open_in_folder(folder_fd: int, name: str, *, missing_ok: bool = False) -> int | None:
    """Open one regular file `name` inside an already-open folder, O_NOFOLLOW; None when absent and missing_ok."""
    if not name or '/' in name or name in ('.', '..'):
        raise ValueError('a plain file name is required')
    try:
        fd = os.open(name, _OPEN_FLAGS, dir_fd=folder_fd)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('the session file is not a regular file')
    except BaseException:
        os.close(fd)
        raise
    return fd


def _pread_exact(fd: int, length: int, offset: int) -> bytes:
    chunks, done = [], 0
    while done < length:
        chunk = os.pread(fd, length - done, offset + done)
        if not chunk:
            break
        chunks.append(chunk)
        done += len(chunk)
    return b''.join(chunks)


def _parse_jsonl(data: bytes, partial_first: bool) -> list[dict]:
    if partial_first:
        newline = data.find(b'\n')
        data = b'' if newline < 0 else data[newline + 1:]
    records = []
    for line in data.split(b'\n'):
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode('utf-8'))
        except (UnicodeDecodeError, ValueError, RecursionError):
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def tail_jsonl(path: Path | str, allowed_roots: Iterable[Path | str], limits: Limits,
               until: Callable[[list[dict]], bool]) -> list[dict]:
    """Parse the JSONL tail of a session file, oldest record first.

    Starts with the last limits.tail_bytes and doubles backwards until until(records)
    is true, the start of the file is reached, or limits.max_bytes is read. A first
    line cut by the window is dropped; undecodable and non-object lines are skipped."""
    roots = list(allowed_roots)
    fd = open_regular(path, roots)
    try:
        size = os.fstat(fd).st_size
        window = min(max(1, limits.tail_bytes), limits.max_bytes, size)
        while True:
            start = size - window
            records = _parse_jsonl(_pread_exact(fd, window, start), partial_first=start > 0)
            if start == 0 or window >= limits.max_bytes or until(records):
                return records
            window = min(window * 2, limits.max_bytes, size)
    finally:
        os.close(fd)


# --------------------------------------------------------------------------- todo states

_STATES = {
    'pending': 'pending', 'todo': 'pending', 'not_started': 'pending',
    'in_progress': 'active', 'active': 'active', 'running': 'active',
    'completed': 'done', 'done': 'done', 'complete': 'done',
    'blocked': 'blocked',
    'cancelled': 'cancelled', 'canceled': 'cancelled', 'deleted': 'cancelled',
}
TODO_STATES = ('pending', 'active', 'done', 'blocked', 'cancelled')


def normalise_state(word: object) -> str:
    if not isinstance(word, str) or word.strip().lower() not in _STATES:
        raise FormatChanged('unknown todo state')
    return _STATES[word.strip().lower()]


# --------------------------------------------------------------------------- plan argument

MAX_PLAN_ARG = 1024
# One command boundary for the operand and for the token count: a command is whole when whitespace (or the
# start) comes before it and whitespace (or the end) after it, so `/glitch-execute-preview` is no token.
_COMMAND_WORD = r'(?:/glitch-execute|\$glitch-execute|/skill:glitch-execute)'
TOKEN = re.compile(r'(?:^|(?<=\s))' + _COMMAND_WORD + r'(?=\s|$)')
_PLAN_ARG = re.compile(
    r'(?:^|(?<=\s))' + _COMMAND_WORD + r'\s+'
    r'(?:"([^"\n]*)"|\'([^\'\n]*)\'|(\S+))')
_NEGATION = re.compile(r"\b(?:don['\u2019]?t|do\s+not|never|not)\b", re.IGNORECASE)
# A sentence ends at ! ? or a line break, or at a period that is not between two digits (1.0.100 stays whole).
_SENTENCE_END = re.compile(r'[!?\n]|(?<!\d)\.|\.(?!\d)')


def extract_plan_arg(text: object) -> str | None:
    """The argument of the first /glitch-execute, $glitch-execute or /skill:glitch-execute.

    Quoted (single or double) or bare; any whitespace run after the command. An
    empty or over-long argument is None, never a truncated path."""
    if not isinstance(text, str):
        return None
    match = _PLAN_ARG.search(text)
    if not match:
        return None
    argument = next(group for group in match.groups() if group is not None)
    if not argument.strip() or len(argument) > MAX_PLAN_ARG:
        return None
    return argument


def weak_plan_arg(text: object) -> str | None:
    """The operand of a command typed mid-sentence, for the weak `skill_read` form.

    Exactly one whole command token in the prompt, no negation word earlier in its own sentence, then the
    same operand extraction as every other source. Shared by grok, agy, muse and omp."""
    if not isinstance(text, str):
        return None
    tokens = list(TOKEN.finditer(text))
    if len(tokens) != 1:
        return None
    before = text[:tokens[0].start()]
    ends = list(_SENTENCE_END.finditer(before))
    if _NEGATION.search(before[ends[-1].end():] if ends else before):
        return None
    return extract_plan_arg(text[tokens[0].start():])


# --------------------------------------------------------------------------- path joins

_SCHEME = re.compile(r'[A-Za-z][A-Za-z0-9+.-]*:')


def safe_join(cwd: str, rel: str) -> str | None:
    """cwd + rel as one plain absolute path, or None. Only for a touch's label: nothing is opened.

    Refuses an empty or relative cwd, a URL (`scheme:`), any `..` segment, NUL and control characters.
    A rel that is already absolute is kept when it lies below cwd; the result is always a strict descendant of the once-normalised cwd."""
    if not isinstance(cwd, str) or not isinstance(rel, str) or not cwd.startswith('/') or not rel:
        return None
    for text in (cwd, rel):
        if any(ord(c) < 32 for c in text) or _SCHEME.match(text) or '..' in text.split('/'):
            return None
    cwd = '/' + cwd.lstrip('/')  # POSIX keeps a leading `//` apart; here any run of leading slashes is one root
    rel = '/' + rel.lstrip('/') if rel.startswith('/') else rel
    base = os.path.normpath(cwd)
    joined = os.path.normpath(os.path.join(base, rel))
    prefix = base if base.endswith('/') else base + '/'
    if joined == base or not joined.startswith(prefix):
        return None
    return joined


# --------------------------------------------------------------------------- reader output

OUTPUT_KEYS = frozenset({'status', 'adapter', 'session_ref', 'proof', 'todos', 'plan', 'observed_at'})
STATUSES = ('ok', 'ok_empty', 'no_agent', 'ambiguous', 'session_unknown', 'format_changed',
            'sudo_refused', 'sudo_not_enabled', 'reader_missing', 'not_supported_os', 'error')
OPTIONAL_KEYS = {'candidates': 'ambiguous', 'error_code': 'error'}  # key -> the only status that carries it
ERROR_CODES = ('tree_too_large', 'process_ended', 'reader_failed', 'reader_timeout', 'bad_output',
               'home_lookup', 'os_error', 'internal')  # the fixed error_code vocabulary
PROOFS = (None, 'exact', 'last_seen')
TODO_STATUSES = ('ok', 'ok_empty', 'none', 'format_changed')
PLAN_STATUSES = ('ok', 'none', 'unresolved', 'unreadable', 'unconfirmed')
UNCONFIRMED_LABEL = 'Requested in the prompt'
PLAN_LABELS = ('Last requested plan', 'Executing')
OUTLINE_KEYS = frozenset({'kind', 'title', 'start_here', 'checkpoints', 'progress', 'source'})
MAX_CANDIDATES = 16
MAX_PATH = 4096
_NAME = re.compile(r'[a-z][a-z0-9_-]{0,39}')
# watch.py's own keys (never in the reader's output): the chosen agent and the TODO.md board summary.
WATCH_KEYS = frozenset({'agent', 'board'})
AGENT_KEYS = frozenset({'pid', 'birth', 'owner'})
BOARD_KEYS = frozenset({'path', 'lanes', 'partial'})
ACCOUNT_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]{0,31}')
_BIRTH = re.compile(r'linux:[0-9a-f-]{1,64}:[0-9]{1,20}')
MAX_BOARD_LANES = 50
MAX_LANE_TITLE = 120


def _bad(reason: str) -> ValueError:
    return ValueError('reader output: ' + reason)


_PLAN_ID = re.compile(r'plan-[0-9a-f]{12}')
_ENTITY_ID = re.compile(r'[a-z][a-z0-9_-]{0,39}')
_ENTITY_STATES = ('pending', 'active', 'blocked', 'done')
_ITEM_KINDS = ('file', 'step', 'validation')
MAX_PLAN_CHECKPOINTS, MAX_PLAN_TASKS, MAX_PLAN_ITEMS, MAX_PLAN_ENTITIES = 30, 20, 30, 500


def _bounded(value: object, limit: int, label: str) -> None:
    """The same trimmed bound plan_source applies: a plan the source validator accepts passes here
    (the block itself is capped at 1 MiB, so padding cannot grow the output past that)."""
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise _bad(label)


def _plan_entity(node: object, extra: set, seen: dict, label: str) -> dict:
    """One checkpoint, task or item: a closed key set, bounded strings, a unique id, the blocked rule."""
    if not isinstance(node, dict) or not {'id', 'text', 'state'} <= set(node) \
            or set(node) - ({'id', 'text', 'state', 'reason'} | extra):
        raise _bad(label)
    if not isinstance(node['id'], str) or not _ENTITY_ID.fullmatch(node['id']) or node['id'] in seen:
        raise _bad(label + ' id')
    _bounded(node['text'], 240, label + ' text')
    if not isinstance(node['state'], str) or node['state'] not in _ENTITY_STATES:
        raise _bad(label + ' state')
    reason = node.get('reason')
    if reason is not None:
        _bounded(reason, 400, label + ' reason')
    if (node['state'] == 'blocked') != (reason is not None) or len(seen) >= MAX_PLAN_ENTITIES:
        raise _bad(label + ' reason')
    seen[node['id']] = node['state']
    return node


def _validate_checkpoint_plan(plan: object) -> None:
    """The receiver's own check of the checkpoint view: the same closed shape and bounds as the
    plan reader, so an extra key (or an over-long string) anywhere inside it is refused."""
    if not isinstance(plan, dict) or set(plan) != {'schema', 'plan_id', 'title', 'current', 'checkpoints'} \
            or type(plan['schema']) is not int or plan['schema'] not in (1, 2) \
            or not isinstance(plan['plan_id'], str) or not _PLAN_ID.fullmatch(plan['plan_id']):
        raise _bad('plan.view plan')
    _bounded(plan['title'], 160, 'plan.view title')
    checkpoints = plan['checkpoints']
    if not isinstance(checkpoints, list) or not 1 <= len(checkpoints) <= MAX_PLAN_CHECKPOINTS:
        raise _bad('plan.view checkpoints list')
    seen: dict = {}
    for checkpoint in checkpoints:
        _plan_entity(checkpoint, {'tasks'} if plan['schema'] == 2 else set(), seen, 'checkpoint')
        tasks = checkpoint.get('tasks', [])
        if not isinstance(tasks, list) or len(tasks) > MAX_PLAN_TASKS:
            raise _bad('plan.view tasks')
        for task in tasks:
            _plan_entity(task, {'items'}, seen, 'task')
            items = task.get('items', [])
            if not isinstance(items, list) or len(items) > MAX_PLAN_ITEMS:
                raise _bad('plan.view items')
            for item in items:
                if not isinstance(item, dict) or item.get('kind') not in _ITEM_KINDS:
                    raise _bad('plan.view item kind')
                _plan_entity(item, {'kind', 'path'}, seen, 'item')
                if (item['kind'] == 'file') != ('path' in item):
                    raise _bad('plan.view item path')
                if 'path' in item:
                    _bounded(item['path'], 240, 'plan.view item path')
    current = plan['current']
    if current is not None and (not isinstance(current, str) or seen.get(current) not in ('active', 'blocked')):
        raise _bad('plan.view current')


def _text_list(value: object, limit: int, label: str) -> None:
    if not isinstance(value, list) or len(value) > limit:
        raise _bad(label)
    for line in value:
        if not isinstance(line, str) or len(line) > 240:
            raise _bad(label)


def _validate_view(view: object) -> None:
    if not isinstance(view, dict):
        raise _bad('plan.view')
    if view.get('kind') == 'checkpoints':
        if set(view) != {'kind', 'plan'}:
            raise _bad('plan.view checkpoints')
        _validate_checkpoint_plan(view['plan'])
    elif view.get('kind') == 'outline':
        if set(view) != OUTLINE_KEYS or not isinstance(view['title'], str) or len(view['title']) > 240 \
                or view['source'] != 'plan text':
            raise _bad('plan.view outline')
        _text_list(view['start_here'], 12, 'plan.view start_here')
        _text_list(view['checkpoints'], 30, 'plan.view checkpoints')
        _text_list(view['progress'], 5, 'plan.view progress')
    else:
        raise _bad('plan.view kind')


def _validate_agent(agent: object) -> None:
    if agent is None:
        return
    if not isinstance(agent, dict) or set(agent) != AGENT_KEYS or type(agent['pid']) is not int or agent['pid'] <= 0 \
            or not isinstance(agent['birth'], str) or not _BIRTH.fullmatch(agent['birth']):
        raise _bad('agent')
    owner = agent['owner']
    if owner is not None and (not isinstance(owner, str) or not ACCOUNT_NAME.fullmatch(owner)):
        raise _bad('agent.owner')


def _validate_board(board: object) -> None:
    if board is None:
        return
    if not isinstance(board, dict) or set(board) != BOARD_KEYS or not isinstance(board['partial'], bool) \
            or not isinstance(board['path'], str) or not 1 <= len(board['path']) <= MAX_PATH \
            or not board['path'].startswith('/'):
        raise _bad('board')
    lanes = board['lanes']
    if not isinstance(lanes, list) or len(lanes) > MAX_BOARD_LANES:
        raise _bad('board.lanes')
    for lane in lanes:
        if not isinstance(lane, dict) or set(lane) != {'title', 'count'} or type(lane['count']) is not int \
                or lane['count'] < 0:
            raise _bad('board lane')
        title = lane['title']
        if title is not None and (not isinstance(title, str) or not 1 <= len(title) <= MAX_LANE_TITLE):
            raise _bad('board lane title')


def validate_output(obj: object, limits: Limits = Limits(), watch: bool = False) -> dict:
    """Return obj when it is exactly the closed output shape; else raise ValueError.

    watch=False: the reader's output (no `agent`, no `board`). watch=True: watch.py's
    output, which carries both (each may be null)."""
    if not isinstance(obj, dict):
        raise _bad('not an object')
    status = obj.get('status')
    if status not in STATUSES:
        raise _bad('status')
    required = OUTPUT_KEYS | WATCH_KEYS if watch else OUTPUT_KEYS
    allowed = required | {key for key, owner in OPTIONAL_KEYS.items() if owner == status}
    if not required <= set(obj) or not set(obj) <= allowed:
        raise _bad('keys')
    if watch:
        _validate_agent(obj['agent'])
        _validate_board(obj['board'])
    adapter = obj['adapter']
    if adapter is not None and (not isinstance(adapter, str) or not _NAME.fullmatch(adapter)):
        raise _bad('adapter')
    ref = obj['session_ref']
    if ref is not None and (not isinstance(ref, str) or not 1 <= len(ref) <= 200):
        raise _bad('session_ref')
    if obj['proof'] not in PROOFS:
        raise _bad('proof')
    observed = obj['observed_at']
    if isinstance(observed, bool) or not (
            (isinstance(observed, int) and observed >= 0) or (isinstance(observed, str) and 1 <= len(observed) <= 40)):
        raise _bad('observed_at')

    todos = obj['todos']
    if not isinstance(todos, dict) or set(todos) != {'status', 'items'} or todos['status'] not in TODO_STATUSES:
        raise _bad('todos')
    items = todos['items']
    if not isinstance(items, list) or len(items) > limits.max_todos:
        raise _bad('todos.items')
    for item in items:
        if not isinstance(item, dict) or set(item) != {'text', 'state'} or item['state'] not in TODO_STATES \
                or not isinstance(item['text'], str) or not 1 <= len(item['text']) <= limits.max_text:
            raise _bad('todo item')

    plan = obj['plan']
    if not isinstance(plan, dict) or set(plan) != {'status', 'path', 'label', 'view'} \
            or plan['status'] not in PLAN_STATUSES:
        raise _bad('plan')
    path = plan['path']
    if path is not None and (not isinstance(path, str) or not 1 <= len(path) <= MAX_PATH):
        raise _bad('plan.path')
    if plan['status'] == 'ok':
        if path is None or plan['label'] not in PLAN_LABELS:
            raise _bad('plan ok needs path and label')
        _validate_view(plan['view'])
    elif plan['status'] == 'unconfirmed':
        if path is None or plan['label'] != UNCONFIRMED_LABEL or plan['view'] is not None:
            raise _bad('unconfirmed plan needs path and label, no view')
    elif plan['label'] is not None or plan['view'] is not None:
        raise _bad('only an ok plan carries a label and view')

    if 'candidates' in obj:
        candidates = obj['candidates']
        if not isinstance(candidates, list) or not 2 <= len(candidates) <= MAX_CANDIDATES:
            raise _bad('candidates')
        for candidate in candidates:
            if not isinstance(candidate, dict) or set(candidate) != {'pid', 'adapter'} \
                    or type(candidate['pid']) is not int or candidate['pid'] <= 0 \
                    or not isinstance(candidate['adapter'], str) or not _NAME.fullmatch(candidate['adapter']):
                raise _bad('candidate')
    if status == 'error' and obj.get('error_code') not in ERROR_CODES:
        raise _bad('error_code')
    return obj


# --------------------------------------------------------------------------- /proc

LOCK_KINDS = ('FLOCK', 'POSIX', 'OFDLCK')
LOCK_MODES = ('READ', 'WRITE')
# /proc/locks prints "<n>: KIND ADVISORY MODE PID MAJ:MIN:INODE START END" with the
# device as kernel "%02x:%02x" (hex). Blocked waiters are printed as "<n>: -> KIND ..."
# and hold nothing, so they are skipped. An OFD lock has no owning pid (-1).
_LOCK_LINE = re.compile(
    r'^\d+:\s+(?P<waiter>->\s+)?(?P<kind>\S+)\s+\S+\s+(?P<mode>\S+)\s+(?P<pid>-?\d+)\s+'
    r'(?P<major>[0-9a-fA-F]+):(?P<minor>[0-9a-fA-F]+):(?P<inode>\d+)\s')


def format_dev(major: int, minor: int) -> str:
    """The device as /proc/locks prints it: kernel %02x:%02x, lower-case hex."""
    return f'{major:02x}:{minor:02x}'


def dev_inode(info: os.stat_result) -> tuple[str, int]:
    return format_dev(os.major(info.st_dev), os.minor(info.st_dev)), info.st_ino


def parse_locks(text: str) -> list[dict]:
    locks = []
    for line in text.splitlines():
        match = _LOCK_LINE.match(line)
        if not match or match.group('waiter') or match.group('kind') not in LOCK_KINDS \
                or match.group('mode') not in LOCK_MODES:
            continue
        locks.append({'pid': int(match.group('pid')), 'kind': match.group('kind'), 'mode': match.group('mode'),
                      'dev': format_dev(int(match.group('major'), 16), int(match.group('minor'), 16)),
                      'inode': int(match.group('inode'))})
    return locks


class ProcView:
    """The real /proc, read-only. Tests pass a fake with the same methods, or a root folder."""

    def __init__(self, root: Path | str = '/proc'):
        self.root = Path(root)

    def locks(self) -> list[dict]:
        return parse_locks((self.root / 'locks').read_text(encoding='ascii', errors='replace'))

    def fd_targets(self, pid: int) -> list[str]:
        folder = self.root / str(int(pid)) / 'fd'
        try:
            names = os.listdir(folder)
        except (PermissionError, FileNotFoundError, ProcessLookupError):
            return []
        targets = []
        for name in sorted(names, key=lambda n: int(n) if n.isdigit() else -1):
            try:
                targets.append(os.readlink(folder / name))
            except OSError:
                continue
        return targets

    def fdinfo_locks(self, pid: int) -> list[dict]:
        folder = self.root / str(int(pid))
        try:
            names = os.listdir(folder / 'fdinfo')
        except (PermissionError, FileNotFoundError, ProcessLookupError):
            return []
        found = []
        for name in sorted((n for n in names if n.isdigit()), key=int):
            try:
                info = (folder / 'fdinfo' / name).read_text(encoding='ascii', errors='replace')
                if not any(line.startswith('lock:') for line in info.splitlines()):
                    continue
                found.append({'fd': int(name), 'target': os.readlink(folder / 'fd' / name)})
            except OSError:
                continue
        return found

    def children_tree(self, pid: int) -> list[dict]:
        # watch.py supplies the process walk through process_identity.descendants; the
        # reader module set never imports process_identity, so it is not implemented here.
        raise NotImplementedError('children_tree comes from watch.py via process_identity.descendants')

    def home(self, owner: str | int) -> Path:
        """The owner's home folder; fails closed (ValueError) when the account cannot be looked up."""
        if pwd is None:
            raise ValueError('the agent account cannot be looked up')
        try:
            text = str(owner)
            entry = pwd.getpwuid(int(text)) if text.isdigit() else pwd.getpwnam(text)
        except (KeyError, ValueError, OverflowError) as error:
            raise ValueError('the agent account cannot be looked up') from error
        home = Path(entry.pw_dir)
        if not home.is_absolute() or home == Path('/'):
            raise ValueError('the agent account has no usable home folder')
        return home

    def stat_dev_inode(self, path: Path | str) -> tuple[str, int]:
        """(dev, inode) of path itself (a symlink is not followed), dev formatted as in /proc/locks."""
        return dev_inode(os.stat(path, follow_symlinks=False))
