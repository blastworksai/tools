"""omp adapter: v18 skill invocation and "Executing" evidence (SKILLS-360 CP6 F4). Synthetic text only.

Fixtures tests/adapters/omp/v18/*.jsonl are trimmed records of a real omp 18.22.0 session (ompkk, 4 Dec 2026).
omp 18 does not parse `/glitch-execute <arg>` as a command: the line stays a plain user message and the
model loads the skill with `read skill://glitch-execute`.  The user's own token plus that confirmed load is
the weak confirmation (source `skill_read`; the reader never opens such a plan across accounts).

Unproven: omp's parentId tree.  No complete capture of a branch switch exists, so nothing here claims
same-turn proof on a branched history; the scan reads the file in order."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bin' / 'adapters'))
import common  # noqa: E402
import omp  # noqa: E402

FIX = ROOT / 'tests' / 'adapters' / 'omp' / 'v18'
CWD = '/var/tmp/claudekk-todo-probes-f/omp'


def load(name):
    return [json.loads(line) for line in (FIX / name).read_text().splitlines() if line.strip()]


def run(records, cwd=CWD, tail_bytes=None):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 's.jsonl'
        path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
        limits = common.Limits(tail_bytes=tail_bytes, max_bytes=1 << 20) if tail_bytes else common.Limits()
        return omp.read({'files': {'root': folder, 'session': str(path)}, 'cwd': cwd}, None, limits)


def user(text, n):
    return {'type': 'message', 'id': f'u{n}', 'message': {'role': 'user', 'attribution': 'user',
                                                         'content': [{'type': 'text', 'text': text}]}}


def call(tool_id, path, n, name='read'):
    return {'type': 'message', 'id': f'a{n}', 'message': {'role': 'assistant', 'content': [
        {'type': 'toolCall', 'id': tool_id, 'name': name, 'arguments': {'path': path}}]}}


def skill_result(tool_id, n, name='glitch-execute', error=False):
    return {'type': 'message', 'id': f'r{n}', 'message': {'role': 'toolResult', 'toolCallId': tool_id,
            'toolName': 'read', 'isError': error, 'content': [
                {'type': 'text', 'text': f'[Skill file: /w/.omp/skills/{name}/SKILL.md]\n---\nname: {name}'}]}}


def args(out):
    return [i['arg'] for i in out['invocations']]


class RealCaptures(unittest.TestCase):
    def test_typed_command_v18(self):
        out = run(load('session-v18-typed.jsonl'))
        self.assertEqual(args(out), ['plans/cp6-harmless-probe.md'])
        self.assertEqual(out['invocations'][0]['source'], 'skill_read')

    def test_midsentence_command_v18(self):
        out = run(load('session-v18-midtext.jsonl'))
        self.assertEqual(args(out), ['plans/cp6-harmless-probe.md'])
        self.assertEqual([t['text'] for t in out['todos']], ['probe alpha', 'probe beta', 'probe gamma'])
        self.assertEqual(out['todo_status'], 'ok')

    def test_executing_evidence_v18_resolves_relative_read_against_session_cwd(self):
        out = run(load('session-v18-midtext.jsonl'))
        self.assertIn(CWD + '/plans/cp6-harmless-probe.md', [t['path'] for t in out['plan_touch']])

    def test_relative_read_without_cwd_is_not_evidence(self):
        out = run(load('session-v18-midtext.jsonl'), cwd=None)
        self.assertEqual(out['plan_touch'], [])

    def test_19_style_skill_prompt_still_counts(self):
        record = {'type': 'custom_message', 'customType': 'skill-prompt', 'attribution': 'user',
                  'details': {'name': 'glitch-execute', 'args': 'plans/x.md', 'prompt': '/skill:glitch-execute plans/x.md'}}
        self.assertEqual(args(run([{'type': 'session', 'cwd': CWD}, record])), ['plans/x.md'])


class Trust(unittest.TestCase):
    def test_token_alone_is_not_trusted(self):
        self.assertEqual(run([user('go /glitch-execute plans/x.md', 0)])['invocations'], [])

    def test_skill_read_without_user_token_is_not_trusted(self):
        out = run([user('please run the plan', 0), call('t1', 'skill://glitch-execute', 1), skill_result('t1', 2)])
        self.assertEqual(out['invocations'], [])

    def test_other_skill_is_not_trusted(self):
        out = run([user('go /glitch-execute plans/x.md', 0), call('t1', 'skill://other', 1),
                   skill_result('t1', 2, name='other')])
        self.assertEqual(out['invocations'], [])

    def test_failed_load_is_not_trusted(self):
        out = run([user('go /glitch-execute plans/x.md', 0), call('t1', 'skill://glitch-execute', 1),
                   skill_result('t1', 2, error=True)])
        self.assertEqual(out['invocations'], [])

    def test_load_after_a_later_prompt_does_not_count_for_the_earlier_one(self):
        out = run([user('a /glitch-execute plans/one.md', 0), call('t1', 'skill://glitch-execute', 1),
                   user('what is up', 2), skill_result('t1', 3)])
        self.assertEqual(out['invocations'], [])

    def test_agent_attributed_message_is_not_a_prompt(self):
        record = user('go /glitch-execute plans/x.md', 0)
        record['message']['attribution'] = 'agent'
        out = run([record, call('t1', 'skill://glitch-execute', 1), skill_result('t1', 2)])
        self.assertEqual(out['invocations'], [])

    def test_later_prompt_wins_and_trailing_punctuation_is_dropped(self):
        out = run([user('a /glitch-execute plans/one.md', 0), call('t1', 'skill://glitch-execute', 1), skill_result('t1', 2),
                   user('now /glitch-execute plans/two.md.', 3), call('t2', 'skill://glitch-execute', 4), skill_result('t2', 5)])
        self.assertEqual(args(out), ['plans/one.md', 'plans/two.md'])

    def test_token_inside_a_path_is_not_a_command(self):
        out = run([user('see x/glitch-execute plans/y.md', 0), call('t1', 'skill://glitch-execute', 1), skill_result('t1', 2)])
        self.assertEqual(out['invocations'], [])

    def test_unconfirmed_mention_does_not_hide_an_older_confirmed_plan(self):
        filler = [{'type': 'message', 'id': f'f{k}', 'message': {'role': 'assistant', 'content': [
            {'type': 'text', 'text': 'x' * 200}]}} for k in range(40)]
        records = ([{'type': 'session', 'cwd': CWD}, user('go /glitch-execute plans/a.md', 0),
                    call('t1', 'skill://glitch-execute', 1), skill_result('t1', 2)] + filler
                   + [user('maybe /glitch-execute plans/b.md', 3)])
        self.assertEqual(args(run(records, tail_bytes=1500)), ['plans/a.md'])


class SkillReadRules(unittest.TestCase):
    def one(self, text, extra=()):
        return run([user(text, 0), call('t1', 'skill://glitch-execute', 1), skill_result('t1', 2), *extra])

    def test_two_tokens_are_not_confirmed(self):
        self.assertEqual(self.one('go /glitch-execute plans/a.md and /glitch-execute plans/b.md')['invocations'], [])

    def test_negated_token_is_not_confirmed(self):
        for lead in ("do not run", "Don't run", "never run", "please do not"):
            self.assertEqual(self.one(f'{lead} /glitch-execute plans/a.md')['invocations'], [], lead)

    def test_negation_in_an_earlier_sentence_does_not_block(self):
        self.assertEqual(args(self.one('That is not it. Run /glitch-execute plans/a.md')), ['plans/a.md'])

    def test_a_longer_command_is_not_a_second_token(self):
        self.assertEqual(args(self.one('try /glitch-execute-preview then /glitch-execute plans/a.md')), ['plans/a.md'])

    def test_a_dotted_number_does_not_end_the_sentence(self):
        self.assertEqual(self.one("Don't use omp 18.22.0 to run /glitch-execute plans/a.md")['invocations'], [])

    def test_quoted_operand_is_kept_exact(self):
        self.assertEqual(args(self.one('go /glitch-execute "plans/a b.md."')), ['plans/a b.md.'])
        self.assertEqual(args(self.one('go /glitch-execute plans/a.md.')), ['plans/a.md'])

    def test_repeated_reads_are_consumed_once_and_keep_the_touch(self):
        out = run([user('go /glitch-execute plans/a.md', 0), call('t1', 'skill://glitch-execute', 1),
                   skill_result('t1', 2), call('t2', 'plans/a.md', 3), call('t3', 'skill://glitch-execute', 4),
                   skill_result('t3', 5)])
        self.assertEqual(args(out), ['plans/a.md'])
        self.assertEqual([t['seq'] for t in out['plan_touch']], [3])

    def test_two_reads_in_flight_confirm_once(self):
        out = run([user('go /glitch-execute plans/a.md', 0), call('t1', 'skill://glitch-execute', 1),
                   call('t2', 'skill://glitch-execute', 2), skill_result('t1', 3), skill_result('t2', 4)])
        self.assertEqual(args(out), ['plans/a.md'])

    def test_a_read_after_the_turn_ended_does_not_confirm(self):
        end = {'type': 'message', 'id': 'e', 'message': {'role': 'assistant', 'stopReason': 'stop', 'content': []}}
        out = run([user('go /glitch-execute plans/a.md', 0), call('t1', 'skill://glitch-execute', 1), end,
                   skill_result('t1', 3)])
        self.assertEqual(out['invocations'], [])

    def test_skill_prompt_record_is_still_a_skill_load(self):
        record = {'type': 'custom_message', 'customType': 'skill-prompt', 'attribution': 'user',
                  'details': {'name': 'glitch-execute', 'args': 'plans/x.md'}}
        self.assertEqual(run([{'type': 'session', 'cwd': CWD}, record])['invocations'][0]['source'], 'skill_load')


class Touch(unittest.TestCase):
    def test_empty_or_relative_cwd_or_url_gives_no_touch(self):
        for cwd in ('', 'rel/dir', 'file:/x'):
            self.assertEqual(run([call('t1', 'plans/x.md', 0)], cwd=cwd)['plan_touch'], [], cwd)

    def test_absolute_path_is_kept(self):
        out = run([call('t1', '/w/plans/x.md', 0)])
        self.assertEqual(out['plan_touch'], [{'path': '/w/plans/x.md', 'seq': 0}])

    def test_dotdot_and_urls_are_refused(self):
        out = run([call('t1', '../x.md', 0), call('t2', 'skill://glitch-execute', 1), call('t3', 'a/../../x.md', 2)])
        self.assertEqual(out['plan_touch'], [])


class SharedHelpers(unittest.TestCase):
    """common.weak_plan_arg and common.safe_join, the pieces the four weak adapters share."""

    def test_one_boundary_for_the_token_and_the_operand(self):
        for text in ('/glitch-execute-preview plans/a.md', 'x/glitch-execute plans/a.md', 'a /glitch-execute'):
            self.assertIsNone(common.weak_plan_arg(text), text)
        self.assertEqual(common.weak_plan_arg('a /glitch-execute\tplans/a.md'), 'plans/a.md')
        self.assertEqual(common.weak_plan_arg('a $glitch-execute plans/a.md'), 'plans/a.md')

    def test_a_period_between_digits_is_not_a_sentence_end(self):
        self.assertIsNone(common.weak_plan_arg("don't 1.0.100 /glitch-execute plans/a.md"))
        self.assertEqual(common.weak_plan_arg("Don't panic. /glitch-execute plans/a.md"), 'plans/a.md')

    def test_safe_join_needs_a_strict_descendant_of_the_normalised_cwd(self):
        self.assertIsNone(common.safe_join('/', '.'))
        self.assertIsNone(common.safe_join('/a/b/', '.'))
        self.assertIsNone(common.safe_join('/a', '/a'))
        self.assertEqual(common.safe_join('/', 'x.md'), '/x.md')
        self.assertEqual(common.safe_join('/a//b/', 'x.md'), '/a/b/x.md')
        self.assertEqual(common.safe_join('/a', '/a/x.md'), '/a/x.md')
        self.assertIsNone(common.safe_join('/a', '/ab/x.md'))

    def test_safe_join_collapses_leading_slashes_on_both_paths(self):
        # POSIX keeps a leading `//` as its own root; we treat any run of leading slashes as one root.
        self.assertIsNone(common.safe_join('/', '//'))
        self.assertIsNone(common.safe_join('//', '/'))
        self.assertEqual(common.safe_join('//', '/x.md'), '/x.md')  # an absolute rel below the cwd is kept
        self.assertEqual(common.safe_join('//a', '//a/x.md'), '/a/x.md')
        self.assertEqual(common.safe_join('//', 'x.md'), '/x.md')


if __name__ == '__main__':
    unittest.main()
