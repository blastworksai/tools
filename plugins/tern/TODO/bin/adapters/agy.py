"""Antigravity CLI (agy) adapter for TODO watch (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Evidence (CP1, agy 1.5.22 TUI and `agy acp`, Linux):
- TUI: the process holds an exclusive FLOCK (WRITE) on
  ~/.gemini/antigravity-cli/presence/<convId>.lock. /proc/locks names it by dev:inode only;
  the inode is matched against the presence folder. Released lock files stay on disk
  (hundreds of 0-byte files), so a file alone proves nothing: only a live FLOCK WRITE
  held by this pid counts. /clear releases the old flock and takes one on the new
  conversation. No flock exists before the first prompt -> `no_session_yet`.
- `agy acp`: no presence lock; the process holds conversations/<convId>.db (and -wal/-shm)
  open, so /proc/<pid>/fd names the conversation. No such fd -> `session_unknown`.
- Transcript: brain/<convId>/.system_generated/logs/transcript.jsonl (written from the
  first turn; a conversation /clear just created has none yet).
- Todos: the latest `update_steps` tool call of a MODEL PLANNER_RESPONSE; args.steps is a
  JSON string of the full list [{status, title}].
- Trusted plan invocations: a USER_INPUT record with source USER_EXPLICIT whose
  <USER_REQUEST> starts with /glitch-execute and whose <ADDITIONAL_METADATA> carries the
  CLI's own `/glitch-execute is a [Slash Command]:` SKILL block naming a
  .../glitch-execute/SKILL.md path. Model text is never read for invocations.
- A conversation file never holds a /clear boundary (a new conversation is a new file).
- Mid-sentence command (CP6 capture, agy 1.5.22): a typed `Please run /glitch-execute <arg> now`
  carries NO skill block; the model opens .../glitch-execute/SKILL.md itself with `read_file`.
  Such a USER_INPUT is the weak source `skill_read` (the reader never opens it across accounts),
  emitted only when the prompt holds exactly ONE command token, none negated in its sentence, and
  a MODEL PLANNER_RESPONSE with an explicit status `DONE` (a missing status is not confirmed) of the same
  user turn, before the model's separate final response record (text, no tool call) ends the turn, calls the `read_file` tool on a
  .../glitch-execute/SKILL.md `Path`. One read confirms once. The arg is the user's own; model text
  is never read. The invocation's seq is the user record's.
- plan_touch (CP6 capture): the file tools take `Path` (read_file), `AbsolutePath` or `TargetFile`;
  every value is a JSON-encoded string (`"\"plans/x.md\""`), absolute or relative to agy's cwd.
  agy records no cwd, so a relative plan operand cannot resolve under another account: the reader then shows
  the path as typed and opens nothing (status `unconfirmed`); a follow-up will build the folder-held version.
Stdlib and common only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat

import common

NAME = 'agy'

_CONV_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_PRESENCE_FILE = re.compile(r'(' + _CONV_ID.pattern + r')\.lock')
_CONV_DB = re.compile(r'(' + _CONV_ID.pattern + r')\.db(?:-wal|-shm)?')
_MAX_PRESENCE = 50000
_REQUEST = re.compile(r'\A<USER_REQUEST>\n(.*?)\n</USER_REQUEST>\n', re.DOTALL)
_METADATA = re.compile(r'<ADDITIONAL_METADATA>\n(.*?)\n?</ADDITIONAL_METADATA>', re.DOTALL)
_SLASH_SKILL = re.compile(r'(?:^|\n)/glitch-execute is a \[Slash Command\]:\n<SKILL>(.*?)</SKILL>', re.DOTALL)
_SKILL_PATH = re.compile(r'(?:^|\n)/\S*/glitch-execute/SKILL\.md(?:\n|$)')
_TOUCH_KEYS = ('AbsolutePath', 'TargetFile', 'Path')
_SKILL_FILE = re.compile(r'(?:^|/)glitch-execute/SKILL\.md\Z')


def _unknown(status: str = 'session_unknown') -> dict:
    return {'status': status, 'ref': None, 'proof': None, 'cwd': None, 'files': {}}


def _is_acp(argv: list) -> bool:
    return len(argv) > 1 and argv[1] == 'acp'


def identify(proc: dict) -> bool:
    """`agy` by comm or argv[0] basename (the TUI and `agy acp`)."""
    argv = proc.get('argv') or []
    first = argv[0] if argv and isinstance(argv[0], str) else ''
    return proc.get('comm') == 'agy' or os.path.basename(first) == 'agy'


# --------------------------------------------------------------------------- locate

def _presence_flocks(root: Path, view, pid: int) -> list[str] | None:
    """Conversation ids whose presence lock this pid holds as FLOCK WRITE; None = no flock at all."""
    held = {(lock['dev'], lock['inode']) for lock in view.locks()
            if lock.get('pid') == pid and lock.get('kind') == 'FLOCK' and lock.get('mode') == 'WRITE'}
    if not held:
        return None
    presence = root / 'presence'
    found = []
    try:
        with common.scan_folder(presence, [root]) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAX_PRESENCE:
                    return []
                match = _PRESENCE_FILE.fullmatch(entry.name)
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
    return sorted(set(found))


def _acp_conversations(root: Path, view, pid: int) -> list[str]:
    prefix = str(root / 'conversations') + os.sep
    found = set()
    for target in view.fd_targets(pid):
        if isinstance(target, str) and target.startswith(prefix):
            match = _CONV_DB.fullmatch(target[len(prefix):])
            if match:
                found.add(match.group(1))
    return sorted(found)


def locate(proc: dict, view, hint: str | None) -> dict:
    """The conversation this pid holds now (live flock or open conversation db); hints are not used."""
    home = view.home(proc['owner'])
    root = home / '.gemini' / 'antigravity-cli'
    if _is_acp(proc.get('argv') or []):
        ids = _acp_conversations(root, view, proc['pid'])
        if not ids:
            return _unknown()
    else:
        ids = _presence_flocks(root, view, proc['pid'])
        if ids is None:
            return _unknown('no_session_yet')  # proven: no flock before the first prompt
        if not ids:
            return _unknown()
    if len(ids) > 1:
        return _unknown('ambiguous')
    conv = ids[0]
    transcript = root / 'brain' / conv / '.system_generated' / 'logs' / 'transcript.jsonl'
    return {'status': 'ok', 'ref': conv, 'proof': 'exact', 'cwd': None,
            'files': {'root': str(root), 'transcript': str(transcript)}}


# --------------------------------------------------------------------------- read

def _steps(record: dict) -> list | None:
    """The `steps` argument of the record's latest update_steps call, or None if it has none."""
    if record.get('type') != 'PLANNER_RESPONSE' or record.get('source') != 'MODEL':
        return None
    calls = record.get('tool_calls')
    latest, seen = None, False
    for call in calls if isinstance(calls, list) else []:
        if isinstance(call, dict) and call.get('name') == 'update_steps':
            args = call.get('args')
            if not isinstance(args, dict) or 'steps' not in args:
                raise common.FormatChanged('update_steps args')
            latest, seen = args['steps'], True
    if not seen:
        return None  # no update_steps call in this record; a call with steps null is drift, not absence
    if isinstance(latest, str):
        try:
            latest = json.loads(latest)
        except ValueError as error:
            raise common.FormatChanged('update_steps steps') from error
    if not isinstance(latest, list):
        raise common.FormatChanged('update_steps steps')
    return latest


