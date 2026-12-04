"""Grok adapter: a mid-sentence /glitch-execute (SKILLS-360 CP6 F1). Real capture + synthetic variants.

Capture (Grok 1.0.100 TUI, 4 Dec 2026): typed `Please run /glitch-execute plans/cp6-harmless-probe.md now`.
Grok writes a plain user_message_chunk (no displayAsSkill) and NO skill-load record; the model then reads
the skill's own SKILL.md and the plan with read_file, which Grok records as tool_call_update kind=read."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bin' / 'adapters'))
sys.path.insert(0, str(ROOT / 'bin'))
import common  # noqa: E402
import grok  # noqa: E402
import reader  # noqa: E402

FIXTURE = (ROOT / 'tests' / 'adapters' / 'grok' / 'sessions' / '%2Fvar%2Ftmp%2Fclaudekk-todo-probes-f-grok'
           / '01a240f6-0000-7000-8000-000000000b01' / 'updates.jsonl')
SKILL = '/opt/glitch/.agents/skills/glitch-execute/SKILL.md'
PLAN = 'plans/cp6-harmless-probe.md'
PLAN_PATH = '/opt/glitch/plans/cp6-harmless-probe.md'


def real():
    return [json.loads(line) for line in FIXTURE.read_text().splitlines()]


def user(text, meta=None):
    record = copy.deepcopy(real()[0])
    update = record['params']['update']
    update['content']['text'] = text
    if meta:
        update['content']['_meta'] = meta
    return record


def skill_call(path=SKILL, cid='call-1'):
    record = copy.deepcopy(real()[1])
    update = record['params']['update']
    update['toolCallId'] = cid
    update['rawInput']['target_file'] = path
    return record


def skill_update(path=SKILL, kind='read', cid='call-1', **extra):
    record = copy.deepcopy(real()[2])
    update = record['params']['update']
    update['toolCallId'] = cid
    update['kind'] = kind
    update['locations'] = [{'path': path}]
    update.update(extra)
    return record


def skill_read(path=SKILL, kind='read', cid='call-1', **extra):
    """The confirming pair as Grok writes it: the call, then its update with the same toolCallId."""
    return [skill_call(path, cid), skill_update(path, kind, cid, **extra)]


def result(cid='call-1', status='completed'):
    """The result record Grok writes when a tool call ends: a bare tool_call_update with status and rawOutput.
    Shaped from the probeuser capture (its write_todos calls); the trimmed plan-read capture dropped it."""
    return {'timestamp': 1796386223, 'method': 'session/update',
            'params': {'sessionId': 'x', 'update': {'sessionUpdate': 'tool_call_update', 'toolCallId': cid,
                                                    'status': status, 'rawOutput': {'type': 'ReadFile'}}}}


def plan_read(cid='p', status='completed'):
    """A plan read as Grok writes it: the call, its info update with the location, then the result (None: none)."""
    out = [skill_call(PLAN_PATH, cid), skill_update(PLAN_PATH, cid=cid)]
    return out + ([result(cid, status)] if status else [])


def turn_completed():
    return real()[-1]


def invocations(records):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'updates.jsonl'
        path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
        session = {'files': {'root': folder, 'updates': str(path)}}
        return grok.read(session, None, common.Limits())['invocations']


def full(records):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'updates.jsonl'
        path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
        return grok.read({'files': {'root': folder, 'updates': str(path)}}, None, common.Limits())


class ParallelRead(unittest.TestCase):
    """CP6 F8. Synthetic, shaped like the real capture's records: the model sends the skill read and the plan read
    together and the plan's update completes first. No real capture of that order exists (Grok ran them in turn)."""
    PLAN_PATH = '/opt/glitch/plans/cp6-harmless-probe.md'

    def test_a_plan_read_that_completes_before_the_skill_read_still_counts_as_after_the_invocation(self):
        records = [user('go /glitch-execute plans/cp6-harmless-probe.md'), skill_call(cid='s'),
                   skill_call(self.PLAN_PATH, cid='p'), skill_update(self.PLAN_PATH, cid='p'),
                   result('p'), skill_update(cid='s')]
        out = full(records)
        self.assertEqual([(i['arg'], i['source']) for i in out['invocations']], [(PLAN, 'skill_read')])
        touches = [t for t in out['plan_touch'] if t['path'] == self.PLAN_PATH]
        self.assertEqual(len(touches), 1)
        self.assertGreater(touches[0]['seq'], out['invocations'][0]['seq'])

    def test_a_plan_read_before_the_skill_call_is_still_not_after_it(self):
        records = [user('go /glitch-execute plans/cp6-harmless-probe.md'),
                   skill_call(self.PLAN_PATH, cid='p'), skill_update(self.PLAN_PATH, cid='p'),
                   result('p'), *skill_read(cid='s')]
        out = full(records)
        self.assertEqual(len(out['invocations']), 1)
        touches = [t for t in out['plan_touch'] if t['path'] == self.PLAN_PATH]
        self.assertLess(touches[0]['seq'], out['invocations'][0]['seq'])


