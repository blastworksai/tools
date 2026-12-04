"""Claude Code adapter for TODO watch (SKILLS-360). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. Evidence (CP1, Claude Code 2.1.336, Linux):
- ~/.claude/sessions/<pid>.json names the live session: procStart equals /proc/<pid>/stat
  field 22, sessionId and cwd. /clear rewrites sessionId for the same pid.
- The claude-agent-acp bridge runs an SDK `claude` child with `--session-id=<id>` in argv.
- Transcript: ~/.claude/projects/<slug>/<sessionId>.jsonl (slug = cwd with every
  non-alphanumeric character as '-'); a session started by /clear opens with a
  `derived-from` record whose sessions[].via is "clear".
- Todos: ~/.claude/tasks/<sessionId>/<n>.json, one task per file; no folder = the
  session keeps no list (the todo tools are off by default on current models).
- Trusted plan invocations: the user-typed `/glitch-execute` command record, the
  CLI's own isMeta skill-load record that directly follows that command record, and
  `user_text`: a typed prompt holding a mid-sentence `/glitch-execute <arg>` token that the
  model then ran as a Skill call (same args) which the CLI confirmed with a tool result
  carrying commandName glitch-execute; the arg is the user's, never the model's. A
  model-issued Skill tool call with no such user text, and its skill-load record, are never trusted.
Stdlib and common only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

import common

NAME = 'claude'

_SESSION_ID = re.compile(r'[0-9A-Za-z][0-9A-Za-z_-]{7,127}')
_MAX_PROJECT_DIRS = 4096
_MAX_TASK_FILES = 1000
_TASK_FILE = re.compile(r'([0-9]{1,9})\.json')
_TOUCH_TOOLS = {'Read': 'file_path', 'Edit': 'file_path', 'MultiEdit': 'file_path', 'Write': 'file_path',
                'NotebookEdit': 'notebook_path'}
_COMMAND_TAG = re.compile(r'<(command-name|command-message|command-args)>(.*?)</\1>', re.DOTALL)
_SKILL_BASE = 'Base directory for this skill: '
_SKILL_ARGS = re.compile(r'\nARGUMENTS: ([^\n]*)\s*\Z')
_TEXT_TOKEN = re.compile(r'(?:^|(?<=\s))/glitch-execute(?=\s)')
_SESSION_RECORD_BYTES = 64 * 1024


def _unknown(status: str = 'session_unknown', ref: str | None = None, cwd: str | None = None) -> dict:
    return {'status': status, 'ref': ref, 'proof': None, 'cwd': cwd, 'files': {}}


def identify(proc: dict) -> bool:
    """`claude` by comm or by argv[0] basename (the TUI and the claude-agent-acp SDK child)."""
    argv = proc.get('argv') or []
    first = argv[0] if argv and isinstance(argv[0], str) else ''
    return proc.get('comm') == 'claude' or os.path.basename(first) == 'claude'


def _argv_session_id(argv: list) -> str | None:
    for index, word in enumerate(argv):
        if not isinstance(word, str):
            continue
        if word.startswith('--session-id='):
            value = word[len('--session-id='):]
        elif word == '--session-id' and index + 1 < len(argv) and isinstance(argv[index + 1], str):
            value = argv[index + 1]
        else:
            continue
        return value if _SESSION_ID.fullmatch(value) else None
    return None


def _read_small_json(path: Path, roots: list[Path], limit: int) -> object:
    fd = common.open_regular(path, roots)
    try:
        data = os.read(fd, limit + 1)
    finally:
        os.close(fd)
    if len(data) > limit:
        raise ValueError('record too large')
    return json.loads(data.decode('utf-8'))


def _slug(cwd: str) -> str:
    return re.sub(r'[^A-Za-z0-9]', '-', cwd)


def _find_transcript(projects: Path, session_id: str, cwd: str | None) -> Path | None:
    name = session_id + '.jsonl'
    if cwd:
        candidate = projects / _slug(cwd) / name
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    try:
        with common.scan_folder(projects, [projects]) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAX_PROJECT_DIRS:
                    return None
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                candidate = projects / entry.name / name
                if candidate.is_file() and not candidate.is_symlink():
                    return candidate
    except (OSError, ValueError):
        return None
    return None


def locate(proc: dict, view, hint: str | None) -> dict:
    """The session this exact pid + start time runs, from Claude Code's own pid record."""
    home = view.home(proc['owner'])
    root = home / '.claude'
    session_id = cwd = None
    record_path = root / 'sessions' / f'{int(proc["pid"])}.json'
    try:
        record = _read_small_json(record_path, [root], _SESSION_RECORD_BYTES)
    except FileNotFoundError:
        record = None
    except (OSError, ValueError):
        return _unknown()
    if record is not None:
        if not isinstance(record, dict):
            return _unknown()
        start = record.get('procStart')
        if isinstance(start, bool) or not isinstance(start, (str, int)) or str(start) != str(proc['start_ticks']) \
                or record.get('pid') not in (None, proc['pid']):
            return _unknown()  # a reused pid or a stale record: never another process's session
        session_id = record.get('sessionId')
        cwd = record.get('cwd') if isinstance(record.get('cwd'), str) else None
        if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
            return _unknown()
    else:
        session_id = _argv_session_id(proc.get('argv') or [])
        if session_id is None:
            return _unknown()
    files = {'root': str(root), 'tasks': str(root / 'tasks' / session_id)}
    transcript = _find_transcript(root / 'projects', session_id, cwd)
    if transcript is not None:
        files['transcript'] = str(transcript)
    return {'status': 'ok', 'ref': session_id, 'proof': 'exact', 'cwd': cwd, 'files': files}


