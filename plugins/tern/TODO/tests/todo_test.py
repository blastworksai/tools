"""Interactive source/CLI/SSH boundaries. Blastworks.ai, COMMANDER-993."""
import copy
import ctypes
import gc
import json
import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
READER = ROOT/'bin/todo.py'
sys.path.insert(0, str(READER.parent))
import process_identity


def reader_module():
    spec = importlib.util.spec_from_file_location('todo_reader_contract', READER)
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    return reader


def write_glitch_fixture(root: Path) -> Path:
    root = root.resolve()
    for relative in ('.claude/scripts/plan_check.py', '.claude/skills/glitch-execute/SKILL.md'):
        marker = root / relative
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('disposable Glitch fixture\n', encoding='utf-8')
    plans = root / 'plans'
    (plans / 'archive').mkdir(parents=True)
    return plans


def plan(plan_id='plan-123456abcdef', state='pending'):
    return {'schema': 1, 'plan_id': plan_id, 'title': 'Interactive task',
            'current': 'cp1' if state in ('active', 'blocked') else None,
            'checkpoints': [{'id': 'cp1', 'text': 'Prove the outcome', 'state': state,
                             **({'reason': 'Waiting for owner approval'} if state == 'blocked' else {})}]}


def bounded_non_ascii_plan():
    checkpoints = []
    for index in range(30):
        stem = f'c{index}'
        identifier = stem + 'x' * (40-len(stem))
        checkpoints.append({'id': identifier, 'text': '\U0001f600'*240,
                            'state': 'blocked', 'reason': '\U0001f600'*400})
    return {'schema': 1, 'plan_id': 'plan-ffffffffffff', 'title': '\U0001f600'*160,
            'current': checkpoints[0]['id'], 'checkpoints': checkpoints}


def write_plan(path, value, *, large=False):
    # Estate prose is untouched; only the deliberate explicit block is interpreted.
    history = 'Fictional history\n' + 'x' * 2_000_000 + '\n' if large else ''
    path.write_text(history + '# Interactive task\n## Progress\n3 Nov: initial discussion.\n'
                    '## START HERE — next action\nFollow the agreed task.\n'
                    '<!-- TERN-SESSION:START -->\n```json\n'+json.dumps(value)+'\n```\n<!-- TERN-SESSION:END -->\n',
                    encoding='utf-8')


class PlanCatalogContract(unittest.TestCase):
    def test_picker_lists_only_readable_checkpoint_plans_in_the_selected_host_root(self) -> None:
        reader = reader_module()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            plans = write_glitch_fixture(root)
            direct = plans / 'Plan with spaces.md'
            archive = plans / 'archive' / 'Old plan.md'
            write_plan(direct, plan(), large=True)
            write_plan(archive, plan('plan-234567abcdef'))
            (plans / 'legacy.md').write_text('# No checkpoint block', encoding='utf-8')
            outside = root / 'outside.md'
            write_plan(outside, plan('plan-999999999999'))
            if os.name != 'nt':
                (plans / 'escape.md').symlink_to(outside)
            with patch.dict(os.environ, {'GLITCH_ROOT': ''}):
                catalog = reader.list_plans(plans)
            self.assertEqual(Path(catalog['root']), root)
            self.assertEqual([(Path(item['path']), item['plan_id']) for item in catalog['plans']],
                             [(direct, 'plan-123456abcdef'), (archive, 'plan-234567abcdef')])
            with self.assertRaisesRegex(ValueError, 'canonical plan area'):
                reader.resolve_execute_plan(root, str(outside))
            with patch.dict(os.environ, {'GLITCH_ROOT': str(root)}), patch.object(reader, 'CATALOG_BYTES', 1024):
                limited = reader.list_plans(plans)
            self.assertTrue(limited['truncated'])
            self.assertEqual([Path(item['path']) for item in limited['plans']], [archive])