class PlanTouchNeedsASuccessfulResult(unittest.TestCase):
    """CP6 F10: a plan touch is a call whose result says completed, dated by that result (CONTRACT.md)."""
    PROMPT = 'go /glitch-execute plans/cp6-harmless-probe.md'

    def touches(self, *records):
        out = full([user(self.PROMPT), *skill_read(cid='s'), *records])
        return [t for t in out['plan_touch'] if t['path'] == PLAN_PATH], out

    def test_a_completed_plan_read_is_a_touch_dated_by_its_result(self):
        records = [user(self.PROMPT), *skill_read(cid='s'), *plan_read()]
        touches, out = self.touches(*plan_read())
        self.assertEqual([t['seq'] for t in touches], [len(records) - 1])
        self.assertGreater(touches[0]['seq'], out['invocations'][0]['seq'])

    def test_a_failed_plan_read_is_no_touch(self):
        for status in ('failed', 'cancelled', 'error'):
            self.assertEqual(self.touches(*plan_read(status=status))[0], [], status)

    def test_a_plan_read_with_no_result_is_no_touch(self):
        self.assertEqual(self.touches(*plan_read(status=None))[0], [])

    def test_a_result_that_names_no_call_of_ours_is_no_touch(self):
        self.assertEqual(self.touches(*plan_read(status=None), result('other'))[0], [])

    def test_a_failure_after_the_completed_result_takes_the_touch_back(self):
        self.assertEqual(self.touches(*plan_read(), result('p', 'failed'))[0], [])

    def test_a_streaming_status_before_the_result_is_not_a_failure(self):
        self.assertEqual(len(self.touches(skill_call(PLAN_PATH, 'p'), skill_update(PLAN_PATH, cid='p'),
                                          result('p', 'in_progress'), result('p'))[0]), 1)