# --------------------------------------------------------------------------- read

def _read_tasks(folder: Path, root: Path, limits: common.Limits) -> tuple[str, list[dict]]:
    numbered = []
    try:
        with common.scan_folder(folder, [root]) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAX_TASK_FILES:
                    break
                match = _TASK_FILE.fullmatch(entry.name)
                if match:
                    numbered.append((int(match.group(1)), entry.name))
    except FileNotFoundError:
        return 'none', []
    except (OSError, ValueError) as error:
        raise common.FormatChanged('unreadable task folder') from error
    numbered.sort()
    items = []
    for number, name in numbered:
        if len(items) >= limits.max_todos:
            break
        try:
            task = _read_small_json(folder / name, [root], 256 * 1024)
        except FileNotFoundError:
            continue  # deleted between the listing and the read
        except (OSError, ValueError) as error:
            raise common.FormatChanged('unreadable task file') from error
        if not isinstance(task, dict) or not isinstance(task.get('subject'), str) or 'status' not in task \
                or str(task.get('id', number)) != str(number):
            raise common.FormatChanged('task file shape')
        state = common.normalise_state(task['status'])
        text = ' '.join(task['subject'].split())[:limits.max_text]
        if text:
            items.append({'text': text, 'state': state})
    return ('ok' if items else 'ok_empty'), items


def _user_text(record: dict) -> str | None:
    """A user record's own typed text: string content or text-only blocks; never tool results."""
    message = record.get('message')
    if not isinstance(message, dict):
        return None
    content = message.get('content')
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(isinstance(b, dict) and b.get('type') == 'text'
                                                      and isinstance(b.get('text'), str) for b in content):
        return '\n'.join(b['text'] for b in content)
    return None


def _command_arg(text: str) -> tuple[bool, str | None]:
    """(is a /glitch-execute command record, its plan argument or None)."""
    tags = {}
    for match in _COMMAND_TAG.finditer(text):
        tags.setdefault(match.group(1), match.group(2))
    if tags.get('command-name', '').strip() != '/glitch-execute':
        return False, None
    if _COMMAND_TAG.sub('', text).strip():
        return False, None  # more than the CLI's own command tags
    return True, common.extract_plan_arg('/glitch-execute ' + tags.get('command-args', ''))


def _skill_load_arg(text: str) -> str | None:
    if not text.startswith(_SKILL_BASE):
        return None
    first_line = text.split('\n', 1)[0]
    if not first_line.rstrip('/').endswith('/glitch-execute'):
        return None
    match = _SKILL_ARGS.search(text)
    return common.extract_plan_arg('/glitch-execute ' + match.group(1)) if match else None


def _is_boundary(record: dict) -> bool:
    if record.get('type') != 'derived-from':
        return False
    sessions = record.get('sessions')
    return isinstance(sessions, list) and any(isinstance(s, dict) and s.get('via') == 'clear' for s in sessions)


_TRAIL = '.,;:!?)"\''


def _strip_trail(arg: str) -> str | None:
    """Sentence punctuation after a plan argument is not part of it (only trailing characters)."""
    arg = arg.rstrip(_TRAIL)
    return arg or None


def _typed_text(record: dict) -> str | None:
    """The text blocks of a typed prompt; images and other non-text blocks are ignored."""
    message = record.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(b['text'] for b in content if isinstance(b, dict) and b.get('type') == 'text'
                         and isinstance(b.get('text'), str))
    return None


def _text_arg(text: str) -> str | None:
    """The argument of the last `/glitch-execute` token (a whole token, never inside a word or path)."""
    last = None
    for match in _TEXT_TOKEN.finditer(text):
        last = match
    arg = common.extract_plan_arg(text[last.start():]) if last else None
    return _strip_trail(arg) if arg else None


