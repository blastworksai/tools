"""descendants(pid): the Linux process-tree walk. Blastworks.ai, SKILLS-360."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'bin'))
import process_identity  # noqa: E402

LINUX = sys.platform.startswith('linux')
# Parent prints the grandchild's pid, then both sleep until ended by pid.
PARENT = ("import subprocess, sys, time\n"
          "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)', 'grand-marker'])\n"
          "print(c.pid, flush=True)\n"
          "time.sleep(60)\n")


@unittest.skipUnless(LINUX, 'Linux procfs walk')
class LiveTreeTest(unittest.TestCase):
    def setUp(self):
        self.child = subprocess.Popen([sys.executable, '-c', PARENT, 'child-marker'],
                                      stdout=subprocess.PIPE, text=True)
        self.grand = int(self.child.stdout.readline())

    def tearDown(self):
        for pid in (self.grand, self.child.pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.child.wait(timeout=10)
        self.child.stdout.close()

    def test_live_tree_finds_child_and_grandchild_with_links(self):
        records = process_identity.descendants(os.getpid())
        by_pid = {item['pid']: item for item in records}
        self.assertEqual(records[0]['pid'], os.getpid())
        self.assertEqual(records[0]['parent_chain_depth'], 0)
        child, grand = by_pid[self.child.pid], by_pid[self.grand]
        self.assertEqual(child['ppid'], os.getpid())
        self.assertEqual(grand['ppid'], self.child.pid)
        self.assertEqual(child['parent_chain_depth'], 1)
        self.assertEqual(grand['parent_chain_depth'], 2)
        self.assertEqual(child['argv'][-1], 'child-marker')
        self.assertEqual(grand['argv'][-1], 'grand-marker')
        order = [item['pid'] for item in records]
        self.assertLess(order.index(self.child.pid), order.index(self.grand))
        expected = {'pid', 'ppid', 'owner', 'birth', 'comm', 'argv', 'start_ticks',
                    'pgrp', 'tpgid', 'tty_nr', 'parent_chain_depth'}
        for item in (child, grand):
            self.assertEqual(set(item), expected)
            self.assertEqual(item['owner'], str(os.getuid()))
            self.assertTrue(item['birth'].endswith(':' + str(item['start_ticks'])))
            self.assertIsInstance(item['pgrp'], int)
            self.assertIsInstance(item['tpgid'], int)
            self.assertIsInstance(item['tty_nr'], int)
        self.assertEqual(grand['birth'], process_identity.process(self.grand)['birth'])

    def test_walk_from_child_root(self):
        records = process_identity.descendants(self.child.pid)
        self.assertEqual([item['pid'] for item in records], [self.child.pid, self.grand])

    def test_process_ending_mid_walk_is_skipped(self):
        real = process_identity.process

        def ended(pid):
            if pid == self.child.pid:
                raise process_identity.ProcessEnded('process has ended')
            return real(pid)

        with patch.object(process_identity, 'process', side_effect=ended):
            records = process_identity.descendants(os.getpid())
        pids = {item['pid'] for item in records}
        self.assertNotIn(self.child.pid, pids)
        self.assertNotIn(self.grand, pids)  # its subtree goes with it
        self.assertIn(os.getpid(), pids)

    def test_really_ended_child_is_skipped(self):
        os.kill(self.grand, signal.SIGKILL)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            pids = {item['pid'] for item in process_identity.descendants(self.child.pid)}
            if self.grand not in pids:
                break
            time.sleep(0.05)
        self.assertEqual(pids, {self.child.pid})

    def test_reused_pid_during_walk_is_skipped(self):
        real = process_identity._read_stat

        def reused(pid):
            status = real(pid)
            if pid == self.grand:
                status = dict(status, start_ticks=status['start_ticks'] + 1)
            return status

        with patch.object(process_identity, '_read_stat', side_effect=reused):
            pids = {item['pid'] for item in process_identity.descendants(self.child.pid)}
        self.assertEqual(pids, {self.child.pid})

    def test_bounds_on_count_and_depth(self):
        with self.assertRaises(process_identity.TreeLimitExceeded):
            process_identity.descendants(self.child.pid, max_processes=1)
        with self.assertRaises(process_identity.TreeLimitExceeded):
            process_identity.descendants(self.child.pid, max_depth=0)
        self.assertEqual(len(process_identity.descendants(self.child.pid, max_processes=2, max_depth=1)), 2)
        self.assertEqual(process_identity.MAX_TREE_PROCESSES, 512)
        self.assertEqual(process_identity.MAX_TREE_DEPTH, 64)


@unittest.skipUnless(LINUX, 'Linux procfs walk')
class FakeTreeTest(unittest.TestCase):
    def fake(self, tree):
        """Patch the walk's /proc reads with a fake tree {pid: [children]}."""
        parents = {child: parent for parent, kids in tree.items() for child in kids}
        record = lambda pid: {'pid': pid, 'ppid': parents.get(pid, 1), 'owner': '1000',
                              'birth': 'linux:boot:7', 'name': 'x'}
        stat = lambda pid: {'comm': 'x', 'state': 'S', 'ppid': parents.get(pid, 1), 'pgrp': pid,
                            'tty_nr': 0, 'tpgid': -1, 'start_ticks': 7}
        return [patch.object(process_identity, 'process', side_effect=record),
                patch.object(process_identity, '_read_stat', side_effect=stat),
                patch.object(process_identity, '_read_argv', return_value=['x']),
                patch.object(process_identity, '_children', side_effect=lambda pid: tree.get(pid, []))]

    def run_fake(self, tree, **bounds):
        patches = self.fake(tree)
        for item in patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in patches])
        return process_identity.descendants(10, **bounds)

    def test_wide_tree_over_count_bound_fails_closed(self):
        tree = {10: list(range(100, 100 + 600))}
        with self.assertRaises(process_identity.TreeLimitExceeded):
            self.run_fake(tree)

    def test_count_bound_exactly_met(self):
        tree = {10: list(range(100, 100 + 511))}
        self.assertEqual(len(self.run_fake(tree)), 512)

    def test_deep_chain_over_depth_bound_fails_closed(self):
        tree = {10 + n: [11 + n] for n in range(70)}
        with self.assertRaises(process_identity.TreeLimitExceeded):
            self.run_fake(tree)

    def test_depth_bound_exactly_met(self):
        tree = {10 + n: [11 + n] for n in range(64)}
        records = self.run_fake(tree)
        self.assertEqual(records[-1]['parent_chain_depth'], 64)

    def test_child_whose_ppid_moved_is_dropped(self):
        tree = {10: [11, 12]}
        patches = self.fake(tree)
        for item in patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in patches])
        real_stat = process_identity._read_stat.side_effect
        process_identity._read_stat.side_effect = (
            lambda pid: dict(real_stat(pid), ppid=1) if pid == 12 else real_stat(pid))
        self.assertEqual([item['pid'] for item in process_identity.descendants(10)], [10, 11])