class MidText(unittest.TestCase):
    def test_real_capture_shows_the_plan(self):
        got = invocations(real())
        self.assertEqual([(g['arg'], g['source']) for g in got], [(PLAN, 'skill_read')])

    def test_real_capture_keeps_the_todo_list_and_the_plan_touch(self):
        with tempfile.TemporaryDirectory() as folder:
            session = {'files': {'root': str(FIXTURE.parent), 'updates': str(FIXTURE)}}
            out = grok.read(session, None, common.Limits())
        self.assertEqual(out['todo_status'], 'ok')
        self.assertEqual(out['plan_touch'], [])  # the trimmed capture dropped the result record: a call alone is no touch
        records = real()
        records.insert(5, result('call-0000b101-plan-read'))  # after the plan read's info update, before `plan`
        self.assertEqual([t['path'] for t in full(records)['plan_touch']], [PLAN_PATH])

    def test_typed_text_without_the_skill_read_is_not_trusted(self):
        self.assertEqual(invocations([user('please do not run /glitch-execute plans/x.md')]), [])

    def test_skill_read_without_user_token_is_not_trusted(self):
        self.assertEqual(invocations([user('please run the plan'), *skill_read()]), [])

    def test_read_of_another_skill_does_not_confirm(self):
        other = '/opt/glitch/.agents/skills/glitch-plan/SKILL.md'
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), *skill_read(other)]), [])

    def test_a_non_read_record_does_not_confirm(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), *skill_read(kind='edit')]), [])

    def test_inside_a_path_is_not_a_token(self):
        self.assertEqual(invocations([user('see x/glitch-execute plans/y.md'), *skill_read()]), [])

    def test_a_host_turn_is_not_a_user_prompt(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md', {'hostTurn': True}), *skill_read()]), [])

    def test_skill_read_after_a_later_prompt_does_not_count_for_the_earlier_one(self):
        self.assertEqual(invocations([user('a /glitch-execute plans/one.md'), user('now something else'),
                                      *skill_read()]), [])

    def test_later_prompt_wins(self):
        got = invocations([user('a /glitch-execute plans/one.md'), *skill_read(),
                           user('b /glitch-execute plans/two.md'), *skill_read()])
        self.assertEqual([g['arg'] for g in got], ['plans/one.md', 'plans/two.md'])

    def test_a_typed_skill_command_is_still_a_user_command(self):
        got = invocations([user('/glitch-execute plans/x.md', {'displayAsSkill': True})])
        self.assertEqual([(g['arg'], g['source']) for g in got], [('plans/x.md', 'user_command')])

    def test_two_command_tokens_in_one_prompt_emit_nothing(self):
        text = 'run /glitch-execute plans/a.md or /glitch-execute plans/b.md'
        self.assertEqual(invocations([user(text), *skill_read()]), [])

    def test_a_negated_token_emits_nothing(self):
        for text in ("don't /glitch-execute plans/a.md", 'do not run /glitch-execute plans/a.md',
                     'never /glitch-execute plans/a.md', 'please not /glitch-execute plans/a.md'):
            self.assertEqual(invocations([user(text), *skill_read()]), [], text)

    def test_a_negation_in_an_earlier_sentence_does_not_block(self):
        got = invocations([user("Don't panic. Now run /glitch-execute plans/a.md"), *skill_read()])
        self.assertEqual([g['arg'] for g in got], ['plans/a.md'])

    def test_an_update_without_its_call_does_not_confirm(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), skill_update()]), [])

    def test_an_update_with_another_call_id_does_not_confirm(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), skill_call(cid='a'),
                                      skill_update(cid='b')]), [])

    def test_a_call_of_another_file_does_not_confirm_the_skill_update(self):
        other = '/opt/glitch/plans/cp6-harmless-probe.md'
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), skill_call(other),
                                      skill_update(cid='call-1')]), [])

    def test_a_failed_update_does_not_confirm(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), skill_call(),
                                      skill_update(status='failed')]), [])

    def test_a_later_failed_update_of_the_confirming_call_takes_the_request_back(self):
        later = copy.deepcopy(skill_update())
        later['params']['update'].pop('locations', None)
        later['params']['update']['status'] = 'failed'
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), *skill_read(), later]), [])

    def test_a_later_completed_update_keeps_the_request(self):
        later = copy.deepcopy(skill_update())
        later['params']['update']['status'] = 'completed'
        got = invocations([user('go /glitch-execute plans/x.md'), *skill_read(), later])
        self.assertEqual([g['arg'] for g in got], ['plans/x.md'])

    def test_a_failure_after_turn_completed_leaves_the_confirmed_request(self):
        later = copy.deepcopy(skill_update(status='failed'))
        got = invocations([user('go /glitch-execute plans/x.md'), *skill_read(), turn_completed(), later])
        self.assertEqual(len(got), 1)

    def test_a_longer_command_is_not_a_second_token(self):
        got = invocations([user('try /glitch-execute-preview, then /glitch-execute plans/a.md'), *skill_read()])
        self.assertEqual([g['arg'] for g in got], ['plans/a.md'])

    def test_a_dotted_number_does_not_end_the_sentence(self):
        self.assertEqual(invocations([user("Don't use 1.0.100 or /glitch-execute plans/a.md"), *skill_read()]), [])

    def test_the_docstring_calls_the_read_update_attempt_evidence(self):
        self.assertIn('ATTEMPT evidence', grok.__doc__)

    def test_turn_completed_clears_the_pending_request(self):
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), skill_call(), turn_completed(),
                                      skill_update()]), [])

    def test_a_late_update_is_not_paired_with_the_next_prompt(self):
        self.assertEqual(invocations([user('a /glitch-execute plans/one.md'), skill_call(), turn_completed(),
                                      user('b /glitch-execute plans/two.md'), skill_update()]), [])

    def test_tail_scan_goes_past_an_unconfirmed_mention_to_the_confirmed_invocation(self):
        pad = copy.deepcopy(real()[2])
        pad['params']['update'] = {'sessionUpdate': 'agent_message_chunk',
                                   'content': {'type': 'text', 'text': 'x' * 2000}}
        records = [user('go /glitch-execute plans/old.md'), *skill_read(), real()[5]] + [pad] * 6 \
            + [user('maybe /glitch-execute plans/new.md'), real()[5]]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'updates.jsonl'
            path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
            session = {'files': {'root': folder, 'updates': str(path)}}
            small = common.Limits(tail_bytes=3000, max_bytes=1 << 20)
            got = grok.read(session, None, small)['invocations']
        self.assertEqual([g['arg'] for g in got], ['plans/old.md'])

    def test_the_skill_read_is_counted_once(self):
        got = invocations([user('go /glitch-execute plans/x.md'), *skill_read(), *skill_read()])
        self.assertEqual(len(got), 1)

    def test_a_failed_call_does_not_hide_a_completed_one_whichever_comes_first(self):
        fail = skill_update(cid='a', status='failed')
        ok = skill_read(cid='b')
        for order in ([skill_call(cid='a'), skill_update(cid='a'), *ok, fail],
                      [skill_call(cid='a'), skill_update(cid='a'), fail, *ok],
                      [*ok, skill_call(cid='a'), skill_update(cid='a'), fail]):
            got = invocations([user('go /glitch-execute plans/x.md'), *order])
            self.assertEqual([g['arg'] for g in got], ['plans/x.md'])
            self.assertEqual(len(got), 1)

    def test_a_host_chunk_between_the_update_and_the_failure_still_retracts(self):
        host = user('host text', {'hostTurn': True})
        fail = skill_update(status='failed')
        self.assertEqual(invocations([user('go /glitch-execute plans/x.md'), *skill_read(), host, fail]), [])

    def test_a_host_chunk_does_not_reset_the_turn(self):
        host = user('host text', {'hostTurn': True})
        got = invocations([user('go /glitch-execute plans/x.md'), host, *skill_read()])
        self.assertEqual(len(got), 1)


