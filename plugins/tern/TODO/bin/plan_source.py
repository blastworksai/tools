#!/usr/bin/env python3
"""Plan reading and validation, shared by todo.py and the watch reader. Blastworks.ai; MIT.

Moved unchanged out of todo.py (SKILLS-360 CP2). Stdlib only; imports nothing from the plugin."""
from __future__ import annotations

import codecs
from collections.abc import Iterable, Iterator
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import BinaryIO

START = '<!-- TERN-SESSION:START -->'
END = '<!-- TERN-SESSION:END -->'
CHECKPOINT_BLOCK_BYTES = 1024 * 1024
SCAN_CHUNK_BYTES = 64 * 1024
START_MARKER, END_MARKER = START.encode('ascii'), END.encode('ascii')
MARKERS = re.compile(b'|'.join(map(re.escape, (START_MARKER, END_MARKER))))
MARKER_TAIL_BYTES = max(len(START_MARKER), len(END_MARKER)) - 1
STATES = {'pending', 'active', 'blocked', 'done'}


class LegacyPlan(ValueError):
    """The canonical plan lacks both markers and can be deliberately adopted."""


class InvalidCheckpointBlock(ValueError):
    """An existing checkpoint block is malformed or does not match its schema."""


class CatalogScanExceeded(ValueError):
    """The candidate grew beyond the catalog's allotted scan bytes."""


MAX_CHECKPOINTS = 30
MAX_TASKS = 20      # per checkpoint
MAX_ITEMS = 30      # per task
MAX_ENTITIES = 500  # checkpoints + tasks + items, so every reader and board stays bounded
ITEM_KINDS = {'file', 'step', 'validation'}
ID_RE = re.compile(r'[a-z][a-z0-9_-]{0,39}')