class NotSupportedTest(unittest.TestCase):
    def test_macos_and_windows_raise_typed_error(self):
        for platform in ('darwin', 'win32'):
            with patch.object(process_identity.sys, 'platform', platform):
                with self.assertRaises(process_identity.NotSupportedOS):
                    process_identity.descendants(1)

    def test_not_supported_is_not_a_value_error(self):
        self.assertFalse(issubclass(process_identity.NotSupportedOS, ValueError))


class StatParseTest(unittest.TestCase):
    def test_comm_with_spaces_and_close_paren(self):
        fields = ['S', '4242', '4300', '4300', '34817', '4300'] + ['0'] * 13 + ['987654'] + ['0'] * 10
        line = '4321 (my ) evil (name)) ' + ' '.join(fields) + '\n'
        parsed = process_identity._parse_stat(line)
        self.assertEqual(parsed, {'comm': 'my ) evil (name)', 'state': 'S', 'ppid': 4242,
                                  'pgrp': 4300, 'tty_nr': 34817, 'tpgid': 4300,
                                  'start_ticks': 987654})

    def test_truncated_line_is_rejected(self):
        with self.assertRaises(ValueError):
            process_identity._parse_stat('12 (x) S 1 2')

    @unittest.skipUnless(LINUX, 'Linux procfs')
    def test_own_stat_matches_os(self):
        parsed = process_identity._parse_stat(Path('/proc/self/stat').read_text())
        self.assertEqual(parsed['ppid'], os.getppid())
        self.assertEqual(parsed['pgrp'], os.getpgrp())

    @unittest.skipUnless(LINUX, 'Linux procfs')
    def test_argv_trailing_empties_dropped_and_unreadable_is_empty(self):
        self.assertEqual(process_identity._read_argv(os.getpid()), sys.orig_argv)
        raw = b'title\0\0\0'
        with patch.object(Path, 'open', return_value=__import__('io').BytesIO(raw)):
            self.assertEqual(process_identity._read_argv(77), ['title'])
        self.assertEqual(process_identity._read_argv(2 ** 30), [])


