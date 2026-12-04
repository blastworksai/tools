"""OpenCode identify: non-interactive invocations are not the TUI (R11 review).
Run from TODO/: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p '*test.py'"""
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'bin' / 'adapters'))
import opencode  # noqa: E402


def proc(*args):
    return {'comm': 'opencode', 'argv': ['/home/x/.opencode/bin/opencode', *args]}


class IdentifyTest(unittest.TestCase):
    def test_plain_and_directory_are_tui(self):
        self.assertTrue(opencode.identify(proc()))
        self.assertTrue(opencode.identify(proc('/some/dir')))
        self.assertTrue(opencode.identify(proc('--session', 'ses_x')))

    def test_help_and_version_are_not_tui(self):
        for flag in ('--help', '-h', '--version', '-v'):
            self.assertFalse(opencode.identify(proc(flag)), flag)
            self.assertFalse(opencode.identify(proc('/some/dir', flag)), flag)

    def test_help_flag_in_value_position_is_a_value(self):
        self.assertTrue(opencode.identify(proc('--session', '-v')))
        self.assertTrue(opencode.identify(proc('--prompt', '--help')))
        self.assertFalse(opencode.identify(proc('--prompt', 'x', '--help')))

    def test_non_tui_subcommands_stay_rejected(self):
        self.assertFalse(opencode.identify(proc('serve', '--service')))
        self.assertFalse(opencode.identify(proc('run', 'hi')))


if __name__ == '__main__':
    unittest.main()
