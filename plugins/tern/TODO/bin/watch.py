#!/usr/bin/env python3
"""TODO watch: find the agent in a Tern pane and read its session. Blastworks.ai; MIT.

    watch.py --pane-pid N [--hint REF --hint-pid N --hint-birth B] [--cross-account on|off]
             [--board on|off] [--pane-birth B] [--reader-dir PATH] [--glitch-root PATH]

Binding contract: bin/adapters/CONTRACT.md. Linux only. Walks the pane's process
and every descendant, picks the agent by the contract's agent-choice rule, then
runs the reader as the agent's own account: directly when it is this account,
else through `sudo -n -u <owner>` against the root-owned installed reader whose
files must hash-match this plugin's copies. The sudo argv is the reader path
plus pid, birth and adapter name (no interpreter, no hint: the cross-account reader ignores it, so the argv
carries data only). On the same-account road the hint is forwarded only when --hint-pid and --hint-birth name
the agent chosen now (the host binds it to that process).
The output adds `agent` (pid, birth, owner account name of the chosen agent) and,
with --board on, `board`: a bounded lane summary of TODO.md in the pane process's
own working folder (read as this account; unreadable -> null). Prints exactly one
closed JSON object."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

try:  # POSIX only: Windows has no pwd, and the watcher must still start there to say not_supported_os
    import pwd
except ImportError:
    pwd = None  # type: ignore[assignment]

if __name__ == '__main__':
    sys.dont_write_bytecode = True  # before the first plugin import: never write into the plugin
BIN = Path(__file__).resolve().parent
ADAPTERS = BIN / 'adapters'
for _folder in (str(ADAPTERS), str(BIN)):  # Python -I ignores the script folder
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import common  # noqa: E402  (its pwd import is guarded, so Windows still starts)
import process_identity  # noqa: E402

DEFAULT_READER_DIR = '/usr/local/lib/tern-todo/reader'
READER_PYTHON = '/usr/bin/python3'
SUDO = '/usr/bin/sudo'
TIMEOUT_SECONDS = 5
STDOUT_LIMIT = 8 * 1024 * 1024
ADAPTER_NAMES = ('agy', 'claude', 'codex', 'grok', 'kimi', 'muse', 'omp', 'opencode')
REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,199}')
READER_FILES = ('reader.py', 'plan_source.py', 'plan_outline.py', 'adapters/common.py')
BIRTH = re.compile(r'linux:[0-9a-f-]{1,64}:[0-9]{1,20}')
BOARD_NAME = 'TODO.md'
BOARD_MAX_BYTES = 256 * 1024
BOARD_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_CLOEXEC', 0)


def observed_at() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def base(status: str, adapter: str | None = None, **extra) -> dict:
    obj = {'status': status, 'adapter': adapter, 'session_ref': None, 'proof': None,
           'todos': {'status': 'none', 'items': []},
           'plan': {'status': 'none', 'path': None, 'label': None, 'view': None},
           'observed_at': observed_at()}
    obj.update(extra)
    return obj


def finished(obj: dict, agent: dict | None = None, board: dict | None = None) -> dict:
    """The watcher's own output: the reader output plus its two watch-only keys."""
    out = dict(obj)
    out['agent'] = agent
    out['board'] = board
    return out


def error(code: str, adapter: str | None = None) -> dict:
    return base('error', adapter, error_code=code if code in common.ERROR_CODES else 'internal')


# --------------------------------------------------------------------------- adapters and agent choice