def _text(value, label, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError(f'{label} must contain 1\u2013{limit} characters')


def _entity(item, label, extra, ids, active):
    """Validate the fields every nested entity shares; ids are unique across the whole plan."""
    if not isinstance(item, dict) or not {'id', 'text', 'state'} <= set(item) or set(item) - ({'id', 'text', 'state', 'reason'} | extra):
        raise ValueError(f'{label} needs id, text, state and optional reason'
                         + (' plus ' + ', '.join(sorted(extra)) if extra else '') + ' only')
    if not isinstance(item['id'], str) or not ID_RE.fullmatch(item['id']) or item['id'] in ids:
        raise ValueError(f'{label} ids must be stable and unique across the whole plan')
    _text(item['text'], f'{label} text', 240)
    if not isinstance(item['state'], str) or item['state'] not in STATES:
        raise ValueError(f'unsupported {label} state')
    reason = item.get('reason')
    if reason is not None:
        _text(reason, 'blocked reason', 400)
    if (item['state'] == 'blocked') != (reason is not None):
        raise ValueError(f'only blocked {label}s carry a required reason')
    if len(ids) >= MAX_ENTITIES:
        raise ValueError(f'a plan holds at most {MAX_ENTITIES} checkpoints, tasks and steps together')
    ids[item['id']] = item['state']
    if item['state'] == 'active':
        active.append(item['id'])


def validate(plan):
    """Closed, bounded plan shape. Schema 1 holds checkpoints only; schema 2 nests
    checkpoint -> task -> file/step/validation item. Parents are structural, so a
    parent reference cannot dangle; every unknown key is refused."""
    if not isinstance(plan, dict) or set(plan) != {'schema', 'plan_id', 'title', 'current', 'checkpoints'}:
        raise ValueError('checkpoint block needs schema, plan_id, title, current and checkpoints only')
    schema = plan['schema']
    if type(schema) is not int or schema not in (1, 2):
        raise ValueError('unsupported checkpoint schema')
    if not isinstance(plan['plan_id'], str) or not re.fullmatch(r'plan-[0-9a-f]{12}', plan['plan_id']):
        raise ValueError('invalid stable plan_id')
    _text(plan['title'], 'plan title', 160)
    if not isinstance(plan['checkpoints'], list) or not 1 <= len(plan['checkpoints']) <= MAX_CHECKPOINTS:
        raise ValueError(f'use 1\u2013{MAX_CHECKPOINTS} agreed checkpoints')
    ids, active = {}, []
    for checkpoint in plan['checkpoints']:
        _entity(checkpoint, 'checkpoint', {'tasks'} if schema == 2 else set(), ids, active)
        tasks = checkpoint.get('tasks', [])
        if not isinstance(tasks, list) or len(tasks) > MAX_TASKS:
            raise ValueError(f'a checkpoint holds at most {MAX_TASKS} tasks, in a list')
        for task in tasks:
            _entity(task, 'task', {'items'}, ids, active)
            items = task.get('items', [])
            if not isinstance(items, list) or len(items) > MAX_ITEMS:
                raise ValueError(f'a task holds at most {MAX_ITEMS} items, in a list')
            for item in items:
                if not isinstance(item, dict) or item.get('kind') not in ITEM_KINDS:
                    raise ValueError('an item needs kind file, step or validation')
                _entity(item, 'item', {'kind', 'path'}, ids, active)
                has_path = 'path' in item
                if (item['kind'] == 'file') != has_path:
                    raise ValueError('only file items carry a required path')
                if has_path:
                    _text(item['path'], 'file path', 240)
    current = plan['current']
    if current is not None and (not isinstance(current, str) or current not in ids or ids[current] not in {'active', 'blocked'}):
        raise ValueError('current must name an active/blocked entity, or be null')
    # Several entities may be active at once (parallel builders); current is an optional focus on one active/blocked entity.
    return plan


def _plan_chunks(stream: BinaryIO, scan_limit: int | None) -> Iterator[bytes]:
    while True:
        size = SCAN_CHUNK_BYTES if scan_limit is None else min(SCAN_CHUNK_BYTES, scan_limit + 1)
        chunk = stream.read(size)
        if not chunk:
            return
        if scan_limit is not None:
            scan_limit -= len(chunk)
            if scan_limit < 0:
                raise CatalogScanExceeded('PLAN grew while listing plans')
        yield chunk


def _scan_checkpoint_block(chunks: Iterable[bytes]) -> str:
    decoder = codecs.getincrementaldecoder('utf-8')()
    counts = [0, 0]
    block = bytearray()
    tail = b''
    out_of_order = False

    def retain(data: bytes) -> None:
        remaining = CHECKPOINT_BLOCK_BYTES + 1 - len(block)
        if counts == [1, 0] and remaining > 0:
            block.extend(data[:remaining])

    for chunk in chunks:
        # Validate even unrelated prose. Markers are ASCII, so none can be
        # mistaken for part of a multibyte UTF-8 character.
        decoder.decode(chunk)
        data = tail + chunk
        cursor = 0
        for marker in MARKERS.finditer(data):
            retain(data[cursor:marker.start()])
            index = 0 if marker.group() == START_MARKER else 1
            if index == 1 and counts[0] == 0:
                out_of_order = True
            counts[index] += 1
            cursor = marker.end()
        # A partial marker can only begin in this suffix. Never search bytes
        # that already belonged to a complete marker again.
        scanned = max(cursor, len(data) - MARKER_TAIL_BYTES)
        retain(data[cursor:scanned])
        tail = data[scanned:]
    decoder.decode(b'', final=True)
    if counts != [1, 1]:
        error = LegacyPlan if counts == [0, 0] else InvalidCheckpointBlock
        raise error('PLAN needs one explicit TERN-SESSION checkpoint block; deliberately adopt it through the planning workflow')
    if out_of_order:
        raise InvalidCheckpointBlock('checkpoint block markers are out of order')
    if len(block) > CHECKPOINT_BLOCK_BYTES:
        raise InvalidCheckpointBlock('PLAN checkpoint block exceeds 1 MiB')
    return block.decode('utf-8').replace('\r\n', '\n').strip()


PLAN_SCAN_BYTES = 4 * 1024 * 1024  # the reader looks at a bounded prefix of a plan, never all of a huge file


def literal_parts(text: str) -> list[str]:
    """The components of an absolute path as written; nothing is resolved (no realpath, no
    Path.resolve). Empty and "." components are dropped, as os.path.normpath does; a "..", a relative
    path or a control character is refused."""
    if not isinstance(text, str) or not text.startswith('/') or any(ord(c) < 32 for c in text):
        raise ValueError('a plan path must be absolute and plain')
    raw = text.split('/')
    if '..' in raw:
        raise ValueError('a plan path may not contain ..')
    return [part for part in raw if part not in ('', '.')]


def _open_literal(parts: list[str], leaf_flags: int) -> int:
    """openat walk from "/": "/" is opened once, then every component (the first included) relative
    to the one before it with O_NOFOLLOW|O_DIRECTORY; the leaf gets leaf_flags. A link at any level
    is refused, never followed, and no folder is opened by an absolute path."""
    if not parts:
        raise ValueError('nothing to open')
    cloexec = getattr(os, 'O_CLOEXEC', 0)
    folder = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0) | cloexec
    current = os.open('/', os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | cloexec)
    try:
        for part in parts[:-1]:
            following = os.open(part, folder, dir_fd=current)
            os.close(current)
            current = following
        return os.open(parts[-1], leaf_flags | cloexec, dir_fd=current)
    finally:
        os.close(current)


