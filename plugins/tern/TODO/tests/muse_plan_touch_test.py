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
sys.path.insert(0, str(HERE.parent / 'bin'))
import common  # noqa: E402
import muse  # noqa: E402
import reader  # noqa: E402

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


class ParallelReadTest(unittest.TestCase):
    """CP6 F8: the model commits `read_skill` and `read_file <plan>` in ONE message; the CLI observes the skill read
    after it. Synthetic: no capture of that shape exists (the real capture commits them one after the other)."""

    def test_plan_read_committed_with_the_skill_read_is_after_the_invocation(self):
        res = read_fixture('session-parallel-read.jsonl')
        self.assertEqual([(i['arg'], i['source']) for i in res['invocations']], [(PLAN, 'skill_read')])
        self.assertEqual([t['path'] for t in res['plan_touch']], [f'{CWD}/{PLAN}'])
        self.assertGreater(res['plan_touch'][0]['seq'], res['invocations'][0]['seq'])

    def test_a_result_that_arrives_before_the_observation_is_dated_after_it(self):
        def result_first(text):
            lines = text.splitlines()  # commit, observation, result -> commit, result, observation
            lines[3], lines[4] = lines[4], lines[3]
            return '\n'.join(lines) + '\n'
        res = read_fixture('session-parallel-read.jsonl', edit=result_first)
        self.assertEqual(len(res['plan_touch']), 1)
        self.assertGreater(res['plan_touch'][0]['seq'], res['invocations'][0]['seq'])

    def test_without_the_observation_the_touch_keeps_its_result_date(self):
        res = read_fixture('session-parallel-read.jsonl',
                           edit=lambda t: t.replace('skill_read_observed', 'something_else'))
        self.assertEqual(res['invocations'], [])
        self.assertEqual([(t['path'], t['seq']) for t in res['plan_touch']], [(f'{CWD}/{PLAN}', 4)])

    def test_the_sequential_capture_is_unchanged(self):
        res = read_fixture('session-midtext-trusted.jsonl')
        self.assertGreater(res['plan_touch'][0]['seq'], res['invocations'][0]['seq'])


class ResultProvesTheTouchTest(unittest.TestCase):
    """CP6 F10: a plan touch is a file-tool call whose successful result record proves it, dated by that result.
    The result record (`tool_result_batch_committed`, results[].tool_call_id) is NOT in the early real captures
    (session-1.jsonl and the F2 files; they were trimmed). The later real capture session-cp6-real.jsonl does
    contain it (see RealCaptureTest). These fixtures are synthetic: their shape was first read from Muse's own
    session-log reader inside the 1.4.25 binary."""

    def test_a_failed_result_is_no_touch(self):
        self.assertEqual(read_fixture('session-parallel-read-failed.jsonl')['plan_touch'], [])

    def test_a_call_with_no_result_is_no_touch(self):
        self.assertEqual(read_fixture('session-parallel-read-no-result.jsonl')['plan_touch'], [])

    def test_every_failure_shape_is_no_touch(self):
        for old, new in (('"outcome": "success"', '"is_error": true'), ('"outcome": "success"', '"error": "denied"'),
                         ('"outcome": "success"', '"outcome": "denied"'), ('"outcome": "success"', '"status": "error"')):
            res = read_fixture('session-parallel-read.jsonl', edit=lambda t, o=old, n=new: t.replace(o, n))
            self.assertEqual(res['plan_touch'], [], new)

    def test_a_result_for_another_call_is_no_touch(self):
        res = read_fixture('session-parallel-read.jsonl', edit=lambda t: t.replace(
            '"tool_call_id": "call_000000000000000000000000000b2012"', '"tool_call_id": "call_other"'))
        self.assertEqual(res['plan_touch'], [])

    def test_a_later_failed_result_for_the_same_call_takes_the_touch_back(self):
        def twice(text):
            lines = text.splitlines()
            bad = lines[4].replace('"outcome": "success"', '"is_error": true')
            return '\n'.join(lines[:5] + [bad] + lines[5:]) + '\n'
        self.assertEqual(read_fixture('session-parallel-read.jsonl', edit=twice)['plan_touch'], [])

    def test_the_result_dates_the_touch(self):
        res = read_fixture('session-midtext-trusted.jsonl')
        self.assertEqual([t['seq'] for t in res['plan_touch']], [5])


REAL = HERE / 'adapters' / 'muse' / 'session-cp6-real.jsonl'
REAL_PLAN_CALL = 'call_01a242c32515712c91d5fa67257cfb71'
REAL_FAILED_BASH = 'tool failed: environment failure: bubblewrap setup failed before command execution'