REAL_RUN = (ROOT / 'tests' / 'adapters' / 'grok' / 'sessions' / '%2Fopt%2Fglitch'
            / '01a242c2-b804-7c13-8713-ba42f47f86c4' / 'updates.jsonl')
REAL_PLAN_CALL = 'call-bfa9e43a-3103-4ce5-8721-ee56106918fd-4'


def real_run_label(edit=None) -> tuple[dict, str | None]:
    """(adapter result, plan label) for the REAL run, with the capture's /opt/glitch moved to a throwaway root."""
    with tempfile.TemporaryDirectory(prefix='tern-todo-grok-root-') as tmp:
        for name in ('.claude/scripts/plan_check.py', '.claude/skills/glitch-execute/SKILL.md',
                     'plans/cp6-harmless-probe.md'):
            target = Path(tmp) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('# Probe plan\n\n- probe alpha\n')
        records = [json.loads(line.replace('/opt/glitch', tmp)) for line in REAL_RUN.read_text().splitlines()]
        if edit:
            records = edit(records)
        out = full(records)
        plan = reader.plan_section(out['invocations'], out['plan_touch'], tmp, tmp)
    return out, plan['label']


def _update_of(record):
    return record['params']['update']


class RealRunTest(unittest.TestCase):
    """CP6 F11: Grok Build (pane showed 1.0.100; no file in the capture records the version), einh's own
    `/glitch-execute plans/cp6-harmless-probe.md` run. A typed skill command (displayAsSkill), so no skill read.
    The plan read is a tool_call, an info update (kind read, locations, no status) and, later, a bare
    tool_call_update with status completed and rawOutput.FileContent. The failure form of a read is NOT captured:
    the twin below uses `failed`, a guess."""

    def test_the_real_run_is_executing_and_keeps_the_real_todo_list(self):
        out, label = real_run_label()
        self.assertEqual(label, 'Executing')
        self.assertEqual([(i['arg'], i['source']) for i in out['invocations']], [(PLAN, 'user_command')])
        self.assertEqual(out['todo_status'], 'ok')
        self.assertEqual(out['todos'], [{'text': 'probe alpha', 'state': 'done'},
                                        {'text': 'probe beta', 'state': 'active'},
                                        {'text': 'probe gamma', 'state': 'pending'}])

    def test_the_real_plan_result_is_a_bare_update_after_the_info_update(self):
        records = [json.loads(line) for line in REAL_RUN.read_text().splitlines()]
        mine = [_update_of(r) for r in records if _update_of(r).get('toolCallId') == REAL_PLAN_CALL]
        self.assertEqual([u['sessionUpdate'] for u in mine], ['tool_call', 'tool_call_update', 'tool_call_update'])
        self.assertNotIn('status', mine[1])  # the info update carries kind and locations but no status
        self.assertNotIn('locations', mine[2])  # the result carries the status but no location
        self.assertEqual(mine[2]['status'], 'completed')
        self.assertEqual(mine[2]['rawOutput']['type'], 'ReadFile')

    def test_the_plan_touch_is_dated_by_the_result_after_the_invocation(self):
        out, _ = real_run_label()
        touches = [t for t in out['plan_touch'] if t['path'].endswith('/plans/cp6-harmless-probe.md')]
        self.assertEqual(len(touches), 1)
        self.assertGreater(touches[0]['seq'], out['invocations'][0]['seq'])

    def test_without_the_plan_reads_result_the_label_is_last_requested(self):
        def drop(records):
            return [r for r in records if not (_update_of(r).get('toolCallId') == REAL_PLAN_CALL
                                               and _update_of(r).get('status') == 'completed')]
        out, label = real_run_label(drop)
        self.assertFalse([t for t in out['plan_touch'] if t['path'].endswith('cp6-harmless-probe.md')])
        self.assertEqual(label, 'Last requested plan')

    def test_with_a_failed_status_on_the_plan_reads_result_the_label_is_last_requested(self):
        def fail(records):  # failure form is a guess: Grok's own failed read was never captured
            for record in records:
                update = _update_of(record)
                if update.get('toolCallId') == REAL_PLAN_CALL and update.get('status') == 'completed':
                    update['status'] = 'failed'
            return records
        out, label = real_run_label(fail)
        self.assertFalse([t for t in out['plan_touch'] if t['path'].endswith('cp6-harmless-probe.md')])
        self.assertEqual(label, 'Last requested plan')


if __name__ == '__main__':
    unittest.main()
