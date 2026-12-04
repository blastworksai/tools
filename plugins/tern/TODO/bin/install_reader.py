#!/usr/bin/env python3
"""Install the TODO watch reader for the cross-account road. Blastworks.ai; MIT.

    sudo python3 -I -S <root-owned copy of this file> --source <TODO>/bin [--prefix DIR] [--python PATH]

Self-contained on purpose: stdlib only, imports no module of the plugin, and never imports
or runs the files it copies. It copies their bytes to a root-owned folder and prints the
sha256 of each, plus the one sudoers line for an administrator to add. It never edits
sudoers. The line names the installed reader.py alone, with no arguments, so it is valid on
classic sudo and on sudo-rs (which refuses a wildcard in command arguments).

Run it from a root-owned clone of the release (see docs/RUNBOOK.md), never from a folder the
viewer can write. It refuses to run unless it is root, and unless its own file, the --source
folder, every file it copies and every folder above them up to "/" are real (no link), owned by
root, not group or other writable (mode bits only) and carry no POSIX ACL. It copies only a fixed
list of files, never "every .py"."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import sys

DEFAULT_PREFIX = '/usr/local/lib/tern-todo/reader'
DEFAULT_PYTHON = '/usr/bin/python3'
FIXED = ('reader.py', 'plan_source.py', 'plan_outline.py', 'adapters/common.py')
ADAPTERS = ('agy', 'claude', 'codex', 'grok', 'kimi', 'muse', 'omp', 'opencode')  # the known adapters; a new one is added here
ACL_ATTRIBUTES = ('system.posix_acl_access', 'system.posix_acl_default')
MAX_FILE = 1024 * 1024
USAGE = 'usage: install_reader.py --source <TODO>/bin [--prefix DIR] [--python PATH]'
HELP = """\
Add this one line with visudo (for example: visudo -f /etc/sudoers.d/tern-todo-reader):

  {line}

<viewer>          the account that runs Tern (the one watching the panes).
<agent-accounts>  a comma-separated list of the accounts the agents run as, never root.
The line allows only this one root-owned reader file and no other command. The file is mode 0755 and
starts with a "#!" line that names the fixed interpreter with -IS, so it runs isolated. This works on classic
sudo and on sudo-rs. The reader parses its own arguments, takes only a pid, a birth and an adapter name, and
ignores a hint or a Glitch root handed to it by a sudo caller, and refuses root.
Check the sha256 values above against the plugin files you reviewed.
Run this installer again after every TODO update: Tern shows "reader_missing" while the
installed files differ from the plugin's own copies.
"""


class Refused(ValueError):
    """A fixed refusal; the message is safe to print."""


def _has_acl(path: str) -> bool:
    lister = getattr(os, 'listxattr', None)
    if lister is None:
        return False
    try:
        names = lister(path, follow_symlinks=False)
    except OSError:
        return False  # no extended attributes on this file system: no ACL either
    return any(name in ACL_ATTRIBUTES for name in names)


def _trusted(path: str, want_dir: bool) -> bool:
    """One path component: not a link, the right kind, owned by root, no group/other write bit, no ACL."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    kind_ok = stat.S_ISDIR(info.st_mode) if want_dir else stat.S_ISREG(info.st_mode)
    return kind_ok and info.st_uid == 0 and not info.st_mode & 0o022 and not _has_acl(path)


def chain_is_trusted(path: str, want_dir: bool) -> bool:
    """path itself and every folder above it up to "/" are trusted (see _trusted)."""
    path = os.path.abspath(path)
    if not _trusted(path, want_dir):
        return False
    folder = os.path.dirname(path)
    while True:
        if not _trusted(folder, True):
            return False
        parent = os.path.dirname(folder)
        if parent == folder:
            return True
        folder = parent


def location_is_safe(path: str) -> bool:
    """The installer's own file and every folder above it."""
    return chain_is_trusted(path, False)


def sudoers_line(prefix: str, python: str | None = None) -> str:
    """The exact reader path, with no argument after it.

    sudo-rs refuses a wildcard in command arguments, and on classic sudo a `*` spans spaces, so an
    argument pattern was never narrower than "any arguments". The reader's own parser is the boundary:
    it takes only a pid, a birth and an adapter name, ignores a sudo caller's hint or Glitch root, and
    refuses root. The interpreter and its `-I -S` live in the installed file's shebang. `python` is
    accepted for callers that pass the recorded interpreter and does not change the line."""
    return f'<viewer> ALL=(<agent-accounts>) NOPASSWD: {prefix}/reader.py'


def with_shebang(data: bytes, python: str) -> bytes:
    """reader.py's bytes with the first line replaced by `#!<python> -IS`. The host applies the same
    transform to its own copy before comparing hashes (watch.installed_reader_matches)."""
    if not data.startswith(b'#!') or b'\n' not in data:
        raise Refused('reader.py must start with a #! line')
    return f'#!{python} -IS\n'.encode('ascii') + data.split(b'\n', 1)[1]


