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
- plan_touch: tool calls whose args name a file in AbsolutePath / TargetFile (agy's file
  tools; no such call in the CP1 capture, so unproven on a real read/edit).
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
_TOUCH_KEYS = ('AbsolutePath', 'TargetFile')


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


def _touches(record: dict, seq: int) -> list[dict]:
    if record.get('type') != 'PLANNER_RESPONSE':
        return []
    calls = record.get('tool_calls')
    out = []
    for call in calls if isinstance(calls, list) else []:
        args = call.get('args') if isinstance(call, dict) else None
        for key in _TOUCH_KEYS if isinstance(args, dict) else ():
            path = args.get(key)
            if isinstance(path, str) and os.path.isabs(path) and len(path) <= 4096:
                out.append({'path': path, 'seq': seq})
    return out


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


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    out = {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}
    transcript = files.get('transcript')
    if not transcript:
        return out
    try:
        records = common.tail_jsonl(transcript, [files['root']], limits,
                                    lambda recs: any(map(_has_steps, recs))
                                    and any(_invocation_arg(r) is not None for r in recs))
    except FileNotFoundError:
        return out  # a conversation /clear just created: no transcript yet
    latest, drift = None, False
    for seq, record in enumerate(records):
        try:
            steps = _steps(record)
        except common.FormatChanged:
            latest, drift = None, True
            steps = None
        if steps is not None:
            latest, drift = steps, False
        arg = _invocation_arg(record)
        if arg is not None:
            out['invocations'].append({'arg': arg, 'source': 'user_command', 'seq': seq})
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