class SourceContract(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='interactive-plan-')
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)
        self.path = self.base/'PLAN with spaces.md'
        write_plan(self.path, plan())

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, '-I', str(READER), *map(str, args)],
                              capture_output=True, text=True, timeout=6, env=env)

    def test_explicit_block_reads_without_tern_and_never_writes_the_plan(self):
        write_plan(self.path, plan(), large=True)
        before = self.path.read_bytes()
        result = self.cli('source', '--plan', self.path)
        self.assertEqual((result.returncode, json.loads(result.stdout)['plan']), (0, plan()))
        self.assertEqual(self.path.read_bytes(), before)

    def test_installed_helper_membership_is_never_written(self):
        installed = self.base/'installed helpers'
        installed.mkdir()
        before = {}
        for name in ('todo.py', 'plan_source.py', 'process_identity.py'):
            before[name] = (READER.parent/name).read_bytes()
            (installed/name).write_bytes(before[name])
        # Deliberately omit -B: the public entrypoint owns its read-only policy.
        result = subprocess.run(
            [sys.executable, '-I', str(installed/'todo.py'), 'source', '--plan', str(self.path)],
            capture_output=True, text=True, timeout=6)
        self.assertEqual((result.returncode, json.loads(result.stdout)['plan']), (0, plan()))
        after = {str(path.relative_to(installed)): path.read_bytes()
                 for path in installed.rglob('*') if path.is_file()}
        self.assertEqual(after, before)

    def test_crlf_plan_reads_without_changing_identity_or_source_bytes(self):
        before = self.path.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        self.path.write_bytes(before)
        result = self.cli('source', '--plan', self.path)
        self.assertEqual((result.returncode, json.loads(result.stdout).get('plan'), self.path.read_bytes()),
                         (0, plan(), before))

    def test_strict_utf8_crlf_and_markers_cross_chunk_boundaries(self):
        reader = reader_module()
        value = {**plan(), 'title': 'Fictional café 📋'}
        block = (reader.START + '\r\n```json\r\n' + json.dumps(value, ensure_ascii=False)
                 + '\r\n```\r\n' + reader.END).encode('utf-8')
        before = b'z' * 70_006 + b'\r\n' + block + b'\r\n'
        self.path.write_bytes(before)
        with patch.object(sys.modules['plan_source'], 'SCAN_CHUNK_BYTES', 7):
            self.assertEqual(reader.read_plan(self.path), value)
        self.path.write_bytes(before + b'\xf0\x9f')
        bad = self.cli('source', '--plan', self.path)
        self.assertIn('utf-8', json.loads(bad.stdout)['error'])

    def test_late_duplicate_and_oversize_payload_fail_as_malformed(self):
        reader = reader_module()
        original = self.path.read_bytes()
        self.path.write_bytes(original + b'x' * 2_000_000 + b'\n' + reader.START.encode())
        with self.assertRaisesRegex(reader.InvalidCheckpointBlock, 'one explicit'):
            reader.read_plan(self.path)
        self.path.write_bytes(reader.END.encode() + b'\n' + reader.START.encode())
        with self.assertRaisesRegex(reader.InvalidCheckpointBlock, 'out of order'):
            reader.read_plan(self.path)
        self.path.write_bytes(reader.START.encode() + b' ' * 1_048_577 + reader.END.encode())
        with self.assertRaisesRegex(reader.InvalidCheckpointBlock, 'block exceeds 1 MiB'):
            reader.read_plan(self.path)

    def test_schema_failure_and_cli_usage_are_errors_not_stop_continuations(self):
        write_plan(self.path, plan(state='blocked'))
        value = plan(state='blocked')
        del value['checkpoints'][0]['reason']
        write_plan(self.path, value)
        self.assertEqual(self.cli('source', '--plan', self.path).returncode, 1)
        self.assertEqual(self.cli('source', '--mistyped').returncode, 1)
        self.assertEqual(self.cli('unrecognized').returncode, 1)

    def ssh_fixture(self, legacy=False):
        binary = self.base/'ssh'
        record = self.base/'ssh-argv.json'
        guard = "if any(arg.startswith('ForkAfterAuthentication=') for arg in sys.argv): sys.exit(255)\n" if legacy else ''
        binary.write_text('#!'+sys.executable+'\nimport subprocess,sys,shlex,json\n'+guard+
                          'from pathlib import Path\n'
                          'Path('+repr(str(record))+').write_text(json.dumps(sys.argv[1:]))\n'
                          'r=subprocess.run(shlex.split(sys.argv[-1]),input=sys.stdin.read(),text=True,capture_output=True)\n'
                          'sys.stdout.write(r.stdout); sys.exit(r.returncode)\n')
        binary.chmod(0o700)
        return record, dict(os.environ, PATH=str(self.base)+os.pathsep+os.environ['PATH'])

    def test_ssh_command_preserves_path_boundaries_and_sends_only_the_reader(self):
        record, env = self.ssh_fixture()
        result = self.cli('source', '--plan', self.path, '--ssh', 'reviewed-test', env=env)
        self.assertEqual((result.returncode, json.loads(result.stdout)['plan']), (0, plan()))
        self.assertEqual(self.cli('source', '--plan', self.path, '--ssh', 'seat-agent').returncode, 1)

    def test_option_destination_is_rejected_before_any_ssh_process(self):
        record, env = self.ssh_fixture()
        result = self.cli('source', '--plan', self.path, '--ssh=-Ex@host', env=env)
        self.assertEqual((result.returncode, record.exists()), (1, False))

    def test_ssh_requires_existing_trust_and_separates_options_from_destination(self):
        record, env = self.ssh_fixture()
        self.cli('source', '--plan', self.path, '--ssh', 'reviewed-test', env=env)
        argv = json.loads(record.read_text())
        self.assertIn('StrictHostKeyChecking=yes', argv)
        self.assertIn('UpdateHostKeys=no', argv)
        self.assertEqual(argv[-3:-1], ['--', 'reviewed-test'])

    @unittest.skipUnless(shutil.which('ssh'), 'OpenSSH-specific: requires ssh -G')
    def test_openssh_disables_forwarding_and_connection_sharing_despite_config(self):
        # Resolve the exact production argv against an adverse, synthetic config;
        # OpenSSH -G performs no connection and reads no personal SSH configuration.
        record, env = self.ssh_fixture()
        self.cli('source', '--plan', self.path, '--ssh', 'reviewed-test', env=env)
        config = self.base/'ssh.conf'
        config.write_text('Host reviewed-test\n HostName 192.0.2.1\n ForwardAgent yes\n ForwardX11 yes\n ControlMaster auto\n ControlPath /synthetic/shared-socket\n PermitLocalCommand yes\n GSSAPIDelegateCredentials yes\n')
        argv = json.loads(record.read_text())
        result = subprocess.run([shutil.which('ssh'), '-G', '-F', str(config), *argv],
                                capture_output=True, text=True, check=True, timeout=4)
        effective = dict(line.split(' ', 1) for line in result.stdout.splitlines() if ' ' in line)
        self.assertEqual((effective['forwardagent'], effective['forwardx11'], effective['permitlocalcommand'], effective['gssapidelegatecredentials']), ('no', 'no', 'no', 'no'))
        self.assertEqual(effective['controlmaster'], 'false')
        self.assertNotIn('controlpath', effective)

    def test_remote_plan_failure_preserves_the_actionable_source_error(self):
        record, env = self.ssh_fixture()
        self.path.write_text('# A plan not yet deliberately adopted\n')
        result = self.cli('source', '--plan', self.path, '--ssh', 'reviewed-test', env=env)
        error = json.loads(result.stdout)['error']
        self.assertEqual((result.returncode, 'TERN-SESSION' in error), (1, True))

    def test_ssh_reader_transport_is_independent_of_non_utf8_parent_locale(self):
        record, env = self.ssh_fixture()
        spec = importlib.util.spec_from_file_location('todo_reader_contract', READER)
        reader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reader)
        # Model a Windows ANSI parent; the real child consumes UTF-8 source.
        with patch.dict(os.environ, env), patch('locale.getencoding', return_value='cp1252'):
            self.assertEqual(reader.read_ssh('reviewed-test', self.path), plan())

    def test_ssh_does_not_require_the_newer_backgrounding_config_keyword(self):
        record, env = self.ssh_fixture(legacy=True)
        result = self.cli('source', '--plan', self.path, '--ssh', 'reviewed-test', env=env)
        self.assertEqual((result.returncode, json.loads(result.stdout).get('plan')), (0, plan()))

    def test_ssh_accepts_padded_valid_non_ascii_checkpoint_envelope(self):
        reader = reader_module()
        value = bounded_non_ascii_plan()
        value['title'] = ' ' + value['title']
        value['checkpoints'][0]['text'] += '\t' * 1024
        value['checkpoints'][0]['reason'] = '\n' * 1024 + value['checkpoints'][0]['reason']
        self.assertEqual(reader.validate(value), value)
        write_plan(self.path, value)
        self.assertLessEqual(self.path.stat().st_size, reader.CHECKPOINT_BLOCK_BYTES)
        record, env = self.ssh_fixture()
        result = self.cli('source', '--plan', self.path, '--ssh', 'reviewed-test', env=env)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertEqual(json.loads(result.stdout)['plan'], value)
        encoded = (reader._source_envelope(value)+'\n').encode('utf-8')
        self.assertLessEqual(len(encoded), reader.SSH_RESPONSE_LIMIT)
        self.assertGreater(len(encoded), 65536)

    def test_ssh_rejects_one_byte_beyond_the_derived_protocol_ceiling(self):
        reader = reader_module()
        command = [sys.executable, '-c',
                   'import sys,time; sys.stdin.buffer.read(); '
                   'sys.stdout.buffer.write(b" " * int(sys.argv[1])); sys.stdout.flush(); time.sleep(20)',
                   str(reader.SSH_RESPONSE_LIMIT + 1)]
        # The child keeps its pipe open. The size refusal must arrive before
        # the ordinary timeout, without waiting to capture its output to EOF.
        with self.assertRaisesRegex(ValueError, 'SSH source unavailable'):
            reader._bounded_ssh_reply(command, READER.read_bytes())

    def test_ssh_timeout_is_visible_and_cleans_up_the_reader_process(self):
        reader = reader_module()
        command = [sys.executable, '-c', 'import time; time.sleep(20)']
        with patch.object(reader, 'SSH_READ_SECONDS', .1):
            with self.assertRaisesRegex(ValueError, 'SSH plan read timed out'):
                reader._bounded_ssh_reply(command, READER.read_bytes())

    def test_ssh_timeout_does_not_wait_for_inherited_stdout(self):
        reader = reader_module()
        started = self.base / 'descendant-ready'
        finished = self.base / 'descendant-finished'
        descendant = ('import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); '
                      'time.sleep(1.0); pathlib.Path(sys.argv[2]).touch()')
        command = [sys.executable, '-c', 'import subprocess,sys,time; '
                   'subprocess.Popen([sys.executable, "-c", *sys.argv[1:]]); time.sleep(2)',
                   descendant, str(started), str(finished)]
        began = time.monotonic()
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always', ResourceWarning)
                with patch.object(reader, 'SSH_READ_SECONDS', .2):
                    with self.assertRaisesRegex(ValueError, 'SSH plan read timed out'):
                        reader._bounded_ssh_reply(command, READER.read_bytes())
                elapsed = time.monotonic() - began
                gc.collect()
            self.assertTrue(started.exists(), 'descendant did not inherit the pipe before the deadline')
            self.assertLess(elapsed, .75, 'deadline waited for the inherited pipe to close')
            self.assertFalse([str(entry.message) for entry in caught if entry.category is ResourceWarning])
        finally:
            # The disposable descendant ends by itself. Wait for its completion
            # even if the assertion fails so this test does not leave work running.
            stop = time.monotonic() + 2
            while started.exists() and not finished.exists() and time.monotonic() < stop:
                time.sleep(.025)
            self.assertFalse(started.exists() and not finished.exists(), 'fixture descendant failed to finish')