_FILE_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
_DIR_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)


def open_beneath(path: str | Path, beneath: str | Path) -> int:
    """Open path for reading when the plan area `beneath` is a component-prefix of it, walking the
    literal path from "/" (see _open_literal). Nothing is resolved."""
    parts, area = literal_parts(str(path)), literal_parts(str(beneath))
    if len(parts) <= len(area) or parts[:len(area)] != area:
        raise ValueError('PLAN must lie below the plan area')
    return _open_literal(parts, _FILE_FLAGS)


def read_plan(path: Path, *, scan_limit: int | None = None, beneath: Path | None = None) -> dict:
    """The validated checkpoint block of one plan file.

    beneath (the reader passes the plan area): open by a literal openat walk from "/", and
    look at no more than PLAN_SCAN_BYTES (a larger file is a ValueError, never a full scan)."""
    if not path.is_absolute():
        raise ValueError('PLAN path must be absolute on the agent machine')
    if beneath is not None:
        fd = open_beneath(path, beneath)
        scan_limit = PLAN_SCAN_BYTES if scan_limit is None else min(scan_limit, PLAN_SCAN_BYTES)
        try:
            if os.fstat(fd).st_size > scan_limit:
                raise ValueError('PLAN is larger than the reader scans')
        except BaseException:
            os.close(fd)
            raise
    else:
        if path.is_symlink():
            raise ValueError('PLAN must be a regular non-symlink file')
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        fd = os.open(path, flags)
    try:
        stream = os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise
    with stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('PLAN must be a regular file')
        try:
            block = _scan_checkpoint_block(_plan_chunks(stream, scan_limit))
        except CatalogScanExceeded:
            if beneath is None:
                raise
            raise ValueError('PLAN is larger than the reader scans') from None
    if not block.startswith('```json\n') or not block.endswith('\n```'):
        raise InvalidCheckpointBlock('checkpoint block must contain one fenced JSON object')
    try:
        return validate(json.loads(block[len('```json\n'):-len('\n```')]))
    except (ValueError, RecursionError, TypeError) as error:
        raise InvalidCheckpointBlock(str(error)) from error


def verify_glitch_root(path: Path) -> Path:
    """Verify the configured local Glitch root by its managed execute entry points."""
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
        raise ValueError('Glitch root must be an absolute local path')
    root = path.resolve(strict=True)
    markers = (root / '.claude/scripts/plan_check.py',
               root / '.claude/skills/glitch-execute/SKILL.md')
    for marker in markers:
        canonical = marker.resolve(strict=True)
        if not canonical.is_relative_to(root) or not canonical.is_file():
            raise ValueError('configured path is not a Glitch root')
    _plan_area(root)
    return root


