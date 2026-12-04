"""TODO watch reader + watcher tests (SKILLS-360 CP2b).

- The reader runs end-to-end as a real subprocess against a real live dummy process
  (argv[0] `claude`) whose Claude pid record carries its real start ticks. Only the
  account's home folder is redirected to a private temp home, by a tiny bootstrap
  that patches pwd before running bin/reader.py as __main__.
- watch.py's cross-account road runs through a stub `sudo` that records its argv.
- Canaries in argv, transcript records and failing inputs never reach stdout or stderr.
Canary strings are built from parts so this file passes the redaction gate."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'bin'
TESTS = ROOT / 'tests'
FIXTURE = TESTS / 'adapters' / 'claude'
sys.path.insert(0, str(TESTS))
import watch_test  # noqa: E402  (assert_closed_reader_output, CANARY_MARK)

CANARY = watch_test.CANARY_MARK
SID = '0d9a8b38-ec03-4165-babc-af4d74e60760'
TODOS = ['probe alpha', 'probe beta', 'probe gamma']

BOOT = r'''
import pwd, runpy, sys
home, script = sys.argv[1], sys.argv[2]
real = pwd.getpwuid
def fake(uid):
    e = real(uid)
    return pwd.struct_passwd((e.pw_name, e.pw_passwd, e.pw_uid, e.pw_gid, e.pw_gecos, home, e.pw_shell))
pwd.getpwuid = fake
sys.argv = [script, *sys.argv[3:]]
runpy.run_path(script, run_name='__main__')
'''


def boot_id() -> str:
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def start_ticks(pid: int) -> int:
    text = Path(f'/proc/{pid}/stat').read_text()
    return int(text[text.rfind(')') + 2:].split()[19])


def birth_of(pid: int) -> str:
    return f'linux:{boot_id()}:{start_ticks(pid)}'


def slug(cwd: str) -> str:
    return ''.join(c if c.isalnum() else '-' for c in cwd)


def records(name: str) -> list[dict]:
    return [json.loads(line) for line in (FIXTURE / name).read_text().splitlines() if line.strip()]


OUTLINE_PLAN = '# Feature: Probe outline plan\n\n## START HERE\n\nstep one of the probe\n\n## Steps\n\n### CP1 - first probe step\n\n### CP2 - second probe step\n\n## Progress\n\n- probe started\n'
CHECKPOINT_PLAN = {'schema': 1, 'plan_id': 'plan-0123456789ab', 'title': 'Probe checkpoint plan', 'current': 'cp1',
                   'checkpoints': [{'id': 'cp1', 'text': 'probe one', 'state': 'active'},
                                   {'id': 'cp2', 'text': 'probe two', 'state': 'pending'}]}


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux only (0.11.0)')
class TerminalAgentTest(unittest.TestCase):
    def start_agent(self, argv: list[str], executable: str, *, piped: bool = False,
                    cwd: str | None = None) -> subprocess.Popen:
        import fcntl
        import termios

        master, slave = os.openpty()
        self.addCleanup(os.close, master)

        def claim_terminal() -> None:
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        try:
            agent = subprocess.Popen(argv, executable=executable, preexec_fn=claim_terminal, pass_fds=(slave,), cwd=cwd,
                                     stdin=subprocess.PIPE if piped else slave,
                                     stdout=subprocess.PIPE if piped else slave, stderr=slave)
        finally:
            os.close(slave)
        if piped:
            self.addCleanup(agent.stdin.close)
            self.addCleanup(agent.stdout.close)
        self.addCleanup(self.stop_agent, agent)
        for _ in range(100):  # wait until the exec landed (argv[0] is claude)
            if Path(f'/proc/{agent.pid}/cmdline').read_bytes().startswith(b'claude\0'):
                break
            time.sleep(0.01)
        return agent

    @staticmethod
    def stop_agent(agent: subprocess.Popen) -> None:
        if agent.poll() is None:
            agent.kill()
            agent.wait()


class ReaderEndToEnd(TerminalAgentTest):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-reader-')
        self.tmp = Path(self._tmp.name)
        os.chmod(self.tmp, 0o700)
        self.home = self.tmp / 'home'
        self.glitch = (self.tmp / 'glitch').resolve()
        for relative in ('.claude/scripts/plan_check.py', '.claude/skills/glitch-execute/SKILL.md'):
            (self.glitch / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.glitch / relative).write_text('# fixture\n')
        (self.glitch / 'plans' / 'archive').mkdir(parents=True)
        (self.glitch / 'plans' / 'probe.md').write_text(OUTLINE_PLAN)
        (self.glitch / 'plans' / 'block.md').write_text(
            'intro\n<!-- TERN-SESSION:START -->\n```json\n' + json.dumps(CHECKPOINT_PLAN)
            + '\n```\n<!-- TERN-SESSION:END -->\n')
        self.addCleanup(self._tmp.cleanup)
        self.agent = self.start_agent(['claude', '60'], '/bin/sleep')
        self.birth = birth_of(self.agent.pid)

    def place(self, transcript: list[dict] | None, *, cwd: str | None = None, tasks: bool = True,
              procstart: str | None = None):
        cwd = str(self.glitch) if cwd is None else cwd
        claude = self.home / '.claude'
        (claude / 'sessions').mkdir(parents=True, exist_ok=True)
        record = json.loads((FIXTURE / 'sessions-1642464.after-clear.json').read_text())
        record.update(pid=self.agent.pid, sessionId=SID, cwd=cwd,
                      procStart=procstart if procstart is not None else str(start_ticks(self.agent.pid)))
        (claude / 'sessions' / f'{self.agent.pid}.json').write_text(json.dumps(record, separators=(',', ':')))
        if transcript is not None:
            folder = claude / 'projects' / slug(cwd)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f'{SID}.jsonl').write_text(''.join(json.dumps(r, separators=(',', ':')) + '\n'
                                                         for r in transcript))
        if tasks:
            shutil.copytree(FIXTURE / 'tasks' / SID, claude / 'tasks' / SID, dirs_exist_ok=True)

    def transcript(self, arg: str, touch: str | None = None) -> list[dict]:
        recs = records('session-before-clear.jsonl')
        old = '/var/tmp/claudekk-todo-probes/claude/plan-probe.md'
        recs[9]['message']['content'] = recs[9]['message']['content'].replace(old, arg)
        recs[10]['message']['content'][0]['text'] = recs[10]['message']['content'][0]['text'].replace(old, arg)
        if touch:
            read = copy.deepcopy(recs[1])
            read['message']['content'] = [{'type': 'tool_use', 'id': 'toolu_01ReadProbe', 'name': 'Read',
                                           'input': {'file_path': touch}, 'caller': {'type': 'direct'}}]
            recs.append(read)
            recs.append({'type': 'user', 'uuid': 'u-read-result', 'toolUseResult': {'file': {}}, 'message': {
                'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_01ReadProbe',
                                             'content': 'ok'}]}})  # a touch is dated by its successful result
        return recs

    def run_reader(self, *extra: str, pid=None, birth=None, adapter='claude') -> subprocess.CompletedProcess:
        argv = ['--pid', str(pid or self.agent.pid), '--birth', birth or self.birth, '--adapter', adapter, *extra]
        env = {key: value for key, value in os.environ.items() if key != 'SUDO_UID'}  # same-account run
        return subprocess.run([sys.executable, '-I', '-c', BOOT, str(self.home), str(BIN / 'reader.py'), *argv],
                              capture_output=True, text=True, timeout=20, env=env)

    def output(self, result, allowed=TODOS) -> dict:
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, '')
        return watch_test.assert_closed_reader_output(result.stdout, allowed)

    # ---------------------------------------------------------------- outcomes

    def test_live_session_outline_plan_last_requested(self):
        self.place(self.transcript('plans/probe.md'))
        out = self.output(self.run_reader())
        self.assertEqual((out['status'], out['adapter'], out['session_ref'], out['proof']), ('ok', 'claude', SID, 'exact'))
        self.assertEqual(out['todos'], {'status': 'ok', 'items': [
            {'text': 'probe alpha', 'state': 'done'}, {'text': 'probe beta', 'state': 'pending'},
            {'text': 'probe gamma', 'state': 'pending'}]})
        plan = out['plan']
        self.assertEqual((plan['status'], plan['path'], plan['label']),
                         ('ok', str(self.glitch / 'plans' / 'probe.md'), 'Last requested plan'))
        self.assertEqual(plan['view']['kind'], 'outline')
        self.assertEqual(plan['view']['checkpoints'], ['CP1 - first probe step', 'CP2 - second probe step'])
        self.assertEqual(plan['view']['source'], 'plan text')

    def test_touch_after_invocation_is_executing_and_block_is_checkpoints(self):
        path = str(self.glitch / 'plans' / 'block.md')
        self.place(self.transcript('block.md', touch=path))
        out = self.output(self.run_reader('--glitch-root', str(self.glitch)))
        self.assertEqual((out['plan']['path'], out['plan']['label']), (path, 'Executing'))
        self.assertEqual(out['plan']['view'], {'kind': 'checkpoints', 'plan': CHECKPOINT_PLAN})

    def test_no_tasks_folder_and_no_invocation(self):
        self.place(records('derived/session-cold-start.jsonl'), tasks=False)
        out = self.output(self.run_reader())
        self.assertEqual((out['status'], out['todos'], out['plan']['status']),
                         ('ok', {'status': 'none', 'items': []}, 'none'))

    def test_unresolvable_plan_is_unresolved_without_echo(self):
        arg = '/elsewhere/' + CANARY + 'plan.md'
        self.place(self.transcript(arg))
        out = self.output(self.run_reader())
        self.assertEqual(out['plan'], {'status': 'unresolved', 'path': None, 'label': None, 'view': None})

    def test_stale_pid_record_is_session_unknown(self):
        self.place(self.transcript('plans/probe.md'), procstart='1')
        out = self.output(self.run_reader())
        self.assertEqual((out['status'], out['session_ref'], out['todos']['status'], out['plan']['status']),
                         ('session_unknown', None, 'none', 'none'))

    def test_wrong_birth_is_process_ended(self):
        self.place(self.transcript('plans/probe.md'))
        out = self.output(self.run_reader(birth=f'linux:{boot_id()}:1'))
        self.assertEqual((out['status'], out['error_code']), ('error', 'process_ended'))

    def test_dead_pid_is_process_ended(self):
        self.agent.kill()
        self.agent.wait()
        out = self.output(self.run_reader())
        self.assertEqual((out['status'], out['error_code']), ('error', 'process_ended'))

    def test_not_an_agent_process(self):
        out = self.output(self.run_reader(pid=os.getpid(), birth=birth_of(os.getpid())))
        self.assertEqual(out['status'], 'no_agent')

    def test_piped_agent_in_the_foreground_group_is_not_the_pane_agent(self) -> None:
        self.stop_agent(self.agent)
        self.agent = self.start_agent(['claude', '60'], '/bin/sleep', piped=True)
        self.birth = birth_of(self.agent.pid)
        self.place(self.transcript('plans/probe.md'))
        fields = Path(f'/proc/{self.agent.pid}/stat').read_text().rsplit(')', 1)[1].split()
        self.assertNotEqual(int(fields[4]), 0)
        self.assertEqual(fields[2], fields[5])

        out = self.output(self.run_reader())
        self.assertEqual((out['status'], out['session_ref'], out['todos']['items']), ('no_agent', None, []))

    def test_drifted_task_file_is_format_changed(self):
        self.place(self.transcript('plans/probe.md'), tasks=False)
        shutil.copytree(FIXTURE / 'derived' / 'tasks-drift', self.home / '.claude' / 'tasks' / SID)
        out = self.output(self.run_reader())
        self.assertEqual((out['status'], out['todos']), ('format_changed', {'status': 'format_changed', 'items': []}))

    def test_bad_arguments_and_unknown_adapter(self):
        for argv in (['--pid', 'x'], ['--pid', '1', '--birth', 'b', '--adapter', 'claude'],
                     ['--pid', str(self.agent.pid), '--birth', self.birth, '--adapter', 'claude', '--extra', '1']):
            with self.subTest(argv=argv):
                result = subprocess.run([sys.executable, '-I', str(BIN / 'reader.py'), *argv],
                                        capture_output=True, text=True, timeout=20)
                out = self.output(result)
                self.assertEqual((out['status'], out['error_code']), ('error', 'reader_failed'))
        out = self.output(self.run_reader(adapter='nosuch'))
        self.assertEqual((out['status'], out['adapter']), ('reader_missing', None))

    def test_reader_refuses_root_in_process(self):
        sys.path.insert(0, str(BIN))
        import importlib
        reader = importlib.import_module('reader')
        argv = ['--pid', str(self.agent.pid), '--birth', self.birth, '--adapter', 'claude']
        with mock.patch.object(reader.os, 'geteuid', return_value=0):
            out = reader.run(argv)
        self.assertEqual((out['status'], out['error_code']), ('error', 'reader_failed'))

    def test_installed_shebang_copy_runs_as_its_own_executable_and_refuses_extras(self):
        installed = self.tmp / 'exe'
        (installed / 'adapters').mkdir(parents=True)
        for relative in ('reader.py', 'plan_source.py', 'plan_outline.py', 'adapters/common.py', 'adapters/claude.py'):
            shutil.copyfile(BIN / relative, installed / relative)
        script = installed / 'reader.py'
        script.write_bytes(f'#!{sys.executable} -IS\n'.encode() + (BIN / 'reader.py').read_bytes().split(b'\n', 1)[1])
        script.chmod(0o755)
        base = ['--pid', str(self.agent.pid), '--birth', self.birth, '--adapter', 'claude']
        for argv in (base + ['--extra', '1'], ['--pid', 'x'], base + ['-c', 'print(1)']):
            with self.subTest(argv=argv):
                result = subprocess.run([str(script), *argv], capture_output=True, text=True, timeout=20)
                out = self.output(result)
                self.assertEqual((out['status'], out['error_code']), ('error', 'reader_failed'))

    def test_installed_copy_must_be_root_owned(self):
        installed = self.tmp / 'installed'
        (installed / 'adapters').mkdir(parents=True)
        for relative in ('reader.py', 'plan_source.py', 'plan_outline.py', 'adapters/common.py', 'adapters/claude.py'):
            shutil.copyfile(BIN / relative, installed / relative)
        self.place(self.transcript('plans/probe.md'))
        result = subprocess.run([sys.executable, '-I', '-S', '-c', BOOT, str(self.home), str(installed / 'reader.py'),
                                 '--pid', str(self.agent.pid), '--birth', self.birth, '--adapter', 'claude'],
                                capture_output=True, text=True, timeout=20)
        out = self.output(result)
        self.assertEqual((out['status'], out['adapter']), ('reader_missing', 'claude'))

    def test_reader_never_imports_the_host_modules(self):
        import ast
        for relative in ('reader.py', 'plan_source.py', 'plan_outline.py', 'adapters/common.py', 'adapters/claude.py'):
            imported = set()
            for node in ast.walk(ast.parse((BIN / relative).read_text())):
                if isinstance(node, ast.Import):
                    imported |= {alias.name.split('.')[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split('.')[0])
            self.assertFalse(imported & {'process_identity', 'publication', 'todo', 'watch'}, relative)

    def test_error_codes_match_common(self):
        sys.path.insert(0, str(BIN / 'adapters'))
        import common
        sys.path.insert(0, str(BIN))
        import reader
        self.assertEqual(tuple(reader.ERROR_CODES), tuple(common.ERROR_CODES))

    # ---------------------------------------------------------------- cross-account arguments never widen a read

    PROBE = (
        "import os\nNAME = 'probe'\n"
        "def identify(proc): return True\n"
        "def locate(proc, view, hint):\n"
        "    return {'status': 'ok', 'ref': hint or 'nohint', 'proof': 'last_seen' if hint else 'exact',\n"
        "            'cwd': os.environ.get('PROBE_CWD') or None, 'files': {}}\n"
        "def read(session, view, limits):\n"
        "    return {'todo_status': 'none', 'todos': [], 'boundary_seen': False, 'plan_touch': [],\n"
        "            'invocations': [{'arg': 'probe.md', 'source': 'user_command', 'seq': 0}]}\n")

    def probe_run(self, *extra: str, env: dict | None = None) -> dict:
        folder = self.tmp / 'probe-bin'
        if not folder.exists():
            shutil.copytree(BIN, folder, ignore=shutil.ignore_patterns('__pycache__'))
            (folder / 'adapters' / 'probe.py').write_text(self.PROBE)
        argv = ['--pid', str(self.agent.pid), '--birth', self.birth, '--adapter', 'probe', *extra]
        environment = {key: value for key, value in os.environ.items() if key not in ('SUDO_UID', 'GLITCH_ROOT')}
        environment.update(env or {})
        result = subprocess.run([sys.executable, '-I', str(folder / 'reader.py'), *argv], capture_output=True,
                                text=True, timeout=20, env=environment)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        return json.loads(result.stdout)

    def other_uid(self) -> str:
        return str(os.geteuid() + 1)

    def test_hint_is_used_same_account_and_ignored_under_sudo(self):
        same = self.probe_run('--hint', 'remembered-ref')
        self.assertEqual((same['session_ref'], same['proof']), ('remembered-ref', 'last_seen'))
        sudo = self.probe_run('--hint', 'remembered-ref', env={'SUDO_UID': self.other_uid()})
        self.assertEqual((sudo['session_ref'], sudo['proof']), ('nohint', 'exact'))

    def test_glitch_root_argument_is_dropped_under_sudo(self):
        same = self.probe_run('--glitch-root', str(self.glitch))
        self.assertEqual(same['plan']['status'], 'ok')
        sudo = self.probe_run('--glitch-root', str(self.glitch), env={'SUDO_UID': self.other_uid()})
        self.assertEqual(sudo['plan']['status'], 'unconfirmed')  # shown as typed, never opened
        self.assertIsNone(sudo['plan']['view'])

    def test_sudo_plan_resolves_only_from_the_agents_own_folder_chain(self):
        sudo = {'SUDO_UID': self.other_uid()}
        own = self.glitch / 'workspaces' / 'proj'
        own.mkdir(parents=True)
        out = self.probe_run(env={**sudo, 'PROBE_CWD': str(own)})
        self.assertEqual((out['plan']['status'], out['plan']['path']),
                         ('ok', str(self.glitch / 'plans' / 'probe.md')))
        out = self.probe_run(env=sudo)  # no recorded folder: the path as typed, not opened
        self.assertEqual((out['plan']['status'], out['plan']['view']), ('unconfirmed', None))
        for label, env in (('cwd elsewhere', {'PROBE_CWD': str(self.tmp)}),
                           ('GLITCH_ROOT env', {'PROBE_CWD': str(self.tmp), 'GLITCH_ROOT': str(self.glitch)})):
            with self.subTest(label):
                out = self.probe_run(env={**sudo, **env})
                self.assertEqual(out['plan']['status'], 'unresolved')

    def test_a_link_anywhere_in_the_plan_path_is_refused_not_resolved(self):
        sudo = {'SUDO_UID': self.other_uid()}
        own = self.glitch / 'workspaces' / 'proj'
        own.mkdir(parents=True)
        self.assertEqual(self.probe_run(env={**sudo, 'PROBE_CWD': str(own)})['plan']['status'], 'ok')
        link = self.tmp / 'glitch-link'  # the agent's folder reached through a link
        link.symlink_to(self.glitch)
        out = self.probe_run(env={**sudo, 'PROBE_CWD': str(link / 'workspaces' / 'proj')})
        self.assertEqual(out['plan']['status'], 'unresolved')
        (self.glitch / 'plans-real').mkdir()  # the plans folder is a link inside the root
        (self.glitch / 'plans-real' / 'probe.md').write_text(OUTLINE_PLAN)
        shutil.rmtree(self.glitch / 'plans')
        (self.glitch / 'plans').symlink_to(self.glitch / 'plans-real')
        self.assertEqual(self.probe_run(env={**sudo, 'PROBE_CWD': str(own)})['plan']['status'], 'unresolved')
        self.assertEqual(self.probe_run('--glitch-root', str(self.glitch))['plan']['status'], 'unresolved')

    def test_the_installed_copy_counts_as_cross_account_without_sudo_uid(self):
        sys.path.insert(0, str(BIN))
        import reader
        with mock.patch.dict(os.environ):
            os.environ.pop('SUDO_UID', None)
            self.assertFalse(reader.is_cross_account())  # the plugin's own copy, no SUDO_UID
        with mock.patch.dict(os.environ, {'SUDO_UID': self.other_uid()}):
            self.assertTrue(reader.is_cross_account())
        with mock.patch.dict(os.environ, {'SUDO_UID': str(os.geteuid())}):
            self.assertFalse(reader.is_cross_account())
        with mock.patch.object(reader, 'is_installed', return_value=True):
            self.assertTrue(reader.is_cross_account())

    def test_a_huge_plan_without_a_block_is_unreadable_not_scanned(self):
        with open(self.glitch / 'plans' / 'huge.md', 'wb') as stream:
            stream.truncate(5 * 1024 * 1024)
        self.place(self.transcript('huge.md'))
        out = self.output(self.run_reader())
        self.assertEqual((out['plan']['status'], out['plan']['label'], out['plan']['view']),
                         ('unreadable', None, None))

    # ---------------------------------------------------------------- canaries

    def test_canaries_never_leave_the_reader(self):
        argv_canary = CANARY + 'argv-' + 'x1'
        agent = self.start_agent(['claude', '-c', 'read -r _', argv_canary], '/bin/sh')
        self.stop_agent(self.agent)
        self.agent = agent
        self.birth = birth_of(agent.pid)
        recs = self.transcript('plans/probe.md')
        recs[0]['message']['content'] = 'prompt ' + CANARY + 'prompt-x2'
        recs[2]['message']['content'][0]['content'] = 'result ' + CANARY + 'result-x3'
        recs[1]['message']['content'][0]['input']['description'] = CANARY + 'tool-x4'
        recs.append({'type': 'user', 'message': {'role': 'user', 'content': '<command-name>/glitch-execute</command-name>'
                     '<command-args>' + CANARY + 'arg-x5.md</command-args>'}, 'uuid': 'u-x5', 'sessionId': SID})
        self.place(recs)
        runs = [self.run_reader(), self.run_reader('--hint', CANARY + 'hint-x6'),
                self.run_reader(birth=f'linux:{boot_id()}:{CANARY}x7'),
                self.run_reader('--glitch-root', '/' + CANARY + 'root-x8')]
        for result in runs:
            with self.subTest():
                self.assertNotIn(CANARY, result.stdout)
                self.assertNotIn(CANARY, result.stderr)
                self.output(result)
        self.assertEqual(json.loads(runs[0].stdout)['plan']['status'], 'unresolved')  # latest arg is the canary


# ====================================================================== watch.py

def fake_proc(pid, ppid, owner, comm, argv, *, pgrp=None, tpgid=None, birth=None):
    return {'pid': pid, 'ppid': ppid, 'owner': str(owner), 'birth': birth or f'linux:{"0" * 8}:{pid}',
            'comm': comm, 'argv': argv, 'start_ticks': pid, 'pgrp': pgrp or pid, 'tpgid': tpgid or pid,
            'tty_nr': 34816, 'parent_chain_depth': 0}


STUB = r'''#!{python}
import json, sys, time
mode = {mode!r}
with open({log!r}, 'a') as log:
    log.write(json.dumps(sys.argv) + '\n')
if mode == 'refuse':
    sys.stderr.write('sudo: a password is required ' + {canary!r} + '\n')
    sys.exit(1)
if mode == 'sleep':
    time.sleep(10)
if mode == 'canary':
    print(json.dumps({{'status': 'ok', 'adapter': 'claude', 'session_ref': 'sess-1', 'proof': 'exact', 'note': {canary!r},
                      'todos': {{'status': 'none', 'items': []}},
                      'plan': {{'status': 'none', 'path': None, 'label': None, 'view': None}},
                      'observed_at': '2026-12-04T00:00:00Z'}}))
    sys.exit(0)
print(json.dumps({{'status': 'ok', 'adapter': 'claude', 'session_ref': 'sess-1', 'proof': 'exact',
                  'todos': {{'status': 'ok', 'items': [{{'text': 'probe alpha', 'state': 'done'}}]}},
                  'plan': {{'status': 'none', 'path': None, 'label': None, 'view': None}},
                  'observed_at': '2026-12-04T00:00:00Z'}}))
'''


class WatchTest(TerminalAgentTest):

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(BIN))
        import watch
        cls.watch = watch

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-watch-')
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.reader_dir = self.tmp / 'reader'
        (self.reader_dir / 'adapters').mkdir(parents=True)
        for relative in ('reader.py', 'plan_source.py', 'plan_outline.py', 'adapters/common.py', 'adapters/claude.py'):
            shutil.copyfile(BIN / relative, self.reader_dir / relative)
        installed = (self.reader_dir / 'reader.py')
        installed.write_bytes(b'#!/usr/bin/python3 -IS\n' + (BIN / 'reader.py').read_bytes().split(b'\n', 1)[1])
        installed.chmod(0o755)
        self.log = self.tmp / 'sudo-argv.log'
        self.other = os.getuid() + 1  # never this account
        self.tree = [fake_proc(100, 1, os.getuid(), 'bash', ['bash']),
                     fake_proc(101, 100, 0, 'sudo', ['sudo', '-iu', 'seat']),
                     fake_proc(102, 101, 0, 'sudo', ['sudo', '-iu', 'seat'], tpgid=103),
                     fake_proc(103, 102, self.other, 'claude', ['claude', CANARY + 'argv-w1'])]

    def stub(self, mode='ok') -> Path:
        path = self.tmp / f'sudo-{mode}'
        path.write_text(STUB.format(python=sys.executable, mode=mode, log=str(self.log), canary=CANARY + 'stub-w2'))
        path.chmod(0o700)
        return path

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def run_watch(self, tree=None, *, mode='ok', cross='on', hint=None, hint_agent=None, name='seat', timeout=None,
                  extra=()):
        argv = ['--pane-pid', '100', '--cross-account', cross, '--reader-dir', str(self.reader_dir), *extra]
        if hint:
            argv += ['--hint', hint]
        if hint_agent:
            argv += ['--hint-pid', str(hint_agent[0]), '--hint-birth', hint_agent[1]]
        passwd = mock.Mock(pw_name=name)
        patches = [mock.patch.object(self.watch.process_identity, 'descendants',
                                     side_effect=tree if isinstance(tree, BaseException) else None,
                                     return_value=copy.deepcopy(self.tree if tree is None else tree)),
                   mock.patch.object(self.watch, 'SUDO', str(self.stub(mode))),
                   mock.patch.object(self.watch.pwd, 'getpwuid', return_value=passwd)]
        if timeout:
            patches.append(mock.patch.object(self.watch, 'TIMEOUT_SECONDS', timeout))
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(out))
            self.assertEqual(self.watch.main(argv), 0)
        text = out.getvalue()
        self.assertNotIn(CANARY, text)
        return watch_test.assert_closed_reader_output(text, ['probe alpha'])

    def test_sudo_argv_is_fixed_and_data_only(self):
        out = self.run_watch(hint='sess-0', hint_agent=(103, self.tree[3]['birth']))
        self.assertEqual((out['status'], out['adapter'], out['todos']['items']),
                         ('ok', 'claude', [{'text': 'probe alpha', 'state': 'done'}]))
        (call,) = self.calls()
        self.assertEqual(call[1:], ['-n', '-u', 'seat', str(self.reader_dir / 'reader.py'),
                                    '--pid', '103', '--birth', self.tree[3]['birth'], '--adapter', 'claude'])

    def test_sudo_argv_without_a_hint_is_exactly_the_reader_and_three_flags(self):
        self.run_watch()
        (call,) = self.calls()
        self.assertEqual(call[1:], ['-n', '-u', 'seat', str(self.reader_dir / 'reader.py'),
                                    '--pid', '103', '--birth', self.tree[3]['birth'], '--adapter', 'claude'])
        self.assertNotIn('/usr/bin/python3', call)
        self.assertNotIn('-I', call)
        self.assertNotIn('-S', call)
        self.assertFalse(any(CANARY in word for word in call))

    def test_a_reader_copy_without_the_installer_shebang_is_reader_missing(self):
        # the byte copy of the source (old installer, or a tampered shebang) must not be run through sudo
        shutil.copyfile(BIN / 'reader.py', self.reader_dir / 'reader.py')
        out = self.run_watch()
        self.assertEqual(out['status'], 'reader_missing')
        self.assertEqual(self.calls(), [])
        installed = self.reader_dir / 'reader.py'
        installed.write_bytes(b'#!/usr/bin/python3 -S\n' + (BIN / 'reader.py').read_bytes().split(b'\n', 1)[1])
        self.assertEqual(self.run_watch()['status'], 'reader_missing')

    def test_agent_identity_names_the_chosen_process_and_its_account(self):
        out = self.run_watch()
        self.assertEqual(out['agent'], {'pid': 103, 'birth': self.tree[3]['birth'], 'owner': 'seat'})
        self.assertIsNone(out['board'], 'the board is read only with --board on')
        # every status after a choice still names the agent; the account is named in the sudo sentences
        self.assertEqual(self.run_watch(cross='off')['agent']['owner'], 'seat')
        self.assertEqual(self.run_watch(mode='refuse')['agent']['pid'], 103)
        # an account that cannot be looked up, or an odd name, is null (fail closed), never a uid or a guess
        with mock.patch.object(self.watch.pwd, 'getpwuid', side_effect=KeyError(1)):
            self.assertIsNone(self.watch.agent_identity(self.tree[3])['owner'])
        with mock.patch.object(self.watch.pwd, 'getpwuid', return_value=mock.Mock(pw_name='x y;rm')):
            self.assertIsNone(self.watch.agent_identity(self.tree[3])['owner'])
        # no agent chosen: null
        both_fg = self.tree + [fake_proc(105, 100, self.other, 'claude', ['claude'])]
        self.assertIsNone(self.run_watch(both_fg)['agent'])
        self.assertIsNone(self.run_watch(self.tree[:3])['agent'])

    def test_the_sudo_argv_never_carries_a_hint(self):
        # CP6 F9: the cross-account reader ignores the hint, so the argv is data only, even for the proven agent.
        birth = self.tree[3]['birth']
        for hint_agent in (None, (104, birth), (103, 'linux:00000000:999'), (103, birth)):
            self.run_watch(hint='sess-0', hint_agent=hint_agent)
            self.assertNotIn('--hint', self.calls()[-1], hint_agent)
            self.assertNotIn('sess-0', self.calls()[-1], hint_agent)

    def test_the_same_account_road_keeps_the_hint(self):
        proc = self.tree[3]
        self.assertEqual(self.watch.reader_argv(proc, 'claude', 'sess-0')[-2:], ['--hint', 'sess-0'])
        self.assertNotIn('--hint', self.watch.reader_argv(proc, 'claude', None))

    def test_board_on_reads_the_pane_folder_board(self):
        folder = self.tmp / 'pane'
        folder.mkdir()
        (folder / 'TODO.md').write_text('# Board\n\n## Doing\n\n- [ ] one\n- [x] two\n\n## Done\n\n- [x] three\n')
        pane = subprocess.Popen(['/bin/sleep', '60'], cwd=folder, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: (pane.kill(), pane.wait()))
        real = self.watch.board_summary
        with mock.patch.object(self.watch, 'board_summary', side_effect=lambda _pid: real(pane.pid)):
            out = self.run_watch(extra=('--board', 'on'))
        self.assertEqual(out['board'], {'path': str(folder.resolve() / 'TODO.md'), 'partial': False,
                                        'lanes': [{'title': 'Doing', 'count': 2}, {'title': 'Done', 'count': 1}]})
        self.assertEqual(out['status'], 'ok')

    def test_root_agent_refused_without_sudo(self):
        tree = copy.deepcopy(self.tree)
        tree[3]['owner'] = '0'
        out = self.run_watch(tree)
        self.assertEqual((out['status'], out['error_code']), ('error', 'reader_failed'))
        self.assertEqual(self.calls(), [])

    def test_cross_account_off_is_sudo_not_enabled(self):
        out = self.run_watch(cross='off')
        self.assertEqual((out['status'], out['adapter']), ('sudo_not_enabled', 'claude'))
        self.assertEqual(self.calls(), [])

    def test_hash_mismatch_or_missing_is_reader_missing(self):
        (self.reader_dir / 'adapters' / 'claude.py').write_text('# changed\n')
        self.assertEqual(self.run_watch()['status'], 'reader_missing')
        (self.reader_dir / 'adapters' / 'claude.py').unlink()
        self.assertEqual(self.run_watch()['status'], 'reader_missing')
        self.assertEqual(self.calls(), [])

    def test_sudo_refusal_is_sudo_refused_without_stderr(self):
        out = self.run_watch(mode='refuse')
        self.assertEqual(out['status'], 'sudo_refused')
        self.assertEqual(len(self.calls()), 1)

    def test_reader_output_outside_the_shape_is_bad_output(self):
        out = self.run_watch(mode='canary')
        self.assertEqual((out['status'], out['error_code']), ('error', 'bad_output'))

    def test_timeout(self):
        out = self.run_watch(mode='sleep', timeout=0.5)
        self.assertEqual((out['status'], out['error_code']), ('error', 'reader_timeout'))

    def test_owner_without_account_is_home_lookup(self):
        argv = ['--pane-pid', '100', '--cross-account', 'on', '--reader-dir', str(self.reader_dir)]
        with mock.patch.object(self.watch.pwd, 'getpwuid', side_effect=KeyError(1)), \
                mock.patch.object(self.watch.process_identity, 'descendants', return_value=copy.deepcopy(self.tree)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.watch.main(argv), 0)
        out = watch_test.assert_closed_reader_output(out.getvalue(), [])
        self.assertEqual((out['status'], out['error_code']), ('error', 'home_lookup'))
        self.assertEqual(self.calls(), [])

    def test_tree_outcomes(self):
        pid = self.watch.process_identity
        self.assertEqual(self.run_watch(pid.TreeLimitExceeded('x'))['error_code'], 'tree_too_large')
        self.assertEqual(self.run_watch(pid.ProcessEnded('x'))['status'], 'no_agent')
        self.assertEqual(self.run_watch(pid.NotSupportedOS('x'))['status'], 'not_supported_os')
        self.assertEqual(self.run_watch(self.tree[:3])['status'], 'no_agent')
        with mock.patch.object(self.watch.sys, 'platform', 'darwin'):
            self.assertEqual(self.run_watch()['status'], 'not_supported_os')

    def test_agent_choice_rule(self):
        nested = self.tree + [fake_proc(104, 103, self.other, 'claude', ['claude', '-p'])]
        self.run_watch(nested)
        self.assertEqual(self.calls()[-1][self.calls()[-1].index('--pid') + 1], '103')  # the sub-agent is never chosen
        two = self.tree + [fake_proc(105, 100, self.other, 'claude', ['claude'], pgrp=105, tpgid=1)]
        self.run_watch(two)
        self.assertEqual(self.calls()[-1][self.calls()[-1].index('--pid') + 1], '103')  # foreground decides
        both_fg = self.tree + [fake_proc(105, 100, self.other, 'claude', ['claude'])]
        out = self.run_watch(both_fg)
        self.assertEqual((out['status'], out['candidates']),
                         ('ambiguous', [{'pid': 103, 'adapter': 'claude'}, {'pid': 105, 'adapter': 'claude'}]))

    def test_same_owner_runs_the_plugin_reader_directly(self):
        agent = self.start_agent(['claude', '60'], '/bin/sleep')
        record = fake_proc(agent.pid, 100, os.getuid(), 'claude', ['claude', '60'], birth=birth_of(agent.pid))
        record['start_ticks'] = start_ticks(agent.pid)
        out = self.run_watch([self.tree[0], record])
        # A fresh process has no Claude pid record: never another session's.
        self.assertEqual((out['status'], out['adapter']), ('session_unknown', 'claude'))
        self.assertEqual(self.calls(), [])

    def test_piped_foreground_candidate_is_cleared_after_reader_refuses(self) -> None:
        agent = self.start_agent(['claude', '60'], '/bin/sleep', piped=True)
        record = fake_proc(agent.pid, 100, os.getuid(), 'claude', ['claude', '60'], birth=birth_of(agent.pid))
        out = self.run_watch([self.tree[0], record])
        self.assertEqual((out['status'], out['agent']), ('no_agent', None))


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux only (0.11.0)')
class BoardSummaryTest(unittest.TestCase):
    """watch.py's TODO.md lane summary: the parser, the read bounds and the symlink refusal."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(BIN))
        import watch
        cls.watch = watch

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-board-')
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name).resolve()
        self.pane = subprocess.Popen(['/bin/sleep', '60'], cwd=self.folder, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: (self.pane.kill(), self.pane.wait()))

    def summary(self):
        return self.watch.board_summary(self.pane.pid)

    def test_parser_lanes_and_counts(self):
        text = ('---\nkanban-plugin: board\n---\n\n- [ ] loose card\n\n## Backlog\n\n- [ ] a\n  continued line\n'
                '  - [ ] nested subtask\n* b\n+ [x] c\n-not a card\n\n```\n## not a lane\n- not a card\n```\n\n'
                '## Done\n\n- [x] d\n\n### sub heading\n\n- [x] e\n\n%% kanban:settings\n```\n{}\n```\n%%\n'
                '## After settings\n- [ ] ignored\n')
        lanes, partial = self.watch.parse_board(text)
        self.assertEqual(lanes, [{'title': None, 'count': 1}, {'title': 'Backlog', 'count': 3},
                                 {'title': 'Done', 'count': 2}])
        self.assertFalse(partial)
        self.assertEqual(self.watch.parse_board('# Title only\n'), ([], False))
        many = ''.join(f'## L{i}\n- x\n' for i in range(60))
        lanes, partial = self.watch.parse_board(many)
        self.assertEqual((len(lanes), partial), (50, True))
        lanes, _ = self.watch.parse_board('## ' + 'x' * 300 + '\n## \x1b[31m\n')
        self.assertEqual((len(lanes[0]['title']), lanes[1]['title']), (120, '[31m'))

    def test_summary_reads_the_pane_folder(self):
        self.assertIsNone(self.summary(), 'no TODO.md: null')
        (self.folder / 'TODO.md').write_text('## Doing\n- [ ] one\n')
        self.assertEqual(self.summary(), {'path': str(self.folder / 'TODO.md'), 'partial': False,
                                          'lanes': [{'title': 'Doing', 'count': 1}]})

    def test_symlinked_or_odd_board_is_refused(self):
        real = self.folder / 'real.md'
        real.write_text('## Secret lane\n- [ ] x\n')
        (self.folder / 'TODO.md').symlink_to(real)
        self.assertIsNone(self.summary(), 'a symlinked TODO.md was followed')
        (self.folder / 'TODO.md').unlink()
        (self.folder / 'TODO.md').mkdir()
        self.assertIsNone(self.summary(), 'a folder named TODO.md was read')
        (self.folder / 'TODO.md').rmdir()
        os.mkfifo(self.folder / 'TODO.md')
        self.assertIsNone(self.summary(), 'a FIFO was read (or hung)')

    def test_large_board_is_bounded_and_partial(self):
        body = '## Big\n' + ''.join(f'- [ ] card {i:06d} ' + 'x' * 40 + '\n' for i in range(20000))
        self.assertGreater(len(body.encode()), self.watch.BOARD_MAX_BYTES)
        (self.folder / 'TODO.md').write_text(body)
        out = self.summary()
        self.assertTrue(out['partial'])
        line = len('- [ ] card 000000 ' + 'x' * 40 + '\n')
        self.assertEqual(out['lanes'][0]['count'], (self.watch.BOARD_MAX_BYTES - len('## Big\n')) // line)

    def test_unreadable_pane_is_null(self):
        self.assertIsNone(self.watch.board_summary(1) if os.geteuid() != 0 else None, 'pid 1 cwd is not ours')
        self.assertIsNone(self.watch.board_summary(2 ** 22 + 12345), 'no such process')


class InstallReaderTest(unittest.TestCase):
    INSTALLER = BIN / 'install_reader.py'

    def load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('install_reader_under_test', self.INSTALLER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_imports_no_sibling_module(self):
        import ast
        imported = set()
        for node in ast.walk(ast.parse(self.INSTALLER.read_text())):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                imported.add((node.module or '').split('.')[0])
        self.assertLessEqual(imported, {'__future__', 'hashlib', 'json', 'os', 'stat', 'sys'})
        for name in ('plan_source', 'todo', 'common', 'reader', 'watch'):
            self.assertNotIn(name, imported)

    def test_sudoers_line_is_the_reader_path_alone_and_valid_on_sudo_rs(self):
        line = self.load().sudoers_line('/usr/local/lib/tern-todo/reader')
        self.assertEqual(line, '<viewer> ALL=(<agent-accounts>) NOPASSWD: /usr/local/lib/tern-todo/reader/reader.py')
        # visudo-style shape: user host=(runas) NOPASSWD: one absolute command, nothing after it
        user_part, command = line.split(' NOPASSWD: ', 1)
        self.assertRegex(user_part, r'^<viewer> ALL=\(<agent-accounts>\)$')
        self.assertEqual(command.split(), [command], 'no argument after the reader path')
        self.assertTrue(command.startswith('/') and command.endswith('/reader.py'))
        for forbidden in ('*', '?', '[', '-I', '-S', '--pid', '--hint', '--glitch-root', 'python', ',', '\\'):
            self.assertNotIn(forbidden, command)
        self.assertNotIn('*', line, 'sudo-rs refuses a wildcard in command arguments')
        self.assertEqual(self.load().sudoers_line('/usr/local/lib/tern-todo/reader', '/usr/bin/python3'), line)

    def test_installed_reader_is_mode_0755_with_the_fixed_interpreter_shebang(self):
        installer = self.load()
        with tempfile.TemporaryDirectory() as folder:
            prefix = str(Path(folder) / 'reader')
            with self.fake_tree(installer), mock.patch.object(installer.os, 'geteuid', lambda: 0), \
                    mock.patch.object(installer, 'location_is_safe', lambda path: True), \
                    mock.patch.object(installer.os, 'chown', lambda *a, **k: None), \
                    mock.patch.object(installer, '_read_source', lambda folder, rel: (Path(folder) / rel).read_bytes()), \
                    mock.patch.object(installer, '_root_dir', lambda path: os.makedirs(path, exist_ok=True)):
                result = installer.install(str(BIN), prefix, '/usr/bin/python3')
            for relative in result['files']:
                mode = stat.S_IMODE(os.stat(os.path.join(prefix, relative)).st_mode)
                self.assertEqual(mode, 0o755 if relative == 'reader.py' else 0o644, relative)
            installed = (Path(prefix) / 'reader.py').read_bytes()
            self.assertTrue(installed.startswith(b'#!/usr/bin/python3 -IS\n'))
            self.assertEqual(installed.split(b'\n', 1)[1], (BIN / 'reader.py').read_bytes().split(b'\n', 1)[1])
            self.assertEqual(result['files']['reader.py'], hashlib.sha256(installed).hexdigest())
            self.assertEqual(result['sudoers_line'], '<viewer> ALL=(<agent-accounts>) NOPASSWD: ' + prefix + '/reader.py')
            # the host's check accepts exactly this install and refuses a plain byte copy
            sys.path.insert(0, str(BIN))
            import watch
            self.assertTrue(watch.installed_reader_matches(Path(prefix), 'claude'))
            (Path(prefix) / 'reader.py').write_bytes((BIN / 'reader.py').read_bytes())
            self.assertFalse(watch.installed_reader_matches(Path(prefix), 'claude'))

    def test_installer_help_says_both_sudos_and_shows_no_argument_pattern(self):
        installer = self.load()
        text = installer.HELP.format(line=installer.sudoers_line('/usr/local/lib/tern-todo/reader'))
        self.assertIn('classic sudo and on sudo-rs', ' '.join(text.split()))
        self.assertNotIn('--pid [0-9]*', text)

    def test_with_shebang_replaces_only_the_first_line(self):
        installer = self.load()
        self.assertEqual(installer.with_shebang(b'#!/usr/bin/env python3\nprint(1)\n', '/usr/bin/python3'),
                         b'#!/usr/bin/python3 -IS\nprint(1)\n')
        for bad in (b'print(1)\n', b'#!x'):
            with self.assertRaises(installer.Refused):
                installer.with_shebang(bad, '/usr/bin/python3')

    def test_refuses_without_root_and_the_untrusted_source(self):
        installer = self.load()
        with self.assertRaisesRegex(installer.Refused, 'root'):
            installer.sources(str(BIN))  # the viewer's own plugin folder is never a trusted source
        if os.geteuid() != 0:
            with self.assertRaisesRegex(installer.Refused, 'root'):
                installer.install(str(BIN), '/nonexistent/tern-todo-reader', '/usr/bin/python3')
            result = subprocess.run([sys.executable, '-I', '-S', str(self.INSTALLER), '--source', str(BIN),
                                     '--prefix', '/nonexistent/x'], capture_output=True, text=True, timeout=20)
            self.assertEqual((result.returncode, json.loads(result.stdout)['ok']), (1, False))

    def fake_tree(self, installer, *, owner=0, modes=None, acl=(), links=()):
        """Patch lstat/listxattr so a path chain looks like the given owners, modes, ACLs and links."""
        modes = modes or {}
        real_lstat = os.lstat

        def lstat(path):
            info = real_lstat(path)
            path = str(path)
            mode = modes.get(path, 0o755)
            kind = stat.S_IFLNK if path in links else (stat.S_IFDIR if os.path.isdir(path) else stat.S_IFREG)
            return os.stat_result((kind | mode, info.st_ino, info.st_dev, 1, owner, 0, info.st_size, 0, 0, 0))

        def listxattr(path, follow_symlinks=True):
            return ['system.posix_acl_access'] if str(path) in acl else []
        return mock.patch.multiple(installer.os, lstat=lstat, listxattr=listxattr, create=True)

    def test_a_source_is_trusted_only_when_root_owned_unwritable_and_aclless_up_to_slash(self):
        installer = self.load()
        target = str(BIN / 'reader.py')
        with self.fake_tree(installer):
            self.assertTrue(installer.chain_is_trusted(target, False))
            self.assertEqual(installer.sources(str(BIN))[:4],
                             ['reader.py', 'plan_source.py', 'plan_outline.py', 'adapters/common.py'])
        with self.fake_tree(installer, owner=os.geteuid() or 1000):
            self.assertFalse(installer.chain_is_trusted(target, False), 'not root-owned')
        for label, kwargs in (('group-writable file', {'modes': {target: 0o664}}),
                              ('other-writable parent', {'modes': {str(BIN): 0o757}}),
                              ('group-writable top folder', {'modes': {str(ROOT.parent): 0o775}}),
                              ('ACL on a parent', {'acl': (str(ROOT),)}),
                              ('ACL on the file', {'acl': (target,)}),
                              ('a link in the chain', {'links': (str(ROOT),)})):
            with self.subTest(label), self.fake_tree(installer, **kwargs):
                self.assertFalse(installer.chain_is_trusted(target, False))
                with self.assertRaises(installer.Refused):
                    installer._read_source(str(BIN), 'reader.py')

    def test_only_a_fixed_list_of_files_is_ever_copied(self):
        installer = self.load()
        with self.fake_tree(installer):
            listed = installer.sources(str(BIN))
        self.assertEqual(listed, [*installer.FIXED, *(f'adapters/{n}.py' for n in installer.ADAPTERS)])
        on_disk = sorted(p.stem for p in (BIN / 'adapters').glob('*.py') if p.stem not in ('common', '__init__'))
        self.assertEqual(sorted(installer.ADAPTERS), on_disk, 'a new adapter must be added to ADAPTERS')
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'adapters').mkdir()
            (Path(folder) / 'adapters' / 'planted.py').write_text('raise SystemExit\n')
            with self.fake_tree(installer):
                self.assertNotIn('adapters/planted.py', installer.sources(folder))

    def test_location_must_be_root_owned(self):
        installer = self.load()
        self.assertFalse(installer.location_is_safe(str(self.INSTALLER)))  # the viewer's own plugin copy
        self.assertFalse(installer.location_is_safe('/nonexistent/file'))
        with self.assertRaises(installer.Refused):
            installer.check_arguments('/a b', '/usr/bin/python3')
        with self.assertRaises(installer.Refused):
            installer.check_arguments('/usr/local/lib/x', 'python3')

    def test_the_installer_has_no_approved_folder_road(self):
        installer = self.load()
        self.assertFalse(hasattr(installer, 'check_trusted_roots'))
        self.assertNotIn('trusted', installer.USAGE)
        self.assertEqual(installer.main(['--source', str(BIN), '--trusted-glitch-root', '/opt/glitch']), 1)
        with tempfile.TemporaryDirectory() as folder:
            prefix = str(Path(folder) / 'reader')
            with self.fake_tree(installer), mock.patch.object(installer.os, 'geteuid', lambda: 0), \
                    mock.patch.object(installer, 'location_is_safe', lambda path: True), \
                    mock.patch.object(installer.os, 'chown', lambda *a, **k: None), \
                    mock.patch.object(installer, '_read_source', lambda folder, rel: (Path(folder) / rel).read_bytes()), \
                    mock.patch.object(installer, '_root_dir', lambda path: os.makedirs(path, exist_ok=True)):
                result = installer.install(str(BIN), prefix, '/usr/bin/python3')
                self.assertNotIn('trusted_roots.json', result['files'])
                self.assertFalse((Path(prefix) / 'trusted_roots.json').exists())

    def test_install_removes_a_leftover_trusted_roots_file_and_records_it(self):
        installer = self.load()
        with tempfile.TemporaryDirectory() as folder:
            prefix = str(Path(folder) / 'reader')
            os.makedirs(prefix)
            leftover = Path(prefix) / 'trusted_roots.json'
            leftover.write_text('{"roots": ["/opt/glitch"]}')
            with self.fake_tree(installer), mock.patch.object(installer.os, 'geteuid', lambda: 0), \
                    mock.patch.object(installer, 'location_is_safe', lambda path: True), \
                    mock.patch.object(installer.os, 'chown', lambda *a, **k: None), \
                    mock.patch.object(installer, '_read_source', lambda folder, rel: (Path(folder) / rel).read_bytes()), \
                    mock.patch.object(installer, '_root_dir', lambda path: os.makedirs(path, exist_ok=True)):
                result = installer.install(str(BIN), prefix, '/usr/bin/python3')
                self.assertFalse(leftover.exists())
                self.assertEqual(result['removed'], ['trusted_roots.json'])
                again = installer.install(str(BIN), prefix, '/usr/bin/python3')
                self.assertEqual(again['removed'], [])

    def test_todo_py_no_longer_installs_anything(self):
        result = subprocess.run([sys.executable, '-I', str(BIN / 'todo.py'), 'install-reader'],
                                capture_output=True, text=True, timeout=20)
        out = json.loads(result.stdout)
        self.assertEqual((result.returncode, out['ok']), (1, False))
        self.assertIn('install_reader.py', out['error'])
        text = (BIN / 'todo.py').read_text()
        self.assertNotIn('def install_reader', text)
        self.assertNotIn('os.chown', text)


class AgentDirectoryReadTest(unittest.TestCase):
    def test_session_catalogs_do_not_list_through_a_linked_directory(self) -> None:
        sys.path.insert(0, str(BIN / 'adapters'))
        import agy
        import claude
        import codex
        import grok
        import kimi
        import muse

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            catalog = root / 'catalog'
            catalog.mkdir()
            link = root / 'linked-catalog'
            link.symlink_to(catalog, target_is_directory=True)
            (catalog / 'locks' / 'sessions').mkdir(parents=True)
            (catalog / 'thread-writer-locks').mkdir()
            (catalog / 'presence').mkdir()
            (catalog / 'sessions').mkdir()
            (catalog / 'tasks').mkdir()
            view = mock.Mock()
            view.locks.return_value = [{'pid': 42, 'kind': 'FLOCK', 'mode': 'WRITE', 'dev': '00:01', 'inode': 1}]

            def claude_tasks() -> None:
                with contextlib.suppress(claude.common.FormatChanged):
                    claude._read_tasks(link / 'tasks', link, claude.common.Limits())

            lookups = {
                'agy': lambda: agy._presence_flocks(link, view, 42),
                'claude transcripts': lambda: claude._find_transcript(link, SID, None),
                'claude tasks': claude_tasks,
                'codex': lambda: codex._locked_thread_ids({'pid': 42}, view, link / 'thread-writer-locks'),
                'grok': lambda: grok._session_dir(link, SID, None),
                'kimi locks': lambda: kimi._locks(link),
                'kimi sessions': lambda: kimi._session_dir(link, SID),
                'muse': lambda: list(muse._scan_lock_files(link / 'sessions')),
            }
            for name, lookup in lookups.items():
                with self.subTest(name=name), mock.patch('os.scandir', wraps=os.scandir) as scan, \
                        mock.patch('os.listdir', wraps=os.listdir) as listing:
                    lookup()
                    scan.assert_not_called()
                    listing.assert_not_called()


class CodexAdapterTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(BIN / 'adapters'))
        import codex
        self.codex = codex
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-codex-')
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()

    PLAN = '/opt/plans/probe-plan.md'

    def shell(self, command, name='shell'):
        return {'type': 'response_item', 'payload': {'type': 'function_call', 'name': name,
                                                     'arguments': json.dumps({'command': command})}}

    def test_a_command_that_only_prints_the_path_is_not_a_touch(self):
        for command in (['bash', '-lc', f'echo {self.PLAN}'], f'printf "%s" {self.PLAN}', ['ls', self.PLAN],
                        f'echo seen > {self.PLAN}', ['echo', self.PLAN]):
            with self.subTest(command=command):
                self.assertEqual(self.codex._touches(self.shell(command)), [])

    def test_only_an_argv_list_or_a_patch_is_structured_evidence_of_a_touch(self):
        for command in (['cat', self.PLAN], ['sed', '-n', '1p', self.PLAN], ['sed', '-e', 's/x/y/', self.PLAN],
                        ['head', '-n', '5', self.PLAN], ['tail', self.PLAN], ['vim', self.PLAN],
                        ['/usr/bin/less', self.PLAN], ['awk', '{print}', self.PLAN]):
            with self.subTest(command=command):
                self.assertEqual(self.codex._touches(self.shell(command)), [self.PLAN])
        patch = {'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': 'apply_patch',
                                                      'input': f'*** Begin Patch\n*** Update File: {self.PLAN}\n*** End Patch'}}
        self.assertEqual(self.codex._touches(patch), [self.PLAN])

    def test_shell_text_is_never_parsed_so_it_never_counts(self):
        plan = self.PLAN
        for command in (['bash', '-lc', f'cat {plan}'], ['bash', '-lc', f"sed -n '1p' {plan}"],
                        ['sh', '-c', f'echo a && cat {plan}'], f'cat {plan}', f'echo a && cat {plan}',
                        f'echo x\ncat {plan}', f'sed -e s/x/y/ {plan}', f'cat "{plan}"',
                        f'echo \\; cat {plan}', ['bash', '-lc', f'echo \\; cat {plan}'],
                        f"echo '&&' cat {plan}", f'echo "&&" cat {plan}', f'cat\necho {plan}'):
            with self.subTest(command=command):
                self.assertEqual(self.codex._touches(self.shell(command)), [])

    def test_a_program_operand_is_not_a_file_operand(self):
        for command in (['sed', self.PLAN], ['sed', '-n', self.PLAN], ['awk', self.PLAN]):
            with self.subTest(command=command):
                self.assertEqual(self.codex._touches(self.shell(command)), [])
        self.assertFalse(hasattr(self.codex, '_tokens'), 'the shell lexer is gone')

    def test_an_option_value_is_not_a_plan_file_operand(self) -> None:
        for command in (['nl', '-s', self.PLAN, '/work/notes.txt'],
                        ['less', '-P', self.PLAN, '/work/notes.txt']):
            with self.subTest(command=command):
                self.assertEqual(self.codex._touches(self.shell(command)), [])

    def make_db(self, folder: Path, rows: list[tuple], keep_open: bool = False):
        folder.mkdir(parents=True, exist_ok=True)
        import sqlite3
        connection = sqlite3.connect(folder / 'state_5.sqlite')
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT)')
        connection.executemany('INSERT INTO threads VALUES (?,?,?)', rows)
        connection.commit()
        if keep_open:
            return connection  # the rows stay in the -wal file
        connection.close()
        return None

    WRITER = ("import sqlite3, sys\nc = sqlite3.connect(sys.argv[1])\nc.execute('PRAGMA journal_mode=WAL')\n"
              "c.execute('CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT)')\n"
              "c.execute(\"INSERT INTO threads VALUES ('t1', '/x/rollout.jsonl', '/work')\")\nc.commit()\n"
              "if sys.argv[2] == 'ckpt':\n    c.execute('PRAGMA wal_checkpoint(TRUNCATE)')\n"
              "print('ready', flush=True)\nsys.stdin.read()\n")

    def writer_process(self, root: Path, mode: str):
        """A separate process that holds the WAL writer open (so the -wal and -shm files stay)."""
        root.mkdir(parents=True, exist_ok=True)
        process = subprocess.Popen([sys.executable, '-I', '-c', self.WRITER, str(root / 'state_5.sqlite'), mode],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (process.stdin.close(), process.wait(timeout=10), process.stdout.close()))
        self.assertEqual(process.stdout.readline().strip(), 'ready')
        return process

    def test_wal_rows_are_read_through_the_checked_descriptors(self):
        root = self.tmp / '.codex'
        self.writer_process(root, 'keep')  # the rows are only in the -wal file, held by another process
        self.assertTrue((root / 'state_5.sqlite-wal').stat().st_size > 0)
        self.assertEqual(self.codex._thread_rows(root / 'state_5.sqlite', root, ['t1']),
                         {'t1': ('/x/rollout.jsonl', '/work')})

    def test_a_wal_swapped_while_opening_is_refused(self):
        root = self.tmp / '.codex'
        self.writer_process(root, 'ckpt')  # rows are in the main file; an empty -wal stays beside it
        self.assertTrue((root / 'state_5.sqlite-wal').exists())
        decoy = self.tmp / 'decoy-wal'
        decoy.write_bytes(b'x' * 4096)
        real_connect, done = sqlite3_connect(), []

        def hook(*args, **kwargs):
            if not done:
                done.append(1)
                os.replace(decoy, root / 'state_5.sqlite-wal')
            return real_connect(*args, **kwargs)
        with mock.patch('sqlite3.connect', hook), self.assertRaises(Exception):
            self.codex._thread_rows(root / 'state_5.sqlite', root, ['t1'])
        self.assertTrue(done)

    def test_a_wal_symlink_is_refused(self):
        root = self.tmp / '.codex'
        self.make_db(root, [('t1', '/x/r.jsonl', '/w')])
        (self.tmp / 'real-wal').write_bytes(b'')
        (root / 'state_5.sqlite-wal').symlink_to(self.tmp / 'real-wal')
        with self.assertRaises(OSError):
            self.codex._thread_rows(root / 'state_5.sqlite', root, ['t1'])

    def test_a_swapped_sidecar_renamed_after_the_query_is_still_refused(self):
        root = self.tmp / '.codex'
        self.writer_process(root, 'ckpt')
        decoy = self.tmp / 'decoy-wal'
        decoy.write_bytes(b'x' * 4096)
        real_connect = sqlite3_connect()

        class Proxy:
            def __init__(self, inner):
                self.inner, self.calls = inner, 0

            def execute(self, *args):
                self.calls += 1
                if self.calls == 1:
                    os.replace(decoy, root / 'state_5.sqlite-wal')  # SQLite will open this inode
                result = self.inner.execute(*args)
                if self.calls == 2:
                    os.rename(root / 'state_5.sqlite-wal', root / 'renamed.bin')  # its name no longer says "sqlite"
                return result

            def close(self):
                self.inner.close()
        with mock.patch('sqlite3.connect', lambda *a, **k: Proxy(real_connect(*a, **k))), \
                self.assertRaises(ValueError):
            self.codex._thread_rows(root / 'state_5.sqlite', root, ['t1'])

    def test_any_descriptor_that_appears_must_be_a_checked_file(self):
        keep = self.tmp / 'main.db'
        keep.write_bytes(b'a')
        other = self.tmp / 'other.bin'
        other.write_bytes(b'b')
        before = self.codex._open_fds()
        main_fd = os.open(keep, os.O_RDONLY)
        self.addCleanup(lambda: os.close(main_fd))
        checked = [os.fstat(main_fd)]
        self.assertTrue(self.codex._only_checked_files_opened(before, checked))
        stray = os.open(other, os.O_RDONLY)  # a name that does not start with state_5.sqlite, any name at all
        self.addCleanup(lambda: os.close(stray))
        self.assertFalse(self.codex._only_checked_files_opened(before, checked))

    def test_the_database_swapped_while_opening_is_never_read(self):
        root = self.tmp / '.codex'
        self.make_db(root, [('good', '/x/good.jsonl', '/work')])
        decoy = self.tmp / 'decoy'
        self.make_db(decoy, [('evil', '/x/evil.jsonl', '/etc')])
        real_connect, done = sqlite3_connect(), []

        def hook(*args, **kwargs):
            if not done:
                done.append(1)
                os.replace(decoy / 'state_5.sqlite', root / 'state_5.sqlite')
            return real_connect(*args, **kwargs)
        with mock.patch('sqlite3.connect', hook):
            try:
                rows = self.codex._thread_rows(root / 'state_5.sqlite', root, ['good', 'evil'])
            except Exception:  # noqa: BLE001 - refusing is the correct outcome
                return
        self.assertNotIn('evil', rows)

    def test_a_symlinked_database_or_codex_folder_is_refused(self):
        root = self.tmp / '.codex'
        self.make_db(self.tmp / 'real', [('t1', '/x/r.jsonl', '/w')])
        root.mkdir()
        (root / 'state_5.sqlite').symlink_to(self.tmp / 'real' / 'state_5.sqlite')
        with self.assertRaises(OSError):
            self.codex._thread_rows(root / 'state_5.sqlite', root, ['t1'])


