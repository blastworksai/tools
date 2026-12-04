#!/usr/bin/env python3
"""Read explicit interactive-plan checkpoints locally or over SSH. Blastworks.ai; MIT."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
from collections.abc import Iterator
from itertools import islice
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import uuid

# Python -I ignores the script folder, so the adjacent installed plan_source
# module is added explicitly. The SSH reader arrives on stdin with plan_source
# already registered (see _ssh_reader_bytes), so it has no __file__ to add.
if __name__ == '__main__':
    sys.dont_write_bytecode = True  # before the first plugin import: never write into the install
if 'plan_source' not in sys.modules and globals().get('__file__'):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from plan_source import (  # noqa: E402  (moved out of this file; names stay available as todo.X)
    CHECKPOINT_BLOCK_BYTES, END, END_MARKER, ID_RE, ITEM_KINDS, MARKER_TAIL_BYTES, MARKERS,
    MAX_CHECKPOINTS, MAX_ENTITIES, MAX_ITEMS, MAX_TASKS, SCAN_CHUNK_BYTES, START, START_MARKER,
    STATES, CatalogScanExceeded, InvalidCheckpointBlock, LegacyPlan, _canonical_plan, _entity,
    _plan_area, _plan_chunks, _raise_walk_error, _scan_checkpoint_block, _text, catalog_root,
    read_plan, resolve_execute_plan, validate, verify_glitch_root,
)

_catalog_root = catalog_root
CATALOG_SCAN_LIMIT = 512
CATALOG_LIMIT = 100
CATALOG_BYTES = 16 * 1024 * 1024


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _catalog_candidates(area: Path) -> Iterator[Path]:
    yield from area.iterdir()
    archive = area / 'archive'
    if not archive.is_symlink():
        for directory, _, files in os.walk(archive):
            yield from (Path(directory) / name for name in files)


def list_plans(cwd: Path | None) -> dict:
    """Offer readable checkpoint plans from the current host without reading across workspaces."""
    root = _catalog_root(cwd)
    area = _plan_area(root)
    plans, seen = [], set()
    remaining = CATALOG_BYTES
    truncated = False
    for index, candidate in enumerate(islice(_catalog_candidates(area), CATALOG_SCAN_LIMIT + 1)):
        if index == CATALOG_SCAN_LIMIT or len(plans) == CATALOG_LIMIT:
            truncated = True
            break
        if candidate.suffix.lower() != '.md' or candidate.is_symlink():
            continue
        try:
            canonical = _canonical_plan(candidate, area)
            if canonical in seen:
                continue
            size = canonical.stat().st_size
            if size > remaining:
                truncated = True
                continue
            remaining -= size
            plan = read_plan(canonical, scan_limit=size)
        except CatalogScanExceeded:
            truncated = True
            continue
        except (OSError, ValueError):
            continue
        seen.add(canonical)
        plans.append({'path': str(canonical), 'name': canonical.relative_to(area).as_posix(),
                      'plan_id': plan['plan_id'], 'title': plan['title'].strip()})
    plans.sort(key=lambda plan: (plan['name'].startswith('archive/'), plan['title'].casefold(), plan['name']))
    return {'ok': True, 'root': str(root), 'plans': plans, 'truncated': truncated}


def _source_envelope(plan):
    return json.dumps({'ok': True, 'plan': plan}, ensure_ascii=True, separators=(',', ':'))


# read_plan bounds the UTF-8 checkpoint block independently of prose. Validation
# preserves accepted leading/trailing whitespace, so stripped field limits are
# not wire-size limits. ensure_ascii emits at most six bytes per input byte
# (including JSON escapes); schema validation admits only the existing plan
# fields and bounded numeric/enum values. The only added success-envelope
# bytes are the fixed wrapper and newline. Errors face the same receive cap.
SSH_RESPONSE_LIMIT = 6 * CHECKPOINT_BLOCK_BYTES + len('{"ok":true,"plan":') + len('}\n')
SSH_READ_SECONDS = 4
SSH_UNAVAILABLE = 'SSH source unavailable; verify the reviewed destination, existing trust/authentication and Python 3'


async def _ssh_exchange(command: list[str], reader_bytes: bytes) -> tuple[int, bytes]:
    loop = asyncio.get_running_loop()
    reply: asyncio.Future[tuple[int, bytes]] = loop.create_future()
    closed = asyncio.Event()

    class ReaderProtocol(asyncio.SubprocessProtocol):
        def connection_made(self, transport: asyncio.BaseTransport) -> None:
            assert isinstance(transport, asyncio.SubprocessTransport)
            self.transport = transport
            pipe = transport.get_pipe_transport(0)
            assert isinstance(pipe, asyncio.WriteTransport)
            pipe.write(reader_bytes)
            pipe.close()

        def pipe_data_received(self, fd: int, data: bytes) -> None:
            if fd != 1 or reply.done():
                return
            if len(output) + len(data) > SSH_RESPONSE_LIMIT:
                reply.set_exception(ValueError(SSH_UNAVAILABLE))
                return
            output.extend(data)

        def pipe_connection_lost(self, fd: int, error: Exception | None) -> None:
            if fd == 1 and error is not None and not reply.done():
                reply.set_exception(error)

        def connection_lost(self, error: Exception | None) -> None:
            closed.set()
            if reply.done():
                return
            status = self.transport.get_returncode()
            assert status is not None
            reply.set_result((status, bytes(output)))

    output = bytearray()
    transport, _ = await loop.subprocess_exec(
        ReaderProtocol, *command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        return await asyncio.wait_for(reply, SSH_READ_SECONDS)
    except asyncio.TimeoutError:
        raise ValueError('SSH plan read timed out.') from None
    finally:
        # Discard any queued stdin before closing our pipe ends. Wait for the
        # direct SSH process and the pipe close callbacks, without waiting for
        # inherited pipe ends to close in another process.
        stdin = transport.get_pipe_transport(0)
        if isinstance(stdin, asyncio.WriteTransport) and stdin.get_write_buffer_size() > 0:
            stdin.abort()
        transport.close()
        await closed.wait()


def _bounded_ssh_reply(command: list[str], reader_bytes: bytes) -> tuple[int, bytes]:
    return asyncio.run(_ssh_exchange(command, reader_bytes))


def _ssh_reader_bytes() -> bytes:
    """This reader plus its plan_source module as one ASCII stdin program.

    The remote host gets no install: plan_source is registered from its source
    text, then this file runs as __main__ with the same argv as before."""
    here = Path(__file__).resolve().parent
    library = (here / 'plan_source.py').read_text(encoding='utf-8')
    reader = Path(__file__).read_text(encoding='utf-8')
    return ('import sys, types\n'
            "module = types.ModuleType('plan_source')\n"
            f"exec(compile({ascii(library)}, 'plan_source.py', 'exec'), module.__dict__)\n"
            "sys.modules['plan_source'] = module\n"
            f"exec(compile({ascii(reader)}, 'todo.py', 'exec'), {{'__name__': '__main__'}})\n").encode('ascii')


def read_ssh(destination, path):
    if not re.fullmatch(r'(?:[A-Za-z0-9][A-Za-z0-9._-]*@)?[A-Za-z0-9][A-Za-z0-9._-]{0,252}', destination):
        raise ValueError('use a reviewed SSH config alias or user@host, with no shell options')
    if destination.split('@')[-1].lower().startswith('seat-'):
        raise ValueError('seat-* forced agent launchers are not SSH file-reading destinations')
    # Only this reviewed reader travels to the configured POSIX host; no install or writes.
    remote = shlex.join(['python3', '-I', '-', 'source', '--plan', str(path)])
    command = ['ssh', '-T', '-a', '-x', '-o', 'ControlMaster=no', '-o', 'ControlPath=none',
               '-o', 'PermitLocalCommand=no', '-o', 'GSSAPIDelegateCredentials=no',
               '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3',
               '-o', 'ClearAllForwardings=yes', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'UpdateHostKeys=no', '--', destination, remote]
    status, stdout = _bounded_ssh_reply(command, _ssh_reader_bytes())
    try:
        envelope = json.loads(stdout)
    except ValueError:
        raise ValueError(SSH_UNAVAILABLE) from None
    if isinstance(envelope, dict) and envelope.get('ok') is False and isinstance(envelope.get('error'), str) and envelope['error'].strip():
        raise ValueError('Remote PLAN: ' + envelope['error'])
    if status or not isinstance(envelope, dict) or envelope.get('ok') is not True:
        raise ValueError(SSH_UNAVAILABLE)
    return validate(envelope.get('plan'))


INSTALL_READER_MESSAGE = (
    'install-reader moved: root never runs or copies files the viewer can change. '
    'Install from a root-owned clone of the release tag (sudo git clone --branch <tag> --depth 1 '
    'https://github.com/blastworksai/tools /usr/local/src/tern-tools), then run '
    '`sudo python3 -I -S /usr/local/src/tern-tools/plugins/tern/TODO/bin/install_reader.py '
    '--source /usr/local/src/tern-tools/plugins/tern/TODO/bin` (see docs/RUNBOOK.md).')


def main(argv=None):
    try:
        parser = Parser(description=__doc__)
        commands = parser.add_subparsers(dest='command', required=True, parser_class=Parser)
        source = commands.add_parser('source', help='read the agent’s canonical checkpoint block')
        source.add_argument('--plan', required=True)
        source_kind = source.add_mutually_exclusive_group()
        source_kind.add_argument('--ssh', help='explicitly reviewed ordinary SSH destination; remote host needs Python 3 and a POSIX shell')
        source_kind.add_argument('--glitch-root', type=Path, help='revalidate an explicitly selected plan against this host’s Glitch root')
        plans = commands.add_parser('plans', help='list readable canonical plans on this execution host')
        plans.add_argument('--cwd', type=Path, help='working directory of the selected Tern pane')
        commands.add_parser('install-reader', help='moved to bin/install_reader.py (run by root from a root-owned copy)')
        template = commands.add_parser('template', help='print a block for the agent to place in its approved plan; never writes it')
        template.add_argument('--title', required=True)
        template.add_argument('--step', action='append', required=True)
        args = parser.parse_args(argv)
        if args.command == 'template':
            plan = validate({'schema': 2, 'plan_id': 'plan-' + uuid.uuid4().hex[:12], 'title': args.title,
                             'current': None, 'checkpoints': [{'id': f'cp{i}', 'text': text, 'state': 'pending'} for i, text in enumerate(args.step, 1)]})
            print(START+'\n```json\n'+json.dumps(plan, indent=2, ensure_ascii=False)+'\n```\n'+END)
        elif args.command == 'install-reader':
            raise ValueError(INSTALL_READER_MESSAGE)
        elif args.command == 'plans':
            print(json.dumps(list_plans(args.cwd), ensure_ascii=True, separators=(',', ':')))
        else:
            path = Path(args.plan)
            if args.glitch_root is not None:
                path = resolve_execute_plan(args.glitch_root, args.plan)
            plan = read_ssh(args.ssh, args.plan) if args.ssh else read_plan(path)
            print(_source_envelope(plan))
        return 0
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        envelope={'ok':False,'error':str(error)}
        if getattr(error,'terminal',False): envelope['terminal']=True
        print(json.dumps(envelope,ensure_ascii=True))
        return 1


if __name__ == '__main__':
    # Native readers and every CLI shim share this entrypoint. Imports must not
    # modify the installed plugin, including when -I ignores Python env flags.
    sys.dont_write_bytecode = True
    sys.exit(main())
