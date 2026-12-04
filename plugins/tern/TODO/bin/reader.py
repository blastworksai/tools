#!/usr/bin/env python3
"""TODO watch reader: one agent session, read as that agent's own account. Blastworks.ai; MIT.

    reader.py --pid N --birth B --adapter NAME [--hint REF] [--glitch-root PATH]

Binding contract: bin/adapters/CONTRACT.md. Linux only; stdlib only. Runs as the
agent's owner (directly as `python3 -I -S reader.py`, or through `sudo -n -u <owner>` running the
root-owned installed copy as its own executable: the installer rewrites line 1 to
`#!<python> -IS`). It prints exactly one closed JSON object and nothing else: fixed
vocabulary, todo text, the plan path and the plan view. Never argv, file text,
stderr or exception text. Exit 0 whenever it printed valid JSON.

Cross-account (SUDO_UID differs, or the installed copy): --hint and --glitch-root are ignored (CONTRACT.md).

Module set: this file, plan_source.py, plan_outline.py, adapters/common.py and
adapters/<name>.py. It never imports process_identity, watch or todo."""
from __future__ import annotations

import os
import re
import stat
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ADAPTERS = os.path.join(HERE, 'adapters')
ADAPTER_NAME = re.compile(r'[a-z]{1,20}')
REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,199}')
BIRTH = re.compile(r'linux:[0-9a-f-]{1,64}:[0-9]{1,20}')
ERROR_CODES = ('tree_too_large', 'process_ended', 'reader_failed', 'reader_timeout', 'bad_output',
               'home_lookup', 'os_error', 'internal')  # mirrors common.ERROR_CODES (checked by tests)
MODULES = ('reader.py', 'plan_source.py', 'plan_outline.py', os.path.join('adapters', 'common.py'))


def observed_at() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def base(status: str, adapter: str | None = None, **extra) -> dict:
    obj = {'status': status, 'adapter': adapter, 'session_ref': None, 'proof': None,
           'todos': {'status': 'none', 'items': []},
           'plan': {'status': 'none', 'path': None, 'label': None, 'view': None},
           'observed_at': observed_at()}
    obj.update(extra)
    return obj


def error(code: str, adapter: str | None = None) -> dict:
    return base('error', adapter, error_code=code if code in ERROR_CODES else 'internal')


class Refused(Exception):
    """A fixed outcome: carries the closed output object to print."""

    def __init__(self, obj: dict):
        super().__init__('refused')
        self.obj = obj


# --------------------------------------------------------------------------- install safety

def is_installed() -> bool:
    """The plugin's own bin folder holds todo.py; an installed reader folder does not."""
    return not os.path.exists(os.path.join(HERE, 'todo.py'))


def _root_owned_not_writable(path: str, want_dir: bool) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    kind_ok = stat.S_ISDIR(info.st_mode) if want_dir else stat.S_ISREG(info.st_mode)
    return kind_ok and info.st_uid == 0 and not info.st_mode & 0o022


def check_install(adapter: str) -> bool:
    """Installed copy: the folder, every parent and every module are root-owned, not group/other writable."""
    if not is_installed():
        return True
    folder = HERE
    while True:
        if not _root_owned_not_writable(folder, True):
            return False
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    if not _root_owned_not_writable(ADAPTERS, True):
        return False
    names = (*MODULES, os.path.join('adapters', adapter + '.py'))
    return all(_root_owned_not_writable(os.path.join(HERE, name), False) for name in names)


# --------------------------------------------------------------------------- own /proc read

def _stat_fields(pid: int) -> dict:
    with open(f'/proc/{pid}/stat', 'r', encoding='utf-8', errors='replace') as stream:
        text = stream.read(4096)
    left, right = text.find('('), text.rfind(')')
    rest = text[right + 2:].split()
    if left < 0 or right < left or len(rest) < 20:
        raise ValueError('stat')
    return {'comm': text[left + 1:right], 'state': rest[0], 'ppid': int(rest[1]), 'pgrp': int(rest[2]),
            'tty_nr': int(rest[4]), 'tpgid': int(rest[5]), 'start_ticks': int(rest[19])}


def _boot_id() -> str:
    with open('/proc/sys/kernel/random/boot_id', 'r', encoding='ascii') as stream:
        return stream.read(64).strip()