def _has_steps(record: dict) -> bool:
    try:
        return _steps(record) is not None
    except common.FormatChanged:
        return True


def _invocation_arg(record: dict) -> str | None:
    if record.get('type') != 'USER_INPUT' or record.get('source') != 'USER_EXPLICIT':
        return None
    content = record.get('content')
    if not isinstance(content, str):
        return None
    request = _REQUEST.match(content)
    if not request or not request.group(1).lstrip().startswith('/glitch-execute'):
        return None
    metadata = _METADATA.search(content, request.end())
    skill = _SLASH_SKILL.search(metadata.group(1)) if metadata else None
    if not skill or not _SKILL_PATH.search(skill.group(1)):
        return None
    return common.extract_plan_arg(request.group(1).strip())


def _path_value(value: object) -> str | None:
    """A file-tool path as agy records it: a JSON-encoded string (or a bare one); never empty or odd."""
    if isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if isinstance(value, str) and value and len(value) <= 4096 and '\0' not in value:
        return value
    return None


def _file_paths(record: dict) -> list[str]:
    if record.get('type') != 'PLANNER_RESPONSE' or record.get('source') != 'MODEL':
        return []
    calls = record.get('tool_calls')
    out = []
    for call in calls if isinstance(calls, list) else []:
        args = call.get('args') if isinstance(call, dict) else None
        for key in _TOUCH_KEYS if isinstance(args, dict) else ():
            path = _path_value(args.get(key))
            if path is not None:
                out.append(path)
    return out


