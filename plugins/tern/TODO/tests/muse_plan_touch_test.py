"""Muse plan_touch and mid-sentence invocation tests (CP6 F2).

Fixtures in derived/ are trimmed records of real Muse Code 1.4.25 sessions captured 4 Dec 2026
(see PROVENANCE.md). Run from TODO/ with the other tests:
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p '*test.py'
The shared harness schema (watch_test.py) has no key for plan_touch, so this file reads the adapter directly."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'bin' / 'adapters'))
import common  # noqa: E402
import muse  # noqa: E402

CWD = '/var/tmp/claudekk-todo-probes-f-einh/muse'
PLAN = 'plans/cp6-harmless-probe.md'
PROMPT = 'Please run /glitch-execute plans/cp6-harmless-probe.md now'


def read_text(text: str, cwd=CWD) -> dict:
    sid = json.loads(text.splitlines()[0])['stream']['id']
    with tempfile.TemporaryDirectory(prefix='tern-todo-muse-') as tmp:
        root = Path(tmp) / 'muse'
        folder = root / 'sessions' / '2026' / '12' / '04' / sid
        folder.mkdir(parents=True)
        (folder / 'session.jsonl').write_text(text)
        session = {'status': 'ok', 'ref': sid, 'proof': 'exact', 'cwd': cwd,
                   'files': {'root': str(root), 'session': str(folder / 'session.jsonl')}}
        return muse.read(session, None, common.Limits())


def read_fixture(name: str, edit=None, cwd=CWD) -> dict:
    text = (HERE / 'adapters' / 'muse' / 'derived' / name).read_text()
    return read_text(edit(text) if edit else text, cwd)


class PlanTouchTest(unittest.TestCase):
    def test_relative_read_file_becomes_a_touch_under_the_session_cwd(self):
        res = read_fixture('session-midtext-trusted.jsonl')
        self.assertEqual([t['path'] for t in res['plan_touch']], [f'{CWD}/{PLAN}'])

    def test_relative_edit_file_becomes_a_touch(self):
        res = read_fixture('session-edit-file.jsonl')
        self.assertEqual([t['path'] for t in res['plan_touch']], [f'{CWD}/scratch.txt'])

    def test_relative_path_without_a_session_cwd_is_dropped(self):
        res = read_fixture('session-midtext-trusted.jsonl', cwd=None)
        self.assertEqual(res['plan_touch'], [])

    def test_a_relative_session_cwd_or_a_url_is_not_a_base(self):
        for cwd in ('', 'rel/dir', 'file:/x'):
            self.assertEqual(read_fixture('session-midtext-trusted.jsonl', cwd=cwd)['plan_touch'], [], cwd)

    def test_parent_components_are_dropped(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace('plans/cp6-harmless-probe.md\\"}', '../x/y.md\\"}'))
        self.assertEqual(res['plan_touch'], [])


class MidSentenceTest(unittest.TestCase):
    def test_mid_sentence_command_with_the_cli_skill_read_is_trusted(self):
        res = read_fixture('session-midtext-trusted.jsonl')
        self.assertEqual([(i['arg'], i['source']) for i in res['invocations']], [(PLAN, 'skill_read')])

    def test_mid_sentence_command_without_a_skill_read_is_not_trusted(self):
        res = read_fixture('session-midtext-untrusted.jsonl')
        self.assertEqual(res['invocations'], [])

    def test_skill_read_without_the_users_token_is_not_trusted(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace(PROMPT, 'Please look at the skills now'))
        self.assertEqual(res['invocations'], [])

    def test_skill_read_of_another_skill_is_not_trusted(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace('"skill_id": "glitch-execute"', '"skill_id": "other-skill"'))
        self.assertEqual(res['invocations'], [])

    def test_a_later_prompt_without_its_own_skill_read_is_not_trusted(self):
        def later(text):
            lines = text.splitlines()
            started = next(line for line in lines if '"kind": "started"' in line)
            run = json.loads(started)['payload']['run_id']
            second = started.replace(run, '01a24000-0000-7000-8000-0000000b2fff') \
                            .replace('plans/cp6-harmless-probe.md', 'plans/other.md')
            return '\n'.join(lines + [second]) + '\n'
        res = read_fixture('session-midtext-trusted.jsonl', edit=later)
        self.assertEqual([i['arg'] for i in res['invocations']], [PLAN])  # never plans/other.md

    def test_two_tokens_in_the_prompt_are_not_confirmed(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace(PROMPT, PROMPT + ' or /glitch-execute plans/other.md'))
        self.assertEqual(res['invocations'], [])

    def test_a_negated_token_is_not_confirmed(self):
        for lead in ("Please do not run", "don't run", "Never run"):
            res = read_fixture('session-midtext-trusted.jsonl',
                               edit=lambda t, lead=lead: t.replace('Please run', lead))
            self.assertEqual(res['invocations'], [], lead)

    def test_a_negation_in_an_earlier_sentence_does_not_block(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace('Please run', 'It is not urgent. Please run'))
        self.assertEqual([i['arg'] for i in res['invocations']], [PLAN])

    def test_a_longer_command_is_not_a_second_token(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace('Please run', 'Skip /glitch-execute-preview, please run'))
        self.assertEqual([i['arg'] for i in res['invocations']], [PLAN])

    def test_a_dotted_number_does_not_end_the_sentence(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace('Please run', "Don't use muse 1.4.25 to run"))
        self.assertEqual(res['invocations'], [])

    def test_an_empty_run_id_is_not_a_run(self):
        def blank(text):
            run = json.loads(next(l for l in text.splitlines() if '"kind": "started"' in l))['payload']['run_id']
            return text.replace(run, '')
        res = read_fixture('session-midtext-trusted.jsonl', edit=blank)
        self.assertEqual(res['invocations'], [])

    def test_a_different_runs_skill_read_after_the_prompt_does_not_confirm(self):
        def other_run(text):
            lines = text.splitlines()
            run = json.loads(next(l for l in lines if '"kind": "started"' in l))['payload']['run_id']
            return '\n'.join(l.replace(run, '01a24000-0000-7000-8000-0000000b2eee')
                             if 'skill_read_observed' in l else l for l in lines) + '\n'
        res = read_fixture('session-midtext-trusted.jsonl', edit=other_run)
        self.assertEqual(res['invocations'], [])

    def test_a_foreign_session_boundary_does_not_stop_the_tail_early(self):
        foreign = json.dumps({'stream': {'kind': 'session', 'id': 'other'}, 'payload_type': 'session.end',
                              'payload': {}})
        text = (HERE / 'adapters' / 'muse' / 'derived' / 'session-midtext-trusted.jsonl').read_text()
        sid = json.loads(text.splitlines()[0])['stream']['id']
        with tempfile.TemporaryDirectory(prefix='tern-todo-muse-') as tmp:
            root = Path(tmp) / 'muse'
            folder = root / 'sessions' / '2026' / '12' / '04' / sid
            folder.mkdir(parents=True)
            (folder / 'session.jsonl').write_text(text + foreign + '\n')
            session = {'status': 'ok', 'ref': sid, 'proof': 'exact', 'cwd': CWD,
                       'files': {'root': str(root), 'session': str(folder / 'session.jsonl')}}
            res = muse.read(session, None, common.Limits(tail_bytes=300))
        self.assertEqual([i['arg'] for i in res['invocations']], [PLAN])

    def test_a_typed_command_at_the_start_stays_a_user_command(self):
        res = read_fixture('session-midtext-trusted.jsonl',
                           edit=lambda t: t.replace(PROMPT, '/glitch-execute ' + PLAN))
        self.assertEqual([(i['arg'], i['source']) for i in res['invocations']], [(PLAN, 'user_command')])


if __name__ == '__main__':
    unittest.main()