def live_process(pid: int, birth: str) -> dict:
    """The process record for pid when it is still the birth named; else Refused(process_ended)."""
    try:
        fields = _stat_fields(pid)
        owner = os.stat(f'/proc/{pid}').st_uid
        boot = _boot_id()
        with open(f'/proc/{pid}/cmdline', 'rb') as stream:
            raw = stream.read(64 * 1024)
        after = _stat_fields(pid)
    except (OSError, ValueError):
        raise Refused(error('process_ended')) from None
    if fields['state'] == 'Z' or after['start_ticks'] != fields['start_ticks'] \
            or f'linux:{boot}:{fields["start_ticks"]}' != birth:
        raise Refused(error('process_ended'))
    if owner != os.geteuid():
        raise Refused(error('reader_failed'))  # only the agent's own account reads its session
    argv = [os.fsdecode(part) for part in raw.split(b'\0')]
    while argv and argv[-1] == '':
        argv.pop()
    return {'pid': pid, 'ppid': fields['ppid'], 'owner': str(owner), 'birth': birth, 'comm': fields['comm'],
            'argv': argv, 'start_ticks': fields['start_ticks'], 'pgrp': after['pgrp'],
            'tpgid': after['tpgid'], 'tty_nr': after['tty_nr']}


def has_foreground_terminal(proc: dict) -> bool:
    """Confirm terminal I/O as the agent owner. A stdio client can pass its foreground group to a piped child."""
    tty = proc['tty_nr'] & 0xFFFFFFFF  # /proc prints the device number as a signed int
    if not tty or proc['pgrp'] != proc['tpgid']:
        return False
    for fd in (0, 1):
        try:
            info = os.stat(f'/proc/{proc["pid"]}/fd/{fd}')
        except OSError:
            continue
        if stat.S_ISCHR(info.st_mode) and info.st_rdev in (tty, os.makedev(5, 0)):  # /dev/tty is an alias
            return True
    return False


# --------------------------------------------------------------------------- plan

def is_cross_account() -> bool:
    """True when this process runs as a different account than the one that asked for it.

    sudo sets SUDO_UID (its own value; the caller cannot choose it) to the invoking uid. The
    installed copy exists only for the sudo road, so it counts as cross-account too. The
    caller of such a run controls every argument, so the arguments never widen what is read."""
    raw = os.environ.get('SUDO_UID', '')
    if raw.isdigit() and int(raw) != os.geteuid():
        return True
    return is_installed()


def _is_root(plan_source, candidate: str) -> bool:
    try:
        plan_source.verify_literal_root(candidate)
        return True
    except (OSError, ValueError):
        return False


def _operand_ok(typed) -> bool:
    """The lexical checks of the resolver (plan_source.resolve_literal_plan), with nothing opened."""
    from pathlib import PurePosixPath
    if not isinstance(typed, str) or not typed.strip() or len(typed) > 4096 or any(ord(c) < 32 for c in typed):
        return False
    requested = PurePosixPath(typed)
    return requested.suffix.lower() == '.md' and '..' not in requested.parts


def plan_section(invocations: list, touches: list, cwd: str | None, glitch_root: str | None,
                 restrict: bool = False) -> dict:
    """The plan of the latest trusted invocation, found and read by literal path only: nothing is
    resolved, every component is opened without following a link, and any link refuses the read.

    restrict (cross-account): glitch_root is ignored and the plan must lie in the plans folder of the
    agent's own working folder or one of its ancestors.

    Across accounts the path is shown as typed (status unconfirmed, nothing opened) for a skill_read
    invocation (the model read the skill, the prompt alone names the plan) and for a relative operand of
    a session that records no folder. The operand must pass the resolver's lexical checks, else status none."""
    import common
    import plan_outline
    import plan_source
    from pathlib import Path
    none = {'status': 'none', 'path': None, 'label': None, 'view': None}
    if not invocations:
        return none
    latest = invocations[-1]
    typed = latest['arg']
    if restrict and (latest.get('source') == 'skill_read' or (not cwd and isinstance(typed, str)
                                                              and not typed.startswith('/'))):
        if not _operand_ok(typed):
            return none
        return {'status': 'unconfirmed', 'path': typed, 'label': 'Requested in the prompt', 'view': None}
    unresolved = {'status': 'unresolved', 'path': None, 'label': None, 'view': None}
    try:
        candidates = plan_source.literal_roots(cwd, glitch_root, restrict)
        root = next((candidate for candidate in candidates if _is_root(plan_source, candidate)), None)
        if root is None:
            return unresolved
        area_parts, path_parts = plan_source.resolve_literal_plan(root, latest['arg'])
    except (OSError, ValueError, RuntimeError):
        return unresolved
    area, path_text = Path('/' + '/'.join(area_parts)), '/' + '/'.join(path_parts)
    path = Path(path_text)
    try:
        view = {'kind': 'checkpoints', 'plan': plan_source.read_plan(path, beneath=area)}
    except (plan_source.LegacyPlan, plan_source.InvalidCheckpointBlock):
        try:
            view = {'kind': 'outline', **plan_outline.outline(path, beneath=area)}
        except (OSError, ValueError, UnicodeDecodeError):
            return {'status': 'unreadable', 'path': path_text, 'label': None, 'view': None}
    except (OSError, ValueError, UnicodeDecodeError):
        return {'status': 'unreadable', 'path': path_text, 'label': None, 'view': None}
    executing = False
    for touch in touches:
        if touch['seq'] <= latest['seq']:
            continue
        touched = touch['path']
        if not touched.startswith('/'):
            joined = common.safe_join(cwd, touched) if cwd else None
            if joined is None:
                continue  # no folder, a URL or a `..` segment: not a touch of this plan
            touched = joined
        try:
            if '/' + '/'.join(plan_source.literal_parts(touched)) == path_text:
                executing = True
                break
        except (OSError, ValueError):
            continue
    return {'status': 'ok', 'path': path_text, 'label': 'Executing' if executing else 'Last requested plan',
            'view': view}