def load_adapters(directory: Path = ADAPTERS) -> dict:
    found = {}
    for name in ADAPTER_NAMES:
        path = directory / f'{name}.py'
        if not path.is_file():
            continue
        spec = importlib.util.spec_from_file_location(f'tern_todo_adapter_{name}', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if getattr(module, 'NAME', None) == name:
            found[name] = module
    return found


def recognise(proc: dict, adapters: dict) -> str | None:
    for name, module in adapters.items():
        try:
            if module.identify(dict(proc)) is True:
                return name
        except Exception:  # noqa: BLE001 - a broken identify recognises nothing
            continue
    return None


def choose_agent(records: list[dict], adapters: dict) -> tuple[str, list[tuple[dict, str]]]:
    """CONTRACT 'Agent choice': ('one'|'ambiguous'|'none', [(proc, adapter)])."""
    by_pid = {r['pid']: r for r in records}
    named = {r['pid']: recognise(r, adapters) for r in records}
    recognised = [r for r in records if named[r['pid']]]

    def has_recognised_ancestor(record: dict) -> bool:
        seen, parent = set(), record.get('ppid')
        while parent in by_pid and parent not in seen:
            if named[parent]:
                return True
            seen.add(parent)
            parent = by_pid[parent].get('ppid')
        return False

    top = [r for r in recognised if not has_recognised_ancestor(r)]
    if not top:
        return 'none', []
    # Inside a pane the agent is a recognised process in the terminal's foreground group (tpgid == pgrp).
    # A recognised process without that (a background job, or one with no controlling terminal) is never chosen.
    foreground = [r for r in top if r.get('tty_nr') and r.get('tpgid') == r.get('pgrp')]
    if not foreground:
        return 'none', []
    if len(foreground) == 1:
        return 'one', [(foreground[0], named[foreground[0]['pid']])]
    return 'ambiguous', [(r, named[r['pid']]) for r in foreground]


# --------------------------------------------------------------------------- agent identity

def account_name(uid: object) -> str | None:
    """The account name for a uid, or None (fail closed: unknown uid, odd name)."""
    try:
        name = pwd.getpwuid(int(str(uid))).pw_name
    except (KeyError, ValueError, OverflowError, TypeError, AttributeError):
        return None
    return name if isinstance(name, str) and common.ACCOUNT_NAME.fullmatch(name) else None


def agent_identity(proc: dict) -> dict | None:
    """{pid, birth, owner} of the chosen agent; None when its pid or birth is not well formed."""
    pid, birth = proc.get('pid'), proc.get('birth')
    if type(pid) is not int or pid <= 0 or not isinstance(birth, str) or not BIRTH.fullmatch(birth):
        return None
    return {'pid': pid, 'birth': birth, 'owner': account_name(proc.get('owner'))}


# --------------------------------------------------------------------------- TODO.md board summary
# The lane format of Tern's Markdown boards (Obsidian-Kanban style, the format cx.board reads and writes):
# a `## <lane>` heading opens a lane; each top-level list item (`- `, `* ` or `+ `, with or without a
# `[ ]`/`[x]` box) in it is one card, done or not; indented lines belong to the card above. YAML front
# matter and fenced code are skipped, and the `%% kanban:settings` block ends the board. Cards above the
# first lane heading count in one untitled lane. Only titles and counts leave this process.

_CARD = re.compile(r'^[-*+](?:\s|$)')
_FENCE = re.compile(r'^(```|~~~)')


def parse_board(text: str) -> tuple[list[dict], bool]:
    """(lanes [{title, count}], partial) from a board's Markdown text."""
    lanes: list[dict] = []
    loose = 0
    partial = False
    lines = text.split('\n')
    index = 0
    if lines and lines[0].strip() == '---':  # YAML front matter
        for end in range(1, len(lines)):
            if lines[end].strip() in ('---', '...'):
                index = end + 1
                break
    fence = None
    for line in lines[index:]:
        line = line.rstrip('\r')
        if fence is not None:
            if line.lstrip().startswith(fence):
                fence = None
            continue
        opened = _FENCE.match(line.lstrip())
        if opened and len(line) - len(line.lstrip()) < 4:
            fence = opened.group(1)
            continue
        if line.startswith('%% kanban:settings'):
            break
        if line.startswith('## ') or line == '##':
            title = ''.join(ch if ch.isprintable() else ' ' for ch in line[2:]).strip()
            if len(lanes) >= common.MAX_BOARD_LANES:
                partial = True
                break
            lanes.append({'title': title[:common.MAX_LANE_TITLE] or None, 'count': 0})
        elif _CARD.match(line):
            if lanes:
                lanes[-1]['count'] += 1
            else:
                loose += 1
    if loose:
        lanes.insert(0, {'title': None, 'count': loose})
        if len(lanes) > common.MAX_BOARD_LANES:
            lanes.pop()
            partial = True
    return lanes, partial


def board_summary(pane_pid: int, proc_root: str = '/proc') -> dict | None:
    """{path, lanes, partial} for TODO.md in the pane process's working folder, else None.

    Read as this account through /proc/<pid>/cwd (another account's pane is unreadable: None).
    The leaf is opened with O_NOFOLLOW relative to that folder, so a symlinked TODO.md is
    refused; fstat must show a regular file; at most BOARD_MAX_BYTES are read (more is partial)."""
    cwd_link = f'{proc_root}/{int(pane_pid)}/cwd'
    try:
        folder = os.readlink(cwd_link)
    except OSError:
        return None
    if not folder.startswith('/') or folder.endswith(' (deleted)') or '\n' in folder:
        return None
    path = folder.rstrip('/') + '/' + BOARD_NAME
    if len(path) > common.MAX_PATH:
        return None
    try:
        directory = os.open(cwd_link, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_CLOEXEC', 0))
    except OSError:
        return None
    try:
        try:
            fd = os.open(BOARD_NAME, BOARD_FLAGS, dir_fd=directory)
        except OSError:
            return None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            data = b''
            while len(data) <= BOARD_MAX_BYTES:
                chunk = os.read(fd, BOARD_MAX_BYTES + 1 - len(data))
                if not chunk:
                    break
                data += chunk
        except OSError:
            return None
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    cut = len(data) > BOARD_MAX_BYTES
    if cut:
        data = data[:BOARD_MAX_BYTES]
        data = data[:data.rfind(b'\n') + 1]  # never count a cut last line
    lanes, partial = parse_board(data.decode('utf-8', errors='replace'))
    return {'path': path, 'lanes': lanes, 'partial': partial or cut}


# --------------------------------------------------------------------------- running the reader

def sha256(path: Path) -> str | None:
    try:
        with open(path, 'rb') as stream:
            return hashlib.sha256(stream.read()).hexdigest()
    except OSError:
        return None


def expected_sha256(relative: str) -> str | None:
    """The hash this plugin's copy must have once installed: reader.py with the installer's shebang line."""
    if relative != 'reader.py':
        return sha256(BIN / relative)
    try:
        data = (BIN / relative).read_bytes()
    except OSError:
        return None
    if not data.startswith(b'#!') or b'\n' not in data:
        return None
    return hashlib.sha256(f'#!{READER_PYTHON} -IS\n'.encode('ascii') + data.split(b'\n', 1)[1]).hexdigest()


def installed_reader_matches(reader_dir: Path, adapter: str) -> bool:
    for relative in (*READER_FILES, f'adapters/{adapter}.py'):
        mine, theirs = expected_sha256(relative), sha256(reader_dir / relative)
        if mine is None or theirs is None or mine != theirs:
            return False
    return True


def reader_argv(proc: dict, adapter: str, hint: str | None = None) -> list[str]:
    argv = ['--pid', str(int(proc['pid'])), '--birth', proc['birth'], '--adapter', adapter]
    if hint:
        argv += ['--hint', hint]
    return argv


def _clean_env() -> dict:
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
    for key in ('HOME', 'GLITCH_ROOT'):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def run_reader(command: list[str], adapter: str, sudo: bool) -> dict:
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=TIMEOUT_SECONDS, env=_clean_env(), check=False)
    except subprocess.TimeoutExpired:
        return error('reader_timeout', adapter)
    except OSError:
        return error('reader_failed', adapter)
    stdout = done.stdout[:STDOUT_LIMIT + 1]
    if not stdout.strip():
        # sudo refused (password needed or not allowed) exits 1 with nothing on stdout;
        # its stderr is never read back to the caller.
        if sudo and done.returncode == 1:
            return base('sudo_refused', adapter)
        return error('reader_failed', adapter)
    if len(stdout) > STDOUT_LIMIT or done.returncode != 0:
        return error('bad_output', adapter)
    try:
        obj = common.validate_output(json.loads(stdout.decode('utf-8')))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return error('bad_output', adapter)
    if obj['adapter'] not in (None, adapter) or 'candidates' in obj:
        return error('bad_output', adapter)
    return obj


PANE_BIRTH = re.compile(r'linux:(?:[0-9a-f-]{1,64}:)?([0-9]{1,20})')


def pane_birth_now(pid: int) -> str | None:
    """The pane process's full birth (`linux:<boot id>:<ticks>`) now, or None when it is gone or unreadable."""
    try:
        return process_identity.process(pid)['birth']
    except (process_identity.ProcessEnded, OSError, ValueError, KeyError):
        return None


def same_pane(pid: int, wanted: str) -> bool:
    """The pane process is still the one `wanted` names: the whole birth when it has a boot id (a ticks-only
    token compares the start ticks alone). A malformed token never matches."""
    found = PANE_BIRTH.fullmatch(wanted)
    now = pane_birth_now(pid)
    if not found or now is None:
        return False
    return now == wanted if wanted.count(':') == 2 else now.rsplit(':', 1)[1] == found.group(1)


def watch(pane_pid: int, hint: str | None, cross_account: bool, reader_dir: Path,
          glitch_root: str | None, hint_agent: tuple[int, str] | None = None,
          pane_birth: str | None = None, board: bool = False) -> dict:
    """The reader output plus `agent` (the chosen agent's identity, else None) and `board`.

    With pane_birth the pane process must still be the one that birth names before the walk and again after
    the agent read; else the pane ended: no_agent. The board is read last, only while the pane still matches
    (and is checked once more after it), so a replacement process's board is never returned."""
    checked = pane_birth is not None and sys.platform.startswith('linux')
    if checked and not same_pane(pane_pid, pane_birth):
        return finished(base('no_agent'), None)
    result, proc = _watch(pane_pid, hint, cross_account, reader_dir, glitch_root, hint_agent)
    if checked and not same_pane(pane_pid, pane_birth):
        return finished(base('no_agent'), None)  # the pane ended while it was read: nothing of it is shown
    summary = None
    if board and sys.platform.startswith('linux'):
        try:
            summary = board_summary(pane_pid)
        except (OSError, ValueError):
            summary = None
        if checked and not same_pane(pane_pid, pane_birth):
            return finished(base('no_agent'), None)
    return finished(result, agent_identity(proc) if proc is not None else None, summary)


def _watch(pane_pid: int, hint: str | None, cross_account: bool, reader_dir: Path,
           glitch_root: str | None, hint_agent: tuple[int, str] | None) -> tuple[dict, dict | None]:
    refused, chosen = _choose(pane_pid)
    if chosen is None:
        return refused or error('internal'), None
    proc, adapter = chosen
    # The hint was proven for one agent process: never hand it to another one.
    if hint_agent is None or hint_agent != (proc['pid'], proc['birth']):
        hint = None
    result = _read(proc, adapter, hint, cross_account, reader_dir, glitch_root)
    if result['status'] == 'no_agent':
        return base('no_agent'), None
    return result, proc


def _choose(pane_pid: int) -> tuple[dict | None, tuple[dict, str] | None]:
    if not sys.platform.startswith('linux'):
        return base('not_supported_os'), None
    try:
        records = process_identity.descendants(pane_pid)
    except process_identity.NotSupportedOS:
        return base('not_supported_os'), None
    except process_identity.TreeLimitExceeded:
        return error('tree_too_large'), None
    except process_identity.ProcessEnded:
        return base('no_agent'), None
    adapters = load_adapters()
    verdict, chosen = choose_agent(records, adapters)
    if verdict == 'none':
        return base('no_agent'), None
    if verdict == 'ambiguous':
        candidates = [{'pid': int(p['pid']), 'adapter': name} for p, name in chosen][:common.MAX_CANDIDATES]
        return base('ambiguous', candidates=candidates), None
    return None, chosen[0]


def _read(proc: dict, adapter: str, hint: str | None, cross_account: bool, reader_dir: Path,
          glitch_root: str | None) -> dict:
    owner = str(proc['owner'])
    if owner == str(os.geteuid()):
        command = [sys.executable, '-I', str(BIN / 'reader.py'), *reader_argv(proc, adapter, hint)]
        if glitch_root:
            command += ['--glitch-root', glitch_root]
        return run_reader(command, adapter, sudo=False)
    if owner == '0':
        return error('reader_failed', adapter)  # never read a root agent
    if not cross_account:
        return base('sudo_not_enabled', adapter)
    if not installed_reader_matches(reader_dir, adapter):
        return base('reader_missing', adapter)
    try:
        name = pwd.getpwuid(int(owner)).pw_name
    except (KeyError, ValueError, OverflowError, AttributeError):
        return error('home_lookup', adapter)
    # the reader is its own executable (shebang `#!<python> -IS`): no interpreter or flags in the sudo argv
    command = [SUDO, '-n', '-u', name, str(reader_dir / 'reader.py'), *reader_argv(proc, adapter)]  # no hint: a sudo reader ignores it
    return run_reader(command, adapter, sudo=True)


def parse_args(argv: list[str]) -> dict:
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self, message):  # never echo argv back
            raise ValueError('usage')

    parser = Parser(add_help=False)
    parser.add_argument('--pane-pid', type=int, required=True)
    parser.add_argument('--hint')
    parser.add_argument('--hint-pid', type=int)
    parser.add_argument('--hint-birth')
    parser.add_argument('--pane-birth')
    parser.add_argument('--board', choices=('on', 'off'), default='off')
    parser.add_argument('--cross-account', choices=('on', 'off'), default='off')
    parser.add_argument('--reader-dir', default=DEFAULT_READER_DIR)
    parser.add_argument('--glitch-root')
    args = parser.parse_args(argv)
    if args.pane_pid <= 0 or not os.path.isabs(args.reader_dir) \
            or (args.glitch_root is not None and not os.path.isabs(args.glitch_root)):
        raise ValueError('usage')
    hint_agent = None
    if args.hint_pid is not None and args.hint_pid > 0 and args.hint_birth and BIRTH.fullmatch(args.hint_birth):
        hint_agent = (args.hint_pid, args.hint_birth)
    if args.pane_birth is not None and not PANE_BIRTH.fullmatch(args.pane_birth):
        raise ValueError('usage')
    return {'pane_pid': args.pane_pid, 'pane_birth': args.pane_birth, 'hint': args.hint if args.hint and REF.fullmatch(args.hint) else None,
            'hint_agent': hint_agent, 'board': args.board == 'on',
            'cross_account': args.cross_account == 'on', 'reader_dir': Path(args.reader_dir),
            'glitch_root': args.glitch_root}


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
        result = watch(args['pane_pid'], args['hint'], args['cross_account'], args['reader_dir'],
                       args['glitch_root'], args['hint_agent'], args['pane_birth'], args['board'])
        result = common.validate_output(result, watch=True)
    except OSError:
        result = finished(error('os_error'), board=None)
    except Exception:  # noqa: BLE001 - never exception text; a fixed code only
        result = finished(error('internal'), board=None)
    sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(',', ':')) + '\n')
    sys.stdout.flush()
    return 0


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.stderr = open(os.devnull, 'w')  # nothing but the one JSON object leaves this process
    sys.exit(main())