def _result_ids(record: dict) -> list[str]:
    toolresult = record.get('toolUseResult')
    if not isinstance(toolresult, dict) or toolresult.get('commandName') != 'glitch-execute':
        return []
    message = record.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [tool_id for tool_id, failed in _tool_results(record) if not failed]


def _tool_results(record: dict) -> list[tuple[str, bool]]:
    """(tool_use id, failed) of every tool_result block of a user record; is_error must be exactly true to fail."""
    message = record.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [(b['tool_use_id'], b.get('is_error') is True) for b in content if isinstance(b, dict)
            and b.get('type') == 'tool_result' and isinstance(b.get('tool_use_id'), str)]


def _scan(records: list[dict]) -> tuple[list[dict], bool, list[dict]]:
    boundary = -1
    for seq, record in enumerate(records):
        if _is_boundary(record):
            boundary = seq
    invocations, touches = [], []
    commands: dict[str, str | None] = {}  # uuid of a trusted command record -> its argument
    typed: str | None = None  # the user's mid-text argument of the latest prompt
    skill_calls: dict[str, tuple[str, int]] = {}  # tool_use id of a matching model Skill call -> (the user's argument, the call's seq)
    read_calls: dict[str, str] = {}  # tool_use id of a touch tool call -> its absolute path
    for seq, record in enumerate(records):
        if seq <= boundary or record.get('isSidechain') is True:
            continue
        kind = record.get('type')
        if kind == 'user':
            for tool_id, failed in _tool_results(record):
                path = read_calls.pop(tool_id, None)
                if path is not None and not failed:
                    touches.append({'path': path, 'seq': seq})  # dated by the result that proves it succeeded
        if kind == 'user' and not record.get('isCompactSummary') and 'toolUseResult' not in record \
                and 'sourceToolUseID' not in record:
            if not record.get('isMeta'):
                prompt_text = _typed_text(record)
                typed, skill_calls = (_text_arg(prompt_text) if prompt_text is not None else None), {}
                text = _user_text(record)
                if text is None:
                    continue
                is_command, arg = _command_arg(text)
                if is_command:
                    if isinstance(record.get('uuid'), str):
                        commands[record['uuid']] = arg
                    if arg is not None:
                        invocations.append({'arg': arg, 'source': 'user_command', 'seq': seq})
            elif record.get('parentUuid') in commands:
                text = _user_text(record)
                if text is None:
                    continue
                arg = _skill_load_arg(text)
                # The skill-load record that follows the typed command; counted once.
                if arg is not None and arg != commands[record['parentUuid']]:
                    invocations.append({'arg': arg, 'source': 'skill_load', 'seq': seq})
        elif kind == 'user' and typed is not None and not record.get('isMeta'):
            for tool_id in _result_ids(record):
                if tool_id in skill_calls:
                    # Dated by the Skill CALL: a plan read sent in the same message counts as after it, whatever
                    # order the results land in. The result still has to be the skill's own.
                    arg, call_seq = skill_calls.pop(tool_id)
                    invocations.append({'arg': arg, 'source': 'user_text', 'seq': call_seq})
        elif kind == 'assistant':
            message = record.get('message')
            content = message.get('content') if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict) or block.get('type') != 'tool_use':
                    continue
                skill_input = block.get('input')
                if typed is not None and block.get('name') == 'Skill' and isinstance(skill_input, dict) \
                        and skill_input.get('skill') == 'glitch-execute' and isinstance(block.get('id'), str) \
                        and isinstance(skill_input.get('args'), str) and skill_input['args'].strip() == typed.strip():  # the Skill's own args exactly; only the prompt side is trimmed
                    skill_calls[block['id']] = (typed, seq)
                field = _TOUCH_TOOLS.get(block.get('name'))
                tool_input = block.get('input')
                if field and isinstance(tool_input, dict) and isinstance(tool_input.get(field), str):
                    path = tool_input[field]
                    if os.path.isabs(path) and len(path) <= 4096 and isinstance(block.get('id'), str):
                        read_calls[block['id']] = path
    return invocations, boundary >= 0, touches


def read(session: dict, view, limits: common.Limits) -> dict:
    files = session.get('files') or {}
    root = Path(files['root'])
    out = {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}
    try:
        out['todo_status'], out['todos'] = _read_tasks(Path(files['tasks']), root, limits)
    except common.FormatChanged:
        out['todo_status'], out['todos'] = 'format_changed', []
    transcript = files.get('transcript')
    if transcript:
        records = common.tail_jsonl(transcript, [root], limits,
                                    lambda recs: any(_is_boundary(r) for r in recs) or bool(_scan(recs)[0]))
        out['invocations'], out['boundary_seen'], out['plan_touch'] = _scan(records)
    return out