def real_label(edit=None) -> tuple[dict, str | None]:
    """(adapter result, plan label) for the REAL session, with a throwaway Glitch root as the session's folder."""
    text = REAL.read_text()
    with tempfile.TemporaryDirectory(prefix='tern-todo-muse-root-') as tmp:
        for name in ('.claude/scripts/plan_check.py', '.claude/skills/glitch-execute/SKILL.md', PLAN):
            target = Path(tmp) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('# Probe plan\n\n- probe alpha\n')
        res = read_text(edit(text) if edit else text, cwd=tmp)
        plan = reader.plan_section(res['invocations'], res['plan_touch'], tmp, tmp)
    return res, plan['label']


def _results(text: str, change) -> str:
    out = []
    for line in text.splitlines():
        record = json.loads(line)
        event = (record.get('payload') or {}).get('event') or {}
        if event.get('kind') == 'tool_result_batch_committed':
            change(event)
        out.append(json.dumps(record))
    return '\n'.join(out) + '\n'


def drop_plan_result(text: str) -> str:
    """The real batch result with the plan read's own entry removed (the bash entry stays)."""
    def change(event):
        event['results'] = [r for r in event['results'] if r.get('tool_call_id') != REAL_PLAN_CALL]
    return _results(text, change)


def fail_plan_result(text: str) -> str:
    """The plan read's result entry turned into the failure text Muse really wrote for the bash call."""
    def change(event):
        for entry in event['results']:
            if entry.get('tool_call_id') == REAL_PLAN_CALL:
                entry['text'] = REAL_FAILED_BASH + ': bwrap: loopback: Failed RTM_NEWADDR'
    return _results(text, change)


class RealCaptureTest(unittest.TestCase):
    """CP6 F11: Muse Code 1.4.25, einh's own `/glitch-execute plans/cp6-harmless-probe.md` run (a typed command, so no
    read_skill call: the skill read is the CLI's `skill_body_context` observation). Result entries, as kept in the
    trimmed fixture, are `{text, tool_call_id, tool_call_index}`: no is_error, outcome or status. Trimming removed other
    fields (e.g. `estimated_prompt_tokens`, see tests/adapters/muse/PROVENANCE.md), so this is not the whole wire shape. A failure is the text `tool failed: ...`
    (real for the `bash` call in this capture; that a failed read_file writes the same text is inferred, not captured)."""

    def test_the_real_run_is_executing_and_keeps_the_real_todo_list(self):
        res, label = real_label()
        self.assertEqual(label, 'Executing')
        self.assertEqual([(i['arg'], i['source']) for i in res['invocations']], [(PLAN, 'user_command')])
        self.assertEqual(res['todo_status'], 'ok')
        self.assertEqual([(t['text'], t['state']) for t in res['todos']],
                         [('probe alpha', 'done'), ('probe beta', 'active'), ('probe gamma', 'pending')])

    def test_the_real_result_carries_no_success_flag(self):
        seen = 0
        for line in REAL.read_text().splitlines():
            event = (json.loads(line).get('payload') or {}).get('event') or {}
            for entry in event.get('results', []) if event.get('kind') == 'tool_result_batch_committed' else []:
                seen += 1
                self.assertFalse({'is_error', 'outcome', 'status', 'error'} & set(entry), entry)
        self.assertEqual(seen, 3)  # plan read, failed bash, write_todos

    def test_the_real_plan_read_is_one_touch_dated_by_its_result(self):
        res, _ = real_label()
        self.assertEqual([t['path'].rsplit('/', 1)[-1] for t in res['plan_touch']], ['cp6-harmless-probe.md'])
        self.assertGreater(res['plan_touch'][0]['seq'], res['invocations'][0]['seq'])

    def test_without_the_plan_reads_result_the_label_is_last_requested(self):
        res, label = real_label(drop_plan_result)
        self.assertEqual(res['plan_touch'], [])
        self.assertEqual(label, 'Last requested plan')

    def test_with_the_failure_text_on_the_plan_read_the_label_is_last_requested(self):
        res, label = real_label(fail_plan_result)
        self.assertEqual(res['plan_touch'], [])
        self.assertEqual(label, 'Last requested plan')

    def test_failure_text_is_matched_without_a_flag_and_a_read_text_is_not_a_failure(self):
        event = {'kind': 'tool_result_batch_committed', 'results': [
            {'tool_call_id': 'a', 'text': 'tool failed: x'}, {'tool_call_id': 'b', 'text': '  Tool failed: x'},
            {'tool_call_id': 'c', 'text': 'Read text file `plans/x.md`.\ntool failed: quoted in the body'}]}
        self.assertEqual(muse._results(event), [('a', False), ('b', False), ('c', True)])


if __name__ == '__main__':
    unittest.main()
