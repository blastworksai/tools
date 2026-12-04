"""Claude adapter: a mid-sentence /glitch-execute run by the model's Skill call (SKILLS-360 CP5). Synthetic text only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bin' / 'adapters'))
import claude  # noqa: E402
import common  # noqa: E402


def prompt(text, n):
    return {'type': 'user', 'uuid': f'u{n}', 'message': {'role': 'user', 'content': text}}


def skill(tool_id, args, n, skill_name='glitch-execute'):
    return {'type': 'assistant', 'uuid': f'a{n}', 'message': {'role': 'assistant', 'content': [
        {'type': 'tool_use', 'id': tool_id, 'name': 'Skill', 'input': {'skill': skill_name, 'args': args}}]}}


def result(tool_id, n, command='glitch-execute'):
    return {'type': 'user', 'uuid': f'r{n}', 'toolUseResult': {'success': True, 'commandName': command},
            'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': tool_id, 'content': 'ok'}]}}


def invocations(records):
    return claude._scan(records)[0]


class MidText(unittest.TestCase):
    def test_matching_skill_call_is_trusted(self):
        got = invocations([prompt('Nightwatch is on. /glitch-execute plans/x.md', 0), skill('t1', 'plans/x.md', 1),
                           result('t1', 2)])
        self.assertEqual(got, [{'arg': 'plans/x.md', 'source': 'user_text', 'seq': 2}])

    def test_no_skill_call(self):
        self.assertEqual(invocations([prompt('go /glitch-execute plans/x.md', 0)]), [])

    def test_args_differ(self):
        self.assertEqual(invocations([prompt('go /glitch-execute plans/x.md', 0), skill('t1', 'plans/evil.md', 1),
                                      result('t1', 2)]), [])

    def test_model_call_without_user_text(self):
        self.assertEqual(invocations([prompt('please run the plan', 0), skill('t1', 'plans/x.md', 1),
                                      result('t1', 2)]), [])

    def test_inside_a_path(self):
        self.assertEqual(invocations([prompt('see x/glitch-execute plans/y.md', 0), skill('t1', 'plans/y.md', 1),
                                      result('t1', 2)]), [])

    def test_result_without_command_name(self):
        self.assertEqual(invocations([prompt('go /glitch-execute plans/x.md', 0), skill('t1', 'plans/x.md', 1),
                                      result('t1', 2, command='other')]), [])

    def test_later_prompt_wins(self):
        got = invocations([prompt('a /glitch-execute plans/one.md', 0), skill('t1', 'plans/one.md', 1), result('t1', 2),
                           prompt('b /glitch-execute plans/two.md', 3), skill('t2', 'plans/two.md', 4), result('t2', 5)])
        self.assertEqual([g['arg'] for g in got], ['plans/one.md', 'plans/two.md'])
        self.assertEqual(got[-1]['seq'], 5)

    def test_skill_call_from_earlier_prompt_does_not_count_for_later(self):
        got = invocations([prompt('a /glitch-execute plans/one.md', 0), skill('t1', 'plans/one.md', 1),
                           prompt('b /glitch-execute plans/two.md', 2), result('t1', 3)])
        self.assertEqual(got, [])



    def test_text_and_image_prompt_clears_pending_match(self):
        image = {'type': 'user', 'uuid': 'u3', 'message': {'role': 'user', 'content': [
            {'type': 'text', 'text': 'look at this'}, {'type': 'image', 'source': {}}]}}
        got = invocations([prompt('a /glitch-execute plans/one.md', 0), image, skill('t1', 'plans/one.md', 1),
                           result('t1', 2)])
        self.assertEqual(got, [])

    def test_image_prompt_still_supplies_its_argument(self):
        image = {'type': 'user', 'uuid': 'u0', 'message': {'role': 'user', 'content': [
            {'type': 'image', 'source': {}}, {'type': 'text', 'text': 'resume /glitch-execute plans/x.md'}]}}
        got = invocations([image, skill('t1', 'plans/x.md', 1), result('t1', 2)])
        self.assertEqual(got, [{'arg': 'plans/x.md', 'source': 'user_text', 'seq': 2}])

    def test_trailing_sentence_punctuation(self):
        got = invocations([prompt('Please run /glitch-execute plans/x.md.', 0), skill('t1', 'plans/x.md', 1),
                           result('t1', 2)])
        self.assertEqual(got, [{'arg': 'plans/x.md', 'source': 'user_text', 'seq': 2}])
        got = invocations([prompt('run /glitch-execute plans/x.md), ok?', 0), skill('t1', 'plans/x.md', 1),
                           result('t1', 2)])
        self.assertEqual([g['arg'] for g in got], ['plans/x.md'])

    def test_skill_args_are_compared_exactly(self):
        # Review r6: the model passed a different path (trailing period); never shown as the user's plan.
        self.assertEqual(invocations([prompt('run /glitch-execute plans/x.md', 0), skill('t1', 'plans/x.md.', 1),
                                      result('t1', 2)]), [])


class TailStop(unittest.TestCase):
    """The tail read stops at a /clear boundary or a trusted invocation, never at a mere mention."""

    def _read(self, records):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 's.jsonl'
            path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
            session = {'files': {'root': folder, 'tasks': str(Path(folder) / 'tasks'), 'transcript': str(path)}}
            return claude.read(session, None, common.Limits(tail_bytes=1500, max_bytes=1 << 20))

    def _filler(self, count):
        return [{'type': 'assistant', 'uuid': f'f{k}', 'message': {'role': 'assistant', 'content': [
            {'type': 'text', 'text': 'x' * 200}]}} for k in range(count)]

    def test_unconfirmed_mention_does_not_hide_older_confirmed_plan(self):
        records = ([prompt('go /glitch-execute plans/a.md', 0), skill('t1', 'plans/a.md', 1), result('t1', 2)]
                   + self._filler(40) + [prompt('maybe /glitch-execute plans/b.md', 3)])
        got = self._read(records)['invocations']
        self.assertEqual([g['arg'] for g in got], ['plans/a.md'])

    def test_clear_boundary_stops_the_tail(self):
        boundary = {'type': 'derived-from', 'sessions': [{'via': 'clear'}]}
        out = self._read([prompt('go /glitch-execute plans/a.md', 0), skill('t1', 'plans/a.md', 1), result('t1', 2),
                          boundary] + self._filler(3))
        self.assertTrue(out['boundary_seen'])
        self.assertEqual(out['invocations'], [])


if __name__ == '__main__':
    unittest.main()