def _plan_area(root: Path) -> Path:
    plans = root / 'plans'
    canonical = plans.resolve(strict=True)
    if canonical == root or not canonical.is_relative_to(root) or not canonical.is_dir():
        raise ValueError('Glitch plans must be a directory inside the configured root')
    return canonical


def _canonical_plan(candidate: Path, area: Path) -> Path:
    canonical = candidate.resolve(strict=True)
    if not canonical.is_relative_to(area):
        raise ValueError('the plan resolves outside the canonical plan area')
    if canonical.suffix.lower() != '.md' or not canonical.is_file() or any(ord(c) < 32 for c in str(canonical)):
        raise ValueError('the plan must be a regular Markdown file')
    return canonical


def catalog_root(cwd: Path | None) -> Path:
    configured = os.environ.get('GLITCH_ROOT')
    if configured:
        return verify_glitch_root(Path(configured))
    home = Path.home()
    candidates = (home / 'glitch', home / 'Glitch', home / '.glitch', Path('/opt/glitch'))
    if cwd is not None and cwd.is_absolute():
        candidates = (cwd, *cwd.parents, *candidates)
    for candidate in candidates:
        try:
            return verify_glitch_root(candidate)
        except (OSError, ValueError):
            continue
    raise ValueError('Could not find a Glitch plans folder on this host.')


def _raise_walk_error(error: OSError) -> None:
    raise error


def resolve_execute_plan(root: Path, argument: str) -> Path:
    """Resolve one decoded execute operand without examining other workspaces."""
    if not isinstance(argument, str) or not argument.strip() or any(ord(c) < 32 for c in argument):
        raise ValueError('execute needs one explicit plan path')
    requested = Path(argument)
    if requested.suffix.lower() != '.md' or '..' in requested.parts:
        raise ValueError('execute needs a Markdown plan path within Glitch plans')
    root = verify_glitch_root(root)
    plans = _plan_area(root)
    bare_name = not requested.is_absolute() and len(requested.parts) == 1
    candidate = plans / requested if bare_name else root / requested
    if not (candidate.is_relative_to(plans) or candidate.is_relative_to(root / 'plans')):
        raise ValueError('execute plan must be in the canonical plan area')
    try:
        candidate.lstat()
    except FileNotFoundError:
        if not bare_name:
            raise
    else:
        return _canonical_plan(candidate, plans)

    archive = (plans / 'archive').resolve(strict=True)
    if archive == plans or not archive.is_relative_to(plans) or not archive.is_dir():
        raise ValueError('Glitch plan archive must be inside the canonical plan area')
    matches = set()
    for directory, _, files in os.walk(archive, onerror=_raise_walk_error):
        if requested.name in files:
            matches.add(_canonical_plan(Path(directory) / requested, archive))
            if len(matches) > 1:
                raise ValueError('the explicit plan name matches multiple archived plans')
    if not matches:
        raise FileNotFoundError('the explicit plan is absent from Glitch plans and archive')
    return matches.pop()


# --------------------------------------------------------------------------- the reader's literal plan road
# The watch reader never resolves a path: it names the Glitch root, the plans folder and the plan by
# their literal components and opens every one by the openat walk, so any link in the way is a refusal.

MAX_ARCHIVE_ENTRIES = 20000
MAX_ARCHIVE_DEPTH = 8


def _exists_regular(parts: list[str]) -> bool:
    """True for a regular file reached without a link; False when absent; OSError (a link, a loop) otherwise."""
    try:
        fd = _open_literal(parts, _FILE_FLAGS)
    except FileNotFoundError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('the plan must be a regular Markdown file')
    finally:
        os.close(fd)
    return True