def check_arguments(prefix: str, python: str) -> None:
    for value in (prefix, python):
        if not os.path.isabs(value) or any(c.isspace() or c in '*?[]\\,:=#' for c in value) or '..' in value.split('/'):
            raise Refused('use an absolute prefix and interpreter path without spaces or special characters')


def _read_source(folder: str, relative: str) -> bytes:
    path = os.path.join(folder, relative)
    if not chain_is_trusted(path, False):
        raise Refused(f'{relative} (or a folder above it) is not owned by root, or can be changed by others')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
                 | getattr(os, 'O_CLOEXEC', 0))
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise Refused(f'{relative} is not a root-owned regular file that only root can write')
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise Refused(f'{relative} is larger than {MAX_FILE} bytes')
    return data


def sources(folder: str) -> list[str]:
    """The files to copy, relative to the plugin's bin folder: a FIXED list, nothing found by listing."""
    if not chain_is_trusted(folder, True):
        raise Refused('--source and every folder above it must be root-owned and not writable by others')
    return [*FIXED, *(f'adapters/{name}.py' for name in ADAPTERS)]


def _root_dir(path: str) -> None:
    """Make (or accept) one root-owned 0755 folder; refuse a link or a foreign owner."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        os.mkdir(path, 0o755)
        os.chown(path, 0, 0)
        os.chmod(path, 0o755)
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise Refused(f'{path} must be a real folder')
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise Refused(f'{path} must be owned by root and not group or other writable')


def _write_atomic(target: str, data: bytes, mode: int = 0o644) -> None:
    temporary = os.path.join(os.path.dirname(target), f'.{os.path.basename(target)}.{os.getpid()}.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), mode)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(temporary, 0, 0)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def install(source: str, prefix: str, python: str) -> dict:
    if os.geteuid() != 0:
        raise Refused('install_reader must run as root (sudo)')
    if not location_is_safe(__file__):
        raise Refused('run this installer from a copy that root owns, in folders only root can write')
    check_arguments(prefix, python)
    files = {relative: _read_source(source, relative) for relative in sources(source)}  # bytes only
    parents = []
    folder = os.path.dirname(prefix)
    while folder and folder != os.path.dirname(folder):
        parents.append(folder)
        folder = os.path.dirname(folder)
    for ancestor in reversed(parents):
        if os.path.lexists(ancestor):
            _root_dir(ancestor)
    for directory in (*(p for p in reversed(parents) if not os.path.lexists(p)), prefix, prefix + '/adapters'):
        _root_dir(directory)
    hashes = {}
    files['reader.py'] = with_shebang(files['reader.py'], python)
    for relative, data in files.items():
        _write_atomic(os.path.join(prefix, relative), data, 0o755 if relative == 'reader.py' else 0o644)
        hashes[relative] = hashlib.sha256(data).hexdigest()
    for folder in (prefix, prefix + '/adapters'):  # a removed adapter must not linger
        for name in os.listdir(folder):
            relative = name if folder == prefix else 'adapters/' + name
            path = os.path.join(folder, name)
            if name.endswith('.py') and relative not in hashes and stat.S_ISREG(os.lstat(path).st_mode):
                os.unlink(path)
    removed = []
    leftover = os.path.join(prefix, 'trusted_roots.json')  # a preview build wrote it; no reader reads it now
    if os.path.lexists(leftover) and not stat.S_ISDIR(os.lstat(leftover).st_mode):
        os.unlink(leftover)
        removed.append('trusted_roots.json')
    manifest = json.dumps({'files': hashes}, indent=2, sort_keys=True) + '\n'
    _write_atomic(os.path.join(prefix, 'hashes.json'), manifest.encode('utf-8'))
    return {'ok': True, 'prefix': prefix, 'files': hashes, 'removed': removed, 'sudoers_line': sudoers_line(prefix)}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    options = {'--source': None, '--prefix': DEFAULT_PREFIX, '--python': DEFAULT_PYTHON}
    try:
        if len(argv) % 2:
            raise Refused(USAGE)
        seen = set()
        for flag, value in zip(argv[::2], argv[1::2]):
            if flag not in options or flag in seen:
                raise Refused(USAGE)
            else:
                seen.add(flag)
                options[flag] = value
        if not options['--source'] or not os.path.isabs(options['--source']):
            raise Refused('--source <absolute path of the TODO bin folder> is required')
        result = install(options['--source'], options['--prefix'], options['--python'])
    except (Refused, OSError) as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=True))
        return 1
    print(json.dumps(result, ensure_ascii=True, indent=2))
    print(HELP.format(line=result['sudoers_line']))
    return 0


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.exit(main())