if __name__ == '__main__':
    unittest.main()


# ---------------------------------------------------------------------------- watch.py: choice, pane birth, import
import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
from unittest import mock  # noqa: E402

import watch as watch_module  # noqa: E402


def _rec(pid, ppid, comm, argv, *, pgrp=None, tpgid=None, tty=34816):
    return {'pid': pid, 'ppid': ppid, 'owner': '1000', 'birth': f'linux:{"0" * 8}:{pid}', 'comm': comm,
            'argv': argv, 'start_ticks': pid, 'pgrp': pgrp or pid, 'tpgid': tpgid if tpgid is not None else pid,
            'tty_nr': tty, 'parent_chain_depth': 0}


class WatchChoiceTest(unittest.TestCase):
    def choose(self, records):
        return watch_module.choose_agent(records, watch_module.load_adapters())[0]

    def test_lone_foreground_agent_is_chosen(self):
        shell = _rec(100, 1, 'bash', ['bash'])
        self.assertEqual(self.choose([shell, _rec(101, 100, 'claude', ['claude'])]), 'one')

    def test_lone_background_agent_is_no_agent(self):
        shell = _rec(100, 1, 'bash', ['bash'])
        job = _rec(101, 100, 'claude', ['claude'], pgrp=101, tpgid=100)  # the shell owns the terminal
        self.assertEqual(self.choose([shell, job]), 'none')

    def test_terminal_less_agents_and_acp_bridges_are_never_chosen(self):
        # A recognised process without a controlling terminal is a background job: never the pane's agent.
        shell = _rec(100, 1, 'bash', ['bash'])
        sdk = ['/x/claude-agent-sdk-linux-x64/claude', '--session-id=abc']
        bin_ = '/usr/local/lib/node_modules/@agentclientprotocol/codex-acp/node_modules/@openai/codex-linux-x64/vendor/bin/codex'
        shapes = {
            'claude under claude-agent-acp': [
                _rec(110, 100, 'node', ['node', '/usr/local/bin/claude-agent-acp'], tty=0, tpgid=-1),
                _rec(111, 110, 'claude', sdk, tty=0, tpgid=-1)],
            'codex under codex-acp': [
                _rec(110, 100, 'node', ['node', '/usr/local/bin/codex-acp'], tty=0, tpgid=-1),
                _rec(111, 110, 'node', ['/usr/bin/node', '/x/@openai/codex/bin/codex.js', 'app-server'], tty=0, tpgid=-1),
                _rec(112, 111, 'codex', [bin_, 'app-server'], tty=0, tpgid=-1)],
            'bare codex app-server': [_rec(120, 100, 'codex', [bin_, 'app-server'], tty=0, tpgid=-1)],
            'grok agent stdio': [_rec(121, 100, 'grok', ['grok', 'agent', '--reasoning-effort', 'low', 'stdio'],
                                      tty=0, tpgid=-1)],
            'kimi acp (title rewritten)': [_rec(130, 100, 'kimi-code', ['kimi-code'], tty=0, tpgid=-1)],
            'agy acp': [_rec(140, 100, 'agy', ['agy', 'acp'], tty=0, tpgid=-1)],
            'muse acp': [_rec(141, 100, 'muse', ['muse', 'acp'], tty=0, tpgid=-1)],
        }
        for label, chain in shapes.items():
            self.assertEqual(self.choose([shell, *chain]), 'none', label)

    def test_a_detached_agent_beside_a_foreground_one_is_not_a_candidate(self):
        shell = _rec(100, 1, 'bash', ['bash'])
        foreground = _rec(101, 100, 'claude', ['claude'])
        detached = _rec(102, 100, 'kimi-code', ['kimi-code'], tty=0, tpgid=-1)
        verdict, chosen = watch_module.choose_agent([shell, foreground, detached], watch_module.load_adapters())
        self.assertEqual((verdict, [p['pid'] for p, _ in chosen]), ('one', [101]))

    def test_lone_background_non_bridge_without_a_terminal_is_no_agent(self):
        shell = _rec(100, 1, 'bash', ['bash'])
        self.assertEqual(self.choose([shell, _rec(101, 100, 'claude', ['claude'], tty=0, tpgid=-1)]), 'none')

    def test_bridge_that_has_a_terminal_but_is_background_is_no_agent(self):
        shell = _rec(100, 1, 'bash', ['bash'])
        self.assertEqual(self.choose([shell, _rec(101, 100, 'agy', ['agy', 'acp'], tpgid=100)]), 'none')

    def test_the_bridge_exception_is_gone(self):
        for name in ('is_acp_bridge', 'ACP_WRAPPERS'):
            self.assertFalse(hasattr(watch_module, name), name)
        adapters = watch_module.load_adapters()
        for name, module in adapters.items():
            self.assertFalse(hasattr(module, 'bridge'), name)