def sqlite3_connect():
    import sqlite3
    return sqlite3.connect


class AgyAdapterTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(BIN / 'adapters'))
        import agy
        import common
        self.agy, self.common = agy, common
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-agy-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def planner(self, steps, present=True):
        args = {'steps': steps} if present else {}
        return {'type': 'PLANNER_RESPONSE', 'source': 'MODEL',
                'tool_calls': [{'name': 'update_steps', 'args': args}]}

    def read(self, records):
        transcript = self.root / 'transcript.jsonl'
        transcript.write_text(''.join(json.dumps(r) + '\n' for r in records))
        return self.agy.read({'files': {'root': str(self.root), 'transcript': str(transcript)}}, None,
                             self.common.Limits())

    GOOD = json.dumps([{'status': 'in_progress', 'title': 'older list'}])

    def test_a_latest_update_steps_with_null_or_non_string_steps_is_format_changed(self):
        for bad in (None, 7, {'a': 1}, 'not json'):
            with self.subTest(steps=bad):
                out = self.read([self.planner(self.GOOD), self.planner(bad)])
                self.assertEqual((out['todo_status'], out['todos']), ('format_changed', []))

    def test_a_valid_later_list_clears_the_drift_and_an_absent_call_keeps_the_older_list(self):
        out = self.read([self.planner(None), self.planner(self.GOOD)])
        self.assertEqual((out['todo_status'], [t['text'] for t in out['todos']]), ('ok', ['older list']))
        out = self.read([self.planner(self.GOOD), {'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'tool_calls': []}])
        self.assertEqual(out['todo_status'], 'ok')


AGY_DERIVED = TESTS / 'adapters' / 'agy' / 'derived'  # real agy 1.5.22 captures, trimmed (PROVENANCE.md)


def agy_records(name: str) -> list[dict]:
    return [json.loads(line) for line in (AGY_DERIVED / name).read_text().splitlines()]


class AgyCaptureTest(unittest.TestCase):
    """Mid-sentence /glitch-execute and the plan-touch fields, from a real agy capture (SKILLS-360 CP6, F3)."""

    def setUp(self):
        sys.path.insert(0, str(BIN / 'adapters'))
        import agy
        import common
        self.agy, self.common = agy, common
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-agy-cap-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def read(self, records):
        transcript = self.root / 'transcript.jsonl'
        transcript.write_text(''.join(json.dumps(r) + '\n' for r in records))
        return self.agy.read({'files': {'root': str(self.root), 'transcript': str(transcript)}}, None,
                             self.common.Limits())

    @staticmethod
    def user(text, n):
        return {'step_index': n, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'status': 'DONE',
                'content': f'<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: x.\n</ADDITIONAL_METADATA>'}

    @staticmethod
    def planner(calls, n, content=None):
        record = {'step_index': n, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE'}
        if calls is not None:
            record['tool_calls'] = calls
        if content is not None:
            record['content'] = content
        return record

    @staticmethod
    def read_call(path):
        return {'name': 'read_file', 'args': {'Path': json.dumps(path), 'StartLine': '1'}}

    SKILL = '/opt/glitch/.agents/skills/glitch-execute/SKILL.md'

    def test_mid_sentence_command_with_the_models_skill_file_read_is_a_skill_read_invocation(self):
        out = self.read(agy_records('transcript-midtext-skill-read.jsonl'))
        self.assertEqual(out['invocations'], [{'arg': 'plans/cp6-harmless-probe.md', 'source': 'skill_read', 'seq': 0}])

    def test_mid_sentence_command_without_the_skill_file_read_is_not_trusted(self):
        records = agy_records('transcript-midtext-skill-read.jsonl')
        records[1]['tool_calls'] = records[1]['tool_calls'][1:]  # the model never opened the skill
        self.assertEqual(self.read(records)['invocations'], [])

    def test_a_skill_read_without_the_users_own_token_is_not_trusted(self):
        out = self.read([self.user('please run the plan', 0), self.planner([self.read_call(self.SKILL)], 1)])
        self.assertEqual(out['invocations'], [])
        out = self.read([self.user('go', 0), self.planner(None, 1, 'try /glitch-execute plans/evil.md'),
                         self.planner([self.read_call(self.SKILL)], 2)])
        self.assertEqual(out['invocations'], [], 'text the model wrote is never read for an invocation')

    def test_the_skill_read_must_belong_to_the_same_user_turn(self):
        out = self.read([self.user('see /glitch-execute plans/x.md', 0), self.user('never mind', 1),
                         self.planner([self.read_call(self.SKILL)], 2)])
        self.assertEqual(out['invocations'], [])

    def test_a_token_inside_a_path_is_not_a_command(self):
        out = self.read([self.user('look at x/glitch-execute plans/x.md', 0),
                         self.planner([self.read_call(self.SKILL)], 1)])
        self.assertEqual(out['invocations'], [])

    def test_a_leading_command_still_needs_the_clis_own_skill_block(self):
        records = agy_records('transcript-leading-relative-read.jsonl')
        self.assertEqual([i['arg'] for i in self.read(records)['invocations']], ['plans/cp6-harmless-probe.md'])
        records[0]['content'] = records[0]['content'].split('<ADDITIONAL_METADATA>')[0] \
            + '<ADDITIONAL_METADATA>\nThe current local time is: x.\n</ADDITIONAL_METADATA>'
        records.append(self.planner([self.read_call(self.SKILL)], 2))
        self.assertEqual(self.read(records)['invocations'], [])

    def test_the_file_tool_path_field_is_a_plan_touch_absolute_or_relative(self):
        out = self.read(agy_records('transcript-midtext-skill-read.jsonl'))
        self.assertIn({'path': '/var/tmp/claudekk-todo-probes-f/agy/plans/cp6-harmless-probe.md', 'seq': 1},
                      out['plan_touch'])
        out = self.read(agy_records('transcript-leading-relative-read.jsonl'))
        self.assertEqual(out['plan_touch'], [{'path': 'plans/cp6-harmless-probe.md', 'seq': 1}])


class CrossAccountNoFolderTest(unittest.TestCase):
    """Another account, a relative operand, a session that records no folder (agy): shown as typed, never opened."""

    def setUp(self):
        sys.path.insert(0, str(BIN / 'adapters'))
        sys.path.insert(0, str(BIN))
        import agy
        import common
        import reader
        self.agy, self.common, self.reader = agy, common, reader
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-nofolder-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def agy_session(self, name):
        transcript = self.root / 'transcript.jsonl'
        transcript.write_text(''.join(json.dumps(r) + '\n' for r in agy_records(name)))
        return self.agy.read({'files': {'root': str(self.root), 'transcript': str(transcript)}}, None,
                             self.common.Limits())

    UNCONFIRMED = {'status': 'unconfirmed', 'path': 'plans/cp6-harmless-probe.md',
                   'label': 'Requested in the prompt', 'view': None}

    def test_an_agy_capture_without_a_folder_is_shown_as_typed_across_accounts(self):
        for name in ('transcript-leading-relative-read.jsonl', 'transcript-midtext-skill-read.jsonl'):
            session = self.agy_session(name)
            plan = self.reader.plan_section(session['invocations'], session['plan_touch'], None, None, restrict=True)
            self.assertEqual(plan, self.UNCONFIRMED, name)

    def test_the_same_capture_under_the_owners_own_account_is_not_unconfirmed(self):
        session = self.agy_session('transcript-leading-relative-read.jsonl')
        plan = self.reader.plan_section(session['invocations'], session['plan_touch'], None, None, restrict=False)
        self.assertNotEqual(plan['status'], 'unconfirmed')

    def test_an_absolute_operand_without_a_folder_stays_unresolved_across_accounts(self):
        plan = self.reader.plan_section([{'arg': '/opt/glitch/plans/x.md', 'source': 'user_command', 'seq': 0}],
                                        [], None, None, restrict=True)
        self.assertEqual(plan['status'], 'unresolved')

    def test_the_unconfirmed_path_passes_the_resolvers_lexical_checks_else_none(self):
        for typed in ('yesterday', 'plans/x.txt', 'plans/../x.md', 'a\x07b.md', '   ', 'x' * 4100 + '.md', '.md'):
            for source in ('skill_read', 'user_command'):
                plan = self.reader.plan_section([{'arg': typed, 'source': source, 'seq': 0}], [], None, None,
                                                restrict=True)
                self.assertEqual(plan, {'status': 'none', 'path': None, 'label': None, 'view': None},
                                 (typed[:20], source))
        ok = self.reader.plan_section([{'arg': 'PLANS/x.MD', 'source': 'user_command', 'seq': 0}], [], None, None,
                                      restrict=True)
        self.assertEqual(ok['status'], 'unconfirmed')

    def test_nothing_is_opened_for_an_unconfirmed_path(self):
        with mock.patch('os.open', side_effect=AssertionError('opened')):
            plan = self.reader.plan_section([{'arg': 'plans/x.md', 'source': 'user_command', 'seq': 0}], [], None,
                                            None, restrict=True)
        self.assertEqual(plan['status'], 'unconfirmed')

    def test_the_approved_folder_road_is_gone(self):
        for name in ('proc_cwd', 'load_trusted_roots', 'TRUSTED_ROOTS', 'MAX_TRUSTED'):
            self.assertFalse(hasattr(self.reader, name), name)
        self.assertNotIn('trusted_roots', (BIN / 'reader.py').read_text())
        self.assertNotIn('CWD_FROM_PROC', (BIN / 'reader.py').read_text())


class SafeJoinTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(BIN / 'adapters'))
        import common
        self.join = common.safe_join

    def test_joins_below_the_cwd(self):
        self.assertEqual(self.join('/a/b', 'x/y.md'), '/a/b/x/y.md')
        self.assertEqual(self.join('/a/b', './x'), '/a/b/x')
        self.assertEqual(self.join('/a/b', '/a/b/x.md'), '/a/b/x.md')

    def test_refuses_what_could_leave_the_cwd_or_is_not_a_path(self):
        for cwd, rel in (('', 'x'), ('rel', 'x'), (None, 'x'), ('/a', ''), ('/a', '../x'), ('/a', 'x/../y'),
                         ('/a/..', 'x'), ('/a', 'http://h/x'), ('/a', 'file:x'), ('/a', 'x\0y'), ('/a', 'x\ny'),
                         ('/a', '/etc/passwd'), ('/a', '/a'), ('/a', '//etc/x'), ('/a', 7), ('/a', '.')):
            with self.subTest(cwd=cwd, rel=rel):
                self.assertIsNone(self.join(cwd, rel))


if __name__ == '__main__':
    unittest.main()