class ProcessIdentityContract(unittest.TestCase):
    def test_linux_disappearance_is_definitively_ended(self):
        with patch('process_identity.sys.platform', 'linux'), \
                patch('process_identity.Path.read_text', side_effect=FileNotFoundError(2, 'missing')):
            with self.assertRaises(process_identity.ProcessEnded):
                process_identity.process(424242)

    def test_linux_permission_failure_remains_an_access_error(self):
        with patch('process_identity.sys.platform', 'linux'), \
                patch('process_identity.Path.read_text', side_effect=PermissionError(13, 'inspection denied')):
            with self.assertRaises(PermissionError):
                process_identity.process(424242)

    def snapshot_result(self, first_error, next_error):
        class Entry(ctypes.Structure):
            _fields_ = [('size', ctypes.c_uint32), ('pid', ctypes.c_uint32),
                        ('parent', ctypes.c_uint32)]
        kernel = Mock()
        kernel.CreateToolhelp32Snapshot.return_value = 91
        last_error = [0]
        def first(snapshot, pointer):
            last_error[0] = first_error or 0
            if first_error is not None: return 0
            pointer._obj.pid = 1
            pointer._obj.parent = 2
            return 1
        def next(snapshot, pointer):
            last_error[0] = next_error or 0
            return 0
        kernel.Process32FirstW.side_effect = first
        kernel.Process32NextW.side_effect = next
        with patch('process_identity.ctypes.get_last_error', side_effect=lambda: last_error[0], create=True):
            result = process_identity._windows_snapshot_parent(kernel, Entry, 42)
        kernel.CloseHandle.assert_called_once_with(91)
        return result

    def test_windows_first_and_next_enumeration_errors_are_retained(self):
        self.assertEqual(self.snapshot_result(5, None), (None, False, 5))
        self.assertEqual(self.snapshot_result(None, 5), (None, False, 5))
        self.assertEqual(self.snapshot_result(18, None), (None, True, None))

    def test_windows_omitted_live_process_and_enumeration_failure_are_unknown(self):
        errors = [(None, True, None, None), (None, False, 5, 87), (None, True, None, 5)]
        for arguments in errors:
            with self.subTest(arguments=arguments), patch('process_identity.ctypes.WinError', create=True,
                                                          side_effect=lambda code: OSError(code, 'native access')):
                with self.assertRaises(OSError) as caught:
                    process_identity._windows_open_error(*arguments)
                self.assertNotIsInstance(caught.exception, process_identity.ProcessEnded)

    def test_windows_only_completed_disappearance_is_definitive(self):
        with self.assertRaises(process_identity.ProcessEnded):
            process_identity._windows_open_error(None, True, None, 87)

    @unittest.skipUnless(os.name == 'nt', 'native Windows retained process handle')
    def test_windows_retained_exited_process_is_terminal(self):
        child = subprocess.Popen([sys.executable, '-I', '-S', '-B', '-c', 'pass'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        try:
            self.assertEqual(child.wait(timeout=5), 0)
            # Popen still owns the process handle after wait returns.
            with self.assertRaises(process_identity.ProcessEnded):
                process_identity.process(child.pid)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)

    @unittest.skipUnless(os.name == 'nt', 'native Windows live process handle')
    def test_windows_live_handle_without_parent_stays_unknown(self):
        self.assertEqual(process_identity.process(os.getpid())['pid'], os.getpid())
        with patch('process_identity._windows_snapshot_parent',
                   return_value=(None, True, None)):
            with self.assertRaises(OSError) as caught:
                process_identity.process(os.getpid())
        self.assertNotIsInstance(caught.exception, process_identity.ProcessEnded)


def detailed_plan(plan_id='plan-0123456789ab'):
    """Every entity kind and every state, three levels deep."""
    return {'schema': 2, 'plan_id': plan_id, 'title': 'Detailed task', 'current': 'impl',
            'checkpoints': [
                {'id': 'model', 'text': 'Model', 'state': 'done', 'tasks': [
                    {'id': 'parse', 'text': 'Parser', 'state': 'done', 'items': [
                        {'id': 'parse-file', 'kind': 'file', 'path': 'bin/todo.py', 'text': 'Edit validate', 'state': 'done'},
                        {'id': 'parse-step', 'kind': 'step', 'text': 'Nest the ids', 'state': 'done'},
                        {'id': 'parse-check', 'kind': 'validation', 'text': 'Unit tests pass', 'state': 'done'}]}]},
                {'id': 'ui', 'text': 'UI', 'state': 'pending', 'tasks': [
                    {'id': 'impl', 'text': 'Implement', 'state': 'active', 'items': [
                        {'id': 'impl-file', 'kind': 'file', 'path': 'window.luau', 'text': 'Status segment', 'state': 'pending'},
                        {'id': 'impl-wait', 'kind': 'step', 'text': 'Await owner A-or-B', 'state': 'blocked', 'reason': 'Owner choice'}]}]},
                {'id': 'ship', 'text': 'Ship', 'state': 'pending'}]}


def mutated(value, edit):
    value = copy.deepcopy(value)
    edit(value)
    return value


class DetailedSchema(unittest.TestCase):
    """Schema 2 nests checkpoint -> task -> file/step/validation; schema 1 stays readable."""

    def setUp(self):
        self.reader = reader_module()
        self.scratch = tempfile.TemporaryDirectory(prefix='detailed-plan-')
        self.addCleanup(self.scratch.cleanup)
        self.path = Path(self.scratch.name)/'PLAN.md'

    def rejects(self, value, pattern):
        with self.assertRaisesRegex(ValueError, pattern):
            self.reader.validate(value)

    def test_every_entity_kind_and_state_round_trips_through_the_cli(self):
        # The one blocked entity must carry its reason; the active one is named by current.
        value = detailed_plan()
        write_plan(self.path, value)
        result = subprocess.run([sys.executable, '-I', str(READER), 'source', '--plan', str(self.path)], capture_output=True, text=True, timeout=6)
        self.assertEqual((result.returncode, json.loads(result.stdout)['plan']), (0, value))
        kinds = {item['kind'] for cp in value['checkpoints'] for task in cp.get('tasks', []) for item in task['items']}
        states = {e['state'] for cp in value['checkpoints'] for e in [cp, *cp.get('tasks', [])]}
        self.assertEqual(kinds, {'file', 'step', 'validation'})
        self.assertEqual(states, {'done', 'active', 'pending'})  # only the leaf being worked is active

    def test_schema_one_block_published_before_this_change_still_parses(self):
        # A schema-1 block, as published before this change; the committed fixture carries one.
        legacy = {'schema': 1, 'plan_id': 'plan-4d31a4dc1f2e', 'title': 'Old', 'current': None,
                  'checkpoints': [{'id': 'a', 'text': 'A', 'state': 'pending'}, {'id': 'b', 'text': 'B', 'state': 'done'}]}
        self.assertEqual(self.reader.validate(legacy), legacy)
        fixture = Path(__file__).resolve().parent/'fixtures/schema1_plan.md'
        self.assertEqual(self.reader.read_plan(fixture)['schema'], 1)
        self.rejects(mutated(legacy, lambda v: v['checkpoints'][0].update(tasks=[])), 'checkpoint needs')

    def test_template_is_a_valid_schema_two_block(self):
        out = subprocess.run([sys.executable, '-I', str(READER), 'template', '--title', 'T', '--step', 'one', '--step', 'two'], capture_output=True, text=True, timeout=6).stdout
        self.path.write_text(out)
        plan_ = self.reader.read_plan(self.path)
        self.assertEqual((plan_['schema'], len(plan_['checkpoints'])), (2, 2))

    def test_rename_and_reorder_keep_ids_and_validity(self):
        value = detailed_plan()
        renamed = mutated(value, lambda v: v['checkpoints'][1]['tasks'][0].update(text='Implement, renamed'))
        reordered = mutated(value, lambda v: v['checkpoints'][1]['tasks'][0]['items'].reverse())
        for variant in (renamed, reordered):
            self.reader.validate(variant)
        ids = lambda v: sorted(e for cp in v['checkpoints'] for e in [cp['id'], *[t['id'] for t in cp.get('tasks', [])],
                                                                    *[i['id'] for t in cp.get('tasks', []) for i in t['items']]])
        self.assertEqual(ids(renamed), ids(value))
        self.assertEqual(ids(reordered), ids(value))

    def test_duplicate_ids_are_refused_across_kinds(self):
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][2].update(id='parse')), 'unique')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][1]['tasks'][0]['items'][0].update(id='ui')), 'unique')

    def test_unsupported_state_unknown_field_and_bad_kind_are_refused(self):
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0].update(state='finished')), 'state')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0]['items'][0].update(extra=1)), 'item needs')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0]['items'][0].update(kind='note')), 'kind')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0]['items'][1].update(path='x')), 'path')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0]['items'][0].pop('path')), 'item needs|path')

    def test_malformed_nesting_is_refused(self):
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0].update(tasks=[])), 'task needs')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0]['items'][0].update(items=[])), 'item needs')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0].update(tasks={})), 'list')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'].append('x')), 'task needs')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0].update(items='x')), 'list')

    def test_several_active_entities_are_valid_for_parallel_builders(self):
        def three_active(v):
            v['checkpoints'][1]['tasks'][0]['items'][0].update(state='active')
            v['checkpoints'][2].update(state='active')
        plan = mutated(detailed_plan(), three_active)
        self.assertEqual(self.reader.validate(plan)['plan_id'], plan['plan_id'])
        self.assertIsNone(self.reader.validate(mutated(plan, lambda v: v.update(current=None)))['current'])
        for bad in ('model', 'ghost', 5):
            self.rejects(mutated(plan, lambda v: v.update(current=bad)), 'current')

    def test_blocked_without_reason_and_bad_current_are_refused(self):
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][1]['tasks'][0]['items'][1].pop('reason')), 'blocked')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][1]['tasks'][0]['items'][0].update(reason='why')), 'blocked')
        self.rejects(mutated(detailed_plan(), lambda v: v.update(current='ship')), 'current')
        self.rejects(mutated(detailed_plan(), lambda v: v.update(current='ghost')), 'current')
        self.rejects(mutated(detailed_plan(), lambda v: v.update(current='model')), 'current')

    def test_bounds_are_enforced_at_each_level(self):
        def cp(i, tasks):
            return {'id': f'c{i}', 'text': 'c', 'state': 'pending', 'tasks': tasks}
        base = lambda cps: {'schema': 2, 'plan_id': 'plan-0123456789ab', 'title': 't', 'current': None, 'checkpoints': cps}
        task = lambda i, items=(): {'id': f't{i}', 'text': 't', 'state': 'pending', 'items': list(items)}
        step = lambda i: {'id': f's{i}', 'kind': 'step', 'text': 's', 'state': 'pending'}
        self.reader.validate(base([cp(0, [task(i) for i in range(20)])]))
        self.rejects(base([cp(0, [task(i) for i in range(21)])]), 'at most 20 tasks')
        self.reader.validate(base([cp(0, [task(0, [step(i) for i in range(30)])])]))
        self.rejects(base([cp(0, [task(0, [step(i) for i in range(31)])])]), 'at most 30 items')
        self.rejects(base([cp(i, []) for i in range(31)]), '1.30')
        # 30 checkpoints x 20 tasks = 630 > 500 entities
        self.rejects(base([cp(i, [{'id': f't{i}x{j}', 'text': 't', 'state': 'pending'} for j in range(20)]) for i in range(30)]), 'at most 500')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0].update(text='x' * 241)), 'text')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0]['items'][0].update(path='x' * 241)), 'path')
        self.rejects(mutated(detailed_plan(), lambda v: v['checkpoints'][0]['tasks'][0]['items'][0].update(id='A' * 3)), 'unique')

    def test_maximal_unicode_plan_fits_the_ssh_ceiling(self):
        emoji = '\U0001f600'
        checkpoints = []
        count = 0
        for c in range(5):
            tasks = []
            for t in range(5):
                items = []
                for i in range(9):
                    count += 1
                    items.append({'id': f'i{count}', 'kind': 'file', 'path': emoji*240, 'text': emoji*240, 'state': 'blocked', 'reason': emoji*400})
                count += 1
                tasks.append({'id': f't{count}', 'text': emoji*240, 'state': 'blocked', 'reason': emoji*400, 'items': items})
            count += 1
            checkpoints.append({'id': f'c{count}', 'text': emoji*240, 'state': 'blocked', 'reason': emoji*400, 'tasks': tasks})
        value = {'schema': 2, 'plan_id': 'plan-ffffffffffff', 'title': emoji*160, 'current': checkpoints[0]['id'], 'checkpoints': checkpoints}
        self.assertLessEqual(count, self.reader.MAX_ENTITIES)
        self.assertEqual(self.reader.validate(value), value)
        prefix = (self.reader.START + '\n```json\n').encode()
        suffix = ('\n```\n' + self.reader.END).encode()
        payload = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
        # Use the largest accepted payload. Whitespace within the fence
        # counts against the block even when it disappears from the wire.
        padding = self.reader.CHECKPOINT_BLOCK_BYTES - len(payload) - len(b'\n```json\n\n```\n')
        self.assertGreaterEqual(padding, 0)
        self.path.write_bytes(prefix + b' ' * padding + payload + suffix)
        self.assertEqual(self.reader.read_plan(self.path), value)
        command = [sys.executable, '-I', '-', 'source', '--plan', str(self.path)]
        status, encoded = self.reader._bounded_ssh_reply(command, self.reader._ssh_reader_bytes())
        self.assertEqual((status, json.loads(encoded)['plan']), (0, value))
        self.assertGreater(len(encoded), self.reader.CHECKPOINT_BLOCK_BYTES)
        self.assertLessEqual(len(encoded), self.reader.SSH_RESPONSE_LIMIT)

    def test_entity_text_may_be_one_codepoint_and_non_ascii(self):
        value = mutated(detailed_plan(), lambda v: v['checkpoints'][2].update(text='\u00e9'))
        self.assertEqual(self.reader.validate(value), value)