# --------------------------------------------------------------------------- flow

def parse_args(argv: list[str]) -> dict:
    allowed = {'--pid', '--birth', '--adapter', '--hint', '--glitch-root'}
    out: dict[str, str] = {}
    if len(argv) % 2:
        raise Refused(error('reader_failed'))
    for flag, value in zip(argv[::2], argv[1::2]):
        if flag not in allowed or flag in out:
            raise Refused(error('reader_failed'))
        out[flag] = value
    if not {'--pid', '--birth', '--adapter'} <= set(out) or not out['--pid'].isdigit() \
            or not BIRTH.fullmatch(out['--birth']) or not ADAPTER_NAME.fullmatch(out['--adapter']):
        raise Refused(error('reader_failed'))
    hint = out.get('--hint')
    root = out.get('--glitch-root')
    return {'pid': int(out['--pid']), 'birth': out['--birth'], 'adapter': out['--adapter'],
            'hint': hint if hint and REF.fullmatch(hint) else None,
            'glitch_root': root if root and os.path.isabs(root) else None}


def run(argv: list[str]) -> dict:
    if not sys.platform.startswith('linux'):
        return base('not_supported_os')
    if os.geteuid() == 0:
        return error('reader_failed')  # never as root
    args = parse_args(argv)
    cross = is_cross_account()
    if cross:
        args['hint'] = None  # a sudo caller cannot name a session; only the process's own evidence counts
        args['glitch_root'] = None
    name = args['adapter']
    if not os.path.isfile(os.path.join(ADAPTERS, name + '.py')):
        return base('reader_missing')
    if not check_install(name):
        return base('reader_missing', name)
    for folder in (ADAPTERS, HERE):
        if folder not in sys.path:
            sys.path.insert(0, folder)
    import importlib
    import common
    adapter = importlib.import_module(name)
    if getattr(adapter, 'NAME', None) != name:
        return error('internal', name)

    proc = live_process(args['pid'], args['birth'])
    if not adapter.identify(dict(proc)) or not has_foreground_terminal(proc):
        return base('no_agent', name)
    view = common.ProcView()
    try:
        located = adapter.locate(dict(proc), view, args['hint'])
    except ValueError:
        return error('home_lookup', name)
    status = located.get('status')
    ref = located.get('ref') if isinstance(located.get('ref'), str) and REF.fullmatch(located['ref']) else None
    if status in ('session_unknown', 'ambiguous'):
        result = base(status, name)
    elif status == 'no_session_yet':
        result = base('ok', name, session_ref=ref)
    elif status == 'ok' and ref is not None:
        limits = common.Limits()
        session = adapter.read(dict(located), view, limits)
        cwd = located.get('cwd')
        todo_status = session['todo_status']
        todos = {'status': todo_status, 'items': [{'text': t['text'], 'state': t['state']} for t in session['todos']]}
        plan = plan_section(session['invocations'], session['plan_touch'], cwd, args['glitch_root'],
                            restrict=cross)
        top = 'format_changed' if todo_status == 'format_changed' else \
            'ok_empty' if todo_status == 'ok_empty' and plan['status'] != 'ok' else 'ok'
        result = base(top, name, session_ref=ref, proof=located.get('proof'), todos=todos, plan=plan)
    else:
        return error('bad_output', name)
    if not has_foreground_terminal(live_process(args['pid'], args['birth'])):
        return base('no_agent', name)
    try:
        return common.validate_output(result)
    except ValueError:
        return error('bad_output', name)


def main(argv: list[str] | None = None) -> int:
    import json
    argv = sys.argv[1:] if argv is None else argv
    try:
        result = run(argv)
    except Refused as refused:
        result = refused.obj
    except OSError:
        result = error('os_error')
    except Exception:  # noqa: BLE001 - never exception text; a fixed code only
        result = error('internal')
    sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(',', ':')) + '\n')
    sys.stdout.flush()
    return 0


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.stderr = open(os.devnull, 'w')  # nothing but the one JSON object leaves this process
    sys.exit(main())