class PaneBirthTest(unittest.TestCase):
    ARGS = dict(hint=None, cross_account=False, reader_dir=Path('/nonexistent'), glitch_root=None)
    BOOT_A = 'linux:' + 'a' * 8 + '-0000-0000-0000-000000000000:111'
    BOOT_B = 'linux:' + 'b' * 8 + '-0000-0000-0000-000000000000:111'
    READ = (watch_module.base('sudo_not_enabled', 'claude'), None)

    def test_pane_reused_before_the_walk_is_no_agent_and_nothing_is_read(self):
        with mock.patch.object(watch_module, 'pane_birth_now', return_value=self.BOOT_A.replace(':111', ':999')), \
                mock.patch.object(watch_module, '_watch') as walk:
            out = watch_module.watch(100, pane_birth='linux:111', **self.ARGS)
        self.assertEqual((out['status'], out['agent']), ('no_agent', None))
        walk.assert_not_called()

    def test_pane_reused_while_reading_discards_the_result(self):
        with mock.patch.object(watch_module, 'pane_birth_now', side_effect=[self.BOOT_A, self.BOOT_A.replace(':111', ':999')]), \
                mock.patch.object(watch_module, '_watch', return_value=self.READ):
            out = watch_module.watch(100, pane_birth=self.BOOT_A, **self.ARGS)
        self.assertEqual(out['status'], 'no_agent')

    def test_full_birth_compares_the_boot_id_too(self):
        with mock.patch.object(watch_module, 'pane_birth_now', return_value=self.BOOT_B), \
                mock.patch.object(watch_module, '_watch') as walk:
            out = watch_module.watch(100, pane_birth=self.BOOT_A, **self.ARGS)  # same ticks, other boot
        self.assertEqual(out['status'], 'no_agent')
        walk.assert_not_called()
        with mock.patch.object(watch_module, 'pane_birth_now', return_value=self.BOOT_A), \
                mock.patch.object(watch_module, '_watch', return_value=self.READ):
            self.assertEqual(watch_module.watch(100, pane_birth=self.BOOT_A, **self.ARGS)['status'], 'sudo_not_enabled')

    def test_ticks_only_token_still_compares_ticks(self):
        with mock.patch.object(watch_module, 'pane_birth_now', return_value=self.BOOT_A), \
                mock.patch.object(watch_module, '_watch', return_value=self.READ):
            self.assertEqual(watch_module.watch(100, pane_birth='linux:111', **self.ARGS)['status'], 'sudo_not_enabled')

    def test_no_pane_birth_means_no_check(self):
        with mock.patch.object(watch_module, 'pane_birth_now', return_value='linux:x') as now, \
                mock.patch.object(watch_module, '_watch', return_value=self.READ):
            self.assertEqual(watch_module.watch(100, **self.ARGS)['status'], 'sudo_not_enabled')
        now.assert_not_called()

    def test_board_is_not_read_when_the_pane_birth_does_not_match(self):
        with mock.patch.object(watch_module, 'pane_birth_now', return_value=self.BOOT_B), \
                mock.patch.object(watch_module, '_watch', return_value=self.READ), \
                mock.patch.object(watch_module, 'board_summary') as board:
            out = watch_module.watch(100, pane_birth=self.BOOT_A, board=True, **self.ARGS)
        self.assertEqual((out['status'], out['board']), ('no_agent', None))
        board.assert_not_called()

    def test_board_is_dropped_when_the_pane_changes_while_it_is_read(self):
        summary = {'path': '/x/TODO.md', 'lanes': [], 'partial': False}
        other = self.BOOT_A.replace(':111', ':999')
        with mock.patch.object(watch_module, 'pane_birth_now', side_effect=[self.BOOT_A, self.BOOT_A, other]), \
                mock.patch.object(watch_module, '_watch', return_value=self.READ), \
                mock.patch.object(watch_module, 'board_summary', return_value=summary):
            out = watch_module.watch(100, pane_birth=self.BOOT_A, board=True, **self.ARGS)
        self.assertEqual((out['status'], out['board']), ('no_agent', None))

    def test_board_is_read_while_the_pane_matches(self):
        summary = {'path': '/x/TODO.md', 'lanes': [], 'partial': False}
        with mock.patch.object(watch_module, 'pane_birth_now', return_value=self.BOOT_A), \
                mock.patch.object(watch_module, '_watch', return_value=self.READ), \
                mock.patch.object(watch_module, 'board_summary', return_value=summary):
            out = watch_module.watch(100, pane_birth=self.BOOT_A, board=True, **self.ARGS)
        self.assertEqual((out['status'], out['board']), ('sudo_not_enabled', summary))

    def test_pane_birth_argument_is_parsed_and_malformed_is_internal(self):
        self.assertEqual(watch_module.parse_args(['--pane-pid', '5', '--pane-birth', self.BOOT_A])['pane_birth'],
                         self.BOOT_A)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            watch_module.main(['--pane-pid', '5', '--pane-birth', 'junk;rm'])
        self.assertEqual(json.loads(buffer.getvalue())['error_code'], 'internal')

    def test_real_pane_birth_round_trip(self):
        full = watch_module.pane_birth_now(os.getpid())
        self.assertRegex(full, r'^linux:[0-9a-f-]+:[0-9]+$')
        with mock.patch.object(watch_module, '_watch', return_value=self.READ):
            for given in (full, 'linux:' + full.rsplit(':', 1)[1]):
                self.assertEqual(watch_module.watch(os.getpid(), pane_birth=given, **self.ARGS)['status'],
                                 'sudo_not_enabled')
            other_boot = 'linux:' + 'f' * 8 + ':' + full.rsplit(':', 1)[1]
            self.assertEqual(watch_module.watch(os.getpid(), pane_birth=other_boot, **self.ARGS)['status'], 'no_agent')
            self.assertEqual(watch_module.watch(os.getpid(), pane_birth='linux:1', **self.ARGS)['status'], 'no_agent')


class WindowsImportTest(unittest.TestCase):
    WRAPPER = (
        "import argparse, hashlib, importlib.util, json, os, pathlib, re, shutil, stat, subprocess, sys, time, runpy\n"
        "import gettext, textwrap, shutil\n"     # modules a real Windows Python can import; faking win32 on Linux cannot
        "sys.modules['pwd'] = None\n"      # `import pwd` raises ImportError, as on Windows
        "sys.platform = 'win32'\n"
        "sys.argv = ['watch.py', '--pane-pid', '5']\n"
        "runpy.run_path(%r, run_name='__main__')\n")

    def test_watcher_starts_without_pwd_and_says_not_supported_os(self):
        script = str(ROOT/'bin'/'watch.py')
        done = subprocess.run([sys.executable, '-I', '-c', self.WRAPPER % script], capture_output=True,
                              text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertEqual(out['status'], 'not_supported_os')
        self.assertIsNone(out['agent'])
