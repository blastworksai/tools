"""agy adapter: the weak mid-sentence /glitch-execute source `skill_read` (SKILLS-360 CP6, r8 R1).

Real capture (agy 1.5.22, 4 Dec 2026): tests/adapters/agy/derived/transcript-midtext-skill-read.jsonl.
The CLI writes no skill block for a mid-sentence command; only the model's own read_file of the skill
file confirms it, so the source is `skill_read` and the reader never opens that plan across accounts."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bin' / 'adapters'))
import agy  # noqa: E402
import common  # noqa: E402

DERIVED = ROOT / 'tests' / 'adapters' / 'agy' / 'derived'
SKILL = '/opt/glitch/.agents/skills/glitch-execute/SKILL.md'


def capture():
    return [json.loads(line) for line in (DERIVED / 'transcript-midtext-skill-read.jsonl').read_text().splitlines()]


def user(text, n):
    record = copy.deepcopy(capture()[0])
    record['step_index'] = n
    record['content'] = record['content'].replace('Please run /glitch-execute plans/cp6-harmless-probe.md now', text)
    return record


def planner(calls, n, **extra):
    record = {'step_index': n, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE', 'tool_calls': calls}
    record.update(extra)
    return record


def call(path=SKILL, name='read_file', key='Path'):
    return {'name': name, 'args': {key: json.dumps(path)}}


def invocations(records, limits=None):
    with tempfile.TemporaryDirectory() as folder:
        transcript = Path(folder) / 'transcript.jsonl'
        transcript.write_text(''.join(json.dumps(r) + '\n' for r in records))
        session = {'files': {'root': folder, 'transcript': str(transcript)}}
        return agy.read(session, None, limits or common.Limits())['invocations']


class SkillRead(unittest.TestCase):
    def test_the_real_capture_is_a_skill_read_invocation(self):
        self.assertEqual(invocations(capture()),
                         [{'arg': 'plans/cp6-harmless-probe.md', 'source': 'skill_read', 'seq': 0}])

    def test_two_tokens_emit_nothing(self):
        text = 'run /glitch-execute plans/a.md or /glitch-execute plans/b.md'
        self.assertEqual(invocations([user(text, 0), planner([call()], 1)]), [])

    def test_a_negated_token_emits_nothing(self):
        for text in ("don't /glitch-execute plans/a.md", 'do not run /glitch-execute plans/a.md',
                     'never /glitch-execute plans/a.md', 'please not /glitch-execute plans/a.md'):
            self.assertEqual(invocations([user(text, 0), planner([call()], 1)]), [], text)

    def test_a_negation_in_an_earlier_sentence_does_not_block(self):
        got = invocations([user("Don't panic. Now run /glitch-execute plans/a.md", 0), planner([call()], 1)])
        self.assertEqual([g['arg'] for g in got], ['plans/a.md'])

    def test_a_non_read_tool_with_the_skill_path_does_not_confirm(self):
        for name in ('write_to_file', 'run_command', 'replace_file_content'):
            for key in ('Path', 'TargetFile', 'AbsolutePath'):
                self.assertEqual(invocations([user('go /glitch-execute plans/a.md', 0),
                                              planner([call(name=name, key=key)], 1)]), [], (name, key))

    def test_a_read_of_another_file_does_not_confirm(self):
        other = '/opt/glitch/.agents/skills/glitch-plan/SKILL.md'
        self.assertEqual(invocations([user('go /glitch-execute plans/a.md', 0), planner([call(other)], 1)]), [])

    def test_an_unfinished_step_does_not_confirm(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/a.md', 0),
                                      planner([call()], 1, status='ERROR')]), [])

    def test_one_read_confirms_once(self):
        got = invocations([user('go /glitch-execute plans/a.md', 0), planner([call()], 1), planner([call()], 2)])
        self.assertEqual(len(got), 1)

    def test_a_read_in_a_later_turn_does_not_confirm_the_earlier_prompt(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/a.md', 0), user('never mind', 1),
                                      planner([call()], 2)]), [])

    def test_a_planner_step_without_a_status_does_not_confirm(self):
        step = planner([call()], 1)
        del step['status']
        self.assertEqual(invocations([user('go /glitch-execute plans/a.md', 0), step]), [])

    def test_a_proven_turn_end_clears_the_pending_request(self):
        final = {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE', 'content': 'probe ok'}
        self.assertEqual(invocations([user('go /glitch-execute plans/a.md', 0), final, planner([call()], 2)]), [])

    def test_the_capture_final_response_record_after_the_read_keeps_the_invocation(self):
        self.assertEqual(capture()[-1]['content'], 'probe ok')  # the separate final record the turn-end test relies on
        self.assertEqual(len(invocations(capture())), 1)

    def test_the_adapter_no_longer_asks_for_the_process_cwd(self):
        self.assertFalse(hasattr(agy, 'CWD_FROM_PROC'))

    def test_a_prompt_led_by_a_longer_command_still_confirms_its_real_mid_command(self):
        text = '/glitch-execute-preview plans/a.md then /glitch-execute plans/b.md'
        got = invocations([user(text, 0), planner([call()], 1)])
        self.assertEqual([(g['arg'], g['source']) for g in got], [('plans/b.md', 'skill_read')])

    def test_a_longer_command_is_not_a_second_token(self):
        text = 'try /glitch-execute-preview first, then /glitch-execute plans/a.md'
        got = invocations([user(text, 0), planner([call()], 1)])
        self.assertEqual([g['arg'] for g in got], ['plans/a.md'])

    def test_a_dotted_number_does_not_end_the_sentence(self):
        got = invocations([user("Don't use grok 1.0.100 for /glitch-execute plans/a.md", 0), planner([call()], 1)])
        self.assertEqual(got, [])

    def test_the_leading_command_with_the_skill_block_stays_user_command(self):
        records = [json.loads(line) for line in (DERIVED / 'transcript-leading-relative-read.jsonl').read_text().splitlines()]
        self.assertEqual([(g['arg'], g['source']) for g in invocations(records)],
                         [('plans/cp6-harmless-probe.md', 'user_command')])

    def test_tail_scan_goes_past_an_unconfirmed_mention_to_the_confirmed_invocation(self):
        steps = planner([{'name': 'update_steps', 'args': {'steps': '[{"status":"pending","title":"one"}]'}}], 3)
        pad = {'step_index': 9, 'source': 'MODEL', 'type': 'GENERIC', 'status': 'DONE', 'content': 'x' * 2000}
        records = [user('go /glitch-execute plans/old.md', 0), planner([call()], 1), steps] + [pad] * 6 \
            + [user('maybe /glitch-execute plans/new.md', 10), steps]
        got = invocations(records, common.Limits(tail_bytes=3000, max_bytes=1 << 20))
        self.assertEqual([g['arg'] for g in got], ['plans/old.md'])


if __name__ == '__main__':
    unittest.main()