def verify_literal_root(root: str) -> list[str]:
    """The components of the plans folder of a Glitch root named literally; ValueError/OSError when it is not one.

    A root has plans/ plus the managed execute entry points, each reached without a link."""
    parts = literal_parts(root)
    for marker in (('.claude', 'scripts', 'plan_check.py'), ('.claude', 'skills', 'glitch-execute', 'SKILL.md')):
        if not _exists_regular([*parts, *marker]):
            raise ValueError('configured path is not a Glitch root')
    area = [*parts, 'plans']
    os.close(_open_literal(area, _DIR_FLAGS))
    return area


def literal_roots(cwd: str | None, glitch_root: str | None, restrict: bool) -> Iterator[str]:
    """Candidate Glitch roots, most specific first. restrict (cross-account): only the agent's own
    working folder and its ancestors; the explicit root, GLITCH_ROOT, the home folders and /opt/glitch
    are never consulted."""
    chain = []
    if isinstance(cwd, str) and cwd.startswith('/'):
        parts = literal_parts(cwd)
        chain = ['/' + '/'.join(parts[:count]) for count in range(len(parts), -1, -1)]
    if restrict:
        yield from chain
        return
    explicit = glitch_root or os.environ.get('GLITCH_ROOT')
    if explicit:
        yield explicit
        return
    home = os.path.expanduser('~')
    yield from (*chain, *(os.path.join(home, name) for name in ('glitch', 'Glitch', '.glitch')), '/opt/glitch')


def _archive_matches(area: list[str], name: str) -> list[list[str]]:
    """Plans called `name` below plans/archive, found by walking open folders; links are never entered."""
    found: list[list[str]] = []
    budget = [MAX_ARCHIVE_ENTRIES]

    def visit(fd: int, trail: list[str], depth: int) -> None:
        with os.scandir(fd) as entries:
            for entry in entries:
                budget[0] -= 1
                if budget[0] < 0:
                    raise ValueError('the plan archive is too large to search')
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth >= MAX_ARCHIVE_DEPTH:
                        raise ValueError('the plan archive is too deep to search')
                    child = os.open(entry.name, _DIR_FLAGS, dir_fd=fd)
                    try:
                        visit(child, [*trail, entry.name], depth + 1)
                    finally:
                        os.close(child)
                elif entry.name == name and entry.is_file(follow_symlinks=False):
                    found.append([*trail, entry.name])

    start = _open_literal([*area, 'archive'], _DIR_FLAGS)
    try:
        visit(start, [*area, 'archive'], 0)
    finally:
        os.close(start)
    return found


def resolve_literal_plan(root: str, argument: str) -> tuple[list[str], list[str]]:
    """(plans-folder components, plan components) for one execute operand, with nothing resolved.

    The operand is a bare name (in plans/, else one match in plans/archive), an absolute path, or a
    path relative to the root; the plan must be a .md regular file below the root's plans folder."""
    if not isinstance(argument, str) or not argument.strip() or any(ord(c) < 32 for c in argument):
        raise ValueError('execute needs one explicit plan path')
    requested = PurePosixPath(argument)
    if requested.suffix.lower() != '.md' or '..' in requested.parts:
        raise ValueError('execute needs a Markdown plan path within Glitch plans')
    area = verify_literal_root(root)
    bare = not requested.is_absolute() and len(requested.parts) == 1
    if bare:
        candidate = [*area, requested.name]
    elif requested.is_absolute():
        candidate = literal_parts(argument)
    else:
        candidate = [*literal_parts(root), *requested.parts]
    candidate = [part for part in candidate if part not in ('', '.')]
    if len(candidate) <= len(area) or candidate[:len(area)] != area:
        raise ValueError('execute plan must be in the plan area')
    if _exists_regular(candidate):
        return area, candidate
    if not bare:
        raise FileNotFoundError('the explicit plan is absent')
    matches = _archive_matches(area, requested.name)
    if len(matches) > 1:
        raise ValueError('the explicit plan name matches multiple archived plans')
    if not matches:
        raise FileNotFoundError('the explicit plan is absent from Glitch plans and archive')
    return area, matches[0]