def _touches(record: dict, seq: int) -> list[dict]:
    return [{'path': path, 'seq': seq} for path in _file_paths(record)]


def _reads_skill(record: dict) -> bool:
    """A finished MODEL step that calls the read tool (`read_file`) on the glitch-execute skill file."""
    if record.get('type') != 'PLANNER_RESPONSE' or record.get('source') != 'MODEL' \
            or record.get('status') != 'DONE':
        return False
    calls = record.get('tool_calls')
    for call in calls if isinstance(calls, list) else []:
        args = call.get('args') if isinstance(call, dict) else None
        if isinstance(args, dict) and call.get('name') == 'read_file':
            path = _path_value(args.get('Path'))
            if path is not None and _SKILL_FILE.search(path):
                return True
    return False


def _ends_turn(record: dict) -> bool:
    """The model's separate final response: a finished PLANNER_RESPONSE with text and no tool call (capture step 6)."""
    return record.get('type') == 'PLANNER_RESPONSE' and record.get('source') == 'MODEL' \
        and record.get('status') == 'DONE' and not record.get('tool_calls') \
        and isinstance(record.get('content'), str) and bool(record['content'].strip())


def _is_user_input(record: dict) -> bool:
    return record.get('type') == 'USER_INPUT'


def _mid_arg(record: dict) -> str | None:
    """The argument of a command typed mid-sentence (not leading: that form has the CLI's own skill block)."""
    if not _is_user_input(record) or record.get('source') != 'USER_EXPLICIT':
        return None
    content = record.get('content')
    request = _REQUEST.match(content) if isinstance(content, str) else None
    if not request or common.TOKEN.match(request.group(1).lstrip()):
        return None  # a leading whole command token has the CLI's own skill block
    return common.weak_plan_arg(request.group(1))


def _items(steps: list, limits: common.Limits) -> list[dict]:
    items = []
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get('title'), str) or 'status' not in step:
            raise common.FormatChanged('step shape')
        state = common.normalise_state(step['status'])
        text = ' '.join(step['title'].split())[:limits.max_text]
        if text and len(items) < limits.max_todos:
            items.append({'text': text, 'state': state})
    return items


def _invocations(records: list[dict]) -> list[dict]:
    """Confirmed invocations only: the CLI's own skill block, or a mid-sentence command a same-turn read confirms."""
    out = []
    pending = None  # (arg, seq) of the latest mid-sentence command still waiting for the skill read
    for seq, record in enumerate(records):
        if _is_user_input(record):
            pending = None
            mid = _mid_arg(record)
            if mid is not None:
                pending = (mid, seq)
        elif pending is not None and _reads_skill(record):
            out.append({'arg': pending[0], 'source': 'skill_read', 'seq': pending[1]})
            pending = None
        elif _ends_turn(record):
            pending = None  # the turn ended without the read: a later read is another turn's
        arg = _invocation_arg(record)
        if arg is not None:
            out.append({'arg': arg, 'source': 'user_command', 'seq': seq})
    return out


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    out = {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}
    transcript = files.get('transcript')
    if not transcript:
        return out
    try:
        records = common.tail_jsonl(transcript, [files['root']], limits,
                                    lambda recs: any(map(_has_steps, recs)) and bool(_invocations(recs)))
    except FileNotFoundError:
        return out  # a conversation /clear just created: no transcript yet
    latest, drift = None, False
    out['invocations'] = _invocations(records)
    for seq, record in enumerate(records):
        try:
            steps = _steps(record)
        except common.FormatChanged:
            latest, drift = None, True
            steps = None
        if steps is not None:
            latest, drift = steps, False
        out['plan_touch'] += _touches(record, seq)
    if drift:
        out['todo_status'] = 'format_changed'
    elif latest is not None:
        try:
            out['todos'] = _items(latest, limits)
            out['todo_status'] = 'ok' if out['todos'] else 'ok_empty'
        except common.FormatChanged:
            out['todo_status'], out['todos'] = 'format_changed', []
    return out