class WindowContract(unittest.TestCase):
    """Static contracts for window/host sources that no Python helper exercises."""

    def source(self, name):
        return (ROOT/name).read_text()

    def test_status_segment_opens_todo_and_settings_remains_a_separate_command(self):
        window = self.source('window.luau')
        status = window.split('tern.chrome.status(', 1)[1].split('end)', 1)[0]
        self.assertNotIn('files.button', window)
        self.assertIn('icon = "list-checks", text = "TODO"', status)
        self.assertIn('command = "plugin." .. tern.plugin.id .. ".open"', status)
        self.assertIn('id = "settings", title = "TODO: Open Settings"', window)
        self.assertIn('status_prompt.ensure(cx, tern.plugin.id)', window)
        self.assertEqual(window.count('status_prompt.ensure('), 1)

    def test_host_never_sends_the_client_window_key_to_the_host_resolver(self):
        host = self.source('host.luau')
        self.assertNotIn('selected.window', host.split('selection.resolve(')[1].split('function')[0])
        self.assertIn('selection.resolve(state.panel, ""', host)

    def test_attach_args_carry_no_client_window_key_and_picker_is_gone(self):
        attach = self.source('lib/attach.luau')
        self.assertNotIn('window_key', attach)
        self.assertNotIn('window =', attach)
        self.assertNotIn('chooseSession', attach)
        host = self.source('host.luau')
        self.assertNotIn('source.window', host)
        self.assertNotIn('window: string', host)
        for name in ['window.luau', 'host.luau', 'lib/attach.luau']:
            self.assertNotIn('chooseSession', self.source(name))

    def test_board_writes_go_through_the_host_claim(self):
        window = self.source('window.luau')
        self.assertIn('board_claim.acquire(', window)
        self.assertLess(window.index('board_claim.acquire('), window.index('board_sync.apply('))
        self.assertIn('board_claim.holds(', window)
        self.assertIn('board_claim.host_serve(', self.source('host.luau'))
        self.assertIn('board_sync.MAX_SYNC_ENTITIES', window)
        self.assertNotIn('excess', self.source('lib/board_sync.luau'))

    def test_turning_sync_on_forgets_the_cached_revision(self):
        window = self.source('window.luau')
        self.assertIn('synced.settingsChanged(before, after)', window)
        self.assertNotIn('lastRev', window)
        self.assertIn('boardMemo.succeeded(target.pane, key, entry.rev, gen, count, tern.now(), title, path)', window)
        self.assertIn('gate.passed(key, rev, gen, count, nowMs)', self.source('lib/sync_pane.luau'))

    def test_every_sync_status_change_repaints_an_open_settings_pane(self):
        window = self.source('window.luau')
        self.assertIn('sync_status.new(', window)
        self.assertNotIn('syncStatus = "', window)
        self.assertNotIn('syncStatus = problem', window)
        self.assertNotIn('syncStatus = board_sync', window)
        self.assertNotIn('syncStatus = nil', window)
        self.assertGreaterEqual(window.count('syncStatus.set('), 7)
        self.assertIn('pane = settingsPane', window)

    def test_manifest_keeps_version_and_icon(self):
        manifest = self.source('plugin.toml')
        self.assertIn('version = "0.11.0"', manifest)
        self.assertIn('icon = "list-checks"', manifest)


if __name__ == '__main__':
    unittest.main()
