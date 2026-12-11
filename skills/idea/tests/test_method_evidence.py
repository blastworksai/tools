"""Method stage table and method record codec: exact bytes, parser rules and hand-off text."""
import copy
import hashlib
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'idea/scripts'))
import idea_domain as domain
import idea_method_evidence as codec
from idea_domain import MAX_INPUT, IdeaError

IDEA = 'idea_' + 'a' * 32
STAMP = '2026-12-11T00:00:00Z'
BRIEF = '# Brief\n\nProblem and users.\n'
PRD = '# PRD\n\nRequirements.\n'
ARCH = '# Architecture\n\nComponents.\n'
STORIES = ('## Story 1: First slice\n\nAcceptance: lid is clean\n\n'
           '## Story 2: Second slice\n\nAcceptance: lid stays clean\n')
BUDGET = '## Cap\n\nThree days.\n\n## Cut list\n\nPolish first.\n\n## Stop rule\n\nStop at the cap.\n'
EXPERIMENT = '## Hypothesis\n\nIt cleans.\n\n## Measure\n\nA trial.\n\n## Stop rule\n\nTwo failures stop.\n'
TEXTS = {'brief.md': BRIEF, 'prd.md': PRD, 'architecture.md': ARCH, 'stories.md': STORIES,
         'budget.md': BUDGET, 'experiment.md': EXPERIMENT}


def sketch(*methods):
    return [dict(title='Item ' + str(i), method=m) for i, m in enumerate(methods)]


def stages_for(method, *items):
    return domain.method_stage_plan(dict(selection=method), dict(sketch=sketch(*items)))


def documents_for(stages, texts=None):
    texts = TEXTS if texts is None else texts
    return [dict(stage_index=index, relative=name, raw=texts[name].encode('utf-8'))
            for index, stage in enumerate(stages)
            for name, _ in domain.METHOD_STAGES[stage['method']]['docs']]


def record_for(stages, documents):
    return codec.build_record(IDEA, 3, stages, documents, 'operator', STAMP)


def reader(files):
    return lambda index, name: files.get((index, name))


class StagePlanTests(unittest.TestCase):
    def test_bmad_overall_plus_experiment_item_in_second_position(self):
        stages = stages_for('bmad', None, 'experiment-led')
        self.assertEqual(len(stages), 2)
        self.assertEqual(stages[0], dict(scope='idea', position=None, title=None, method='bmad',
                                        skill='idea-bmad', subdir=''))
        self.assertEqual(stages[1], dict(scope='item', position=2, title='Item 1', method='experiment-led',
                                        skill='idea-experiment', subdir='item-2'))

    def test_full_plan_up_front_with_one_experiment_item_has_one_item_stage(self):
        stages = stages_for('bounded-plan', 'experiment-led')
        self.assertEqual(stages, [dict(scope='item', position=1, title='Item 0', method='experiment-led',
                                      skill='idea-experiment', subdir='item-1')])

    def test_bmad_with_two_bmad_items_has_three_stages(self):
        stages = stages_for('bmad', 'bmad', 'bmad')
        self.assertEqual([s['scope'] for s in stages], ['idea', 'item', 'item'])
        self.assertEqual([s['position'] for s in stages], [None, 1, 2])
        self.assertEqual([s['subdir'] for s in stages], ['', 'item-1', 'item-2'])
        self.assertTrue(all(s['method'] == 'bmad' and s['skill'] == 'idea-bmad' for s in stages))

    def test_bounded_plan_with_no_staged_items_is_empty(self):
        self.assertEqual(domain.method_stage_plan(dict(selection='bounded-plan'), dict(sketch=[])), [])
        self.assertEqual(domain.method_stage_plan(dict(selection='bounded-plan'), {}), [])
        self.assertEqual(domain.method_stage_plan(dict(selection=None), dict(sketch=sketch('bmad'))),
                         [dict(scope='item', position=1, title='Item 0', method='bmad',
                               skill='idea-bmad', subdir='item-1')])

    def test_retired_unknown_and_missing_methods_give_no_stage(self):
        self.assertEqual(stages_for('adaptive-slices'), [])
        self.assertEqual(stages_for('adaptive-slices', 'adaptive-slices'), [])
        self.assertEqual(stages_for('bmad', 'adaptive-slices', 'no-such-method', None), [
            dict(scope='idea', position=None, title=None, method='bmad', skill='idea-bmad', subdir='')])
        self.assertEqual(domain.method_stage_plan({}, {}), [])


class CodecRoundTripTests(unittest.TestCase):
    def refused(self, callback, code):
        with self.assertRaises(IdeaError) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)

    def test_crlf_no_final_newline_and_multibyte_text_roundtrip(self):
        stages = stages_for('bmad')
        texts = dict(TEXTS, **{'brief.md': '# Brief\r\n\r\nCafé 💡 stays\r\nsecond line',
                               'prd.md': '# PRD\n\nNo final newline'})
        record = record_for(stages, documents_for(stages, texts))
        raw = codec.encode_record(record)
        link = codec.record_link(raw)
        sha = hashlib.sha256(raw).hexdigest()
        self.assertEqual(link, dict(record_id=sha, sha256=sha))
        decoded = codec.decode_record(raw)
        self.assertEqual(decoded, record)
        by_name = {entry['path']: entry for entry in decoded['documents']}
        self.assertEqual(by_name['brief.md']['text'], texts['brief.md'])
        self.assertIn('\r\n', by_name['brief.md']['text'])
        self.assertFalse(by_name['prd.md']['text'].endswith('\n'))
        self.assertIn('Café 💡', raw.decode('utf-8'))
        for entry in decoded['documents']:
            self.assertEqual(entry['sha256'], hashlib.sha256(entry['text'].encode('utf-8')).hexdigest())
        self.assertEqual(raw, codec.encode_record(dict(reversed(list(decoded.items())))))
        changed = copy.deepcopy(decoded)
        changed['documents'][0]['text'] += 'x'
        with self.assertRaises(IdeaError) as caught:
            codec.encode_record(changed)
        self.assertEqual(caught.exception.code, 'corrupt_store')

    def test_bundle_above_one_input_limit_but_below_the_bundle_limit_roundtrips(self):
        stages = stages_for('bmad')
        texts = dict(TEXTS, **{'brief.md': '# Brief\n\n' + 'x' * 700000 + '\n',
                               'prd.md': '# PRD\n\n' + 'y' * 500000 + '\n'})
        total = sum(len(value.encode('utf-8')) for value in texts.values()
                    if isinstance(value, str))
        self.assertGreater(total, MAX_INPUT)
        documents = documents_for(stages, texts)
        record = record_for(stages, documents)
        raw = codec.encode_record(record)
        self.assertLess(len(raw), codec.MAX_METHOD_EVIDENCE_BYTES)
        self.assertEqual(codec.decode_record(raw), record)
        self.assertEqual(codec.validate_record(record), record)

    def test_bundle_above_the_limit_is_refused(self):
        stages = stages_for('experiment-led')
        self.refused(lambda: record_for(stages, [dict(stage_index=0, relative='experiment.md',
            raw=('# Experiment\n\n' + 'z' * (codec.MAX_METHOD_EVIDENCE_BYTES + 1)).encode('utf-8'))]),
            'method_capacity')

    def test_non_utf8_bytes_are_a_gap_for_check_and_an_error_for_build(self):
        stages = stages_for('experiment-led')
        gaps = codec.check_documents(stages, reader({(0, 'experiment.md'): b'\xff\xfe invalid'}))
        self.assertEqual(gaps, [dict(stage=0, doc='experiment.md', reason='not_utf8')])
        with self.assertRaises(IdeaError) as caught:
            record_for(stages, [dict(stage_index=0, relative='experiment.md', raw=b'\xff\xfe')])
        self.assertEqual(caught.exception.code, 'method_docs_incomplete')
        self.assertEqual(caught.exception.details.get('reason'), 'not_utf8')


class ParserTests(unittest.TestCase):
    def test_missing_empty_and_complete(self):
        stages = stages_for('experiment-led')
        self.assertEqual(codec.check_documents(stages, reader({})),
                         [dict(stage=0, doc='experiment.md', reason='missing')])
        self.assertEqual(codec.check_documents(stages, reader({(0, 'experiment.md'): b'  \n '})),
                         [dict(stage=0, doc='experiment.md', reason='empty')])
        self.assertEqual(codec.check_documents(stages, reader({(0, 'experiment.md'): EXPERIMENT.encode()})), [])

    def test_heading_only_inside_a_fence_gives_missing_sections(self):
        stages = stages_for('appetite-led')
        fenced = '```\n## Cap\n## Cut list\n## Stop rule\n```\n'
        self.assertEqual(codec.check_documents(stages, reader({(0, 'budget.md'): fenced.encode()})),
                         [dict(stage=0, doc='budget.md', reason='section_missing', section='Cap'),
                          dict(stage=0, doc='budget.md', reason='section_missing', section='Cut list'),
                          dict(stage=0, doc='budget.md', reason='section_missing', section='Stop rule')])

    def test_cap_inside_a_tilde_fence_is_missing_while_real_sections_pass(self):
        stages = stages_for('appetite-led')
        text = '~~~\n## Cap\n~~~\n\n## Cut list\n\nCut now.\n\n## Stop rule\n\nStop.\n'
        self.assertEqual(codec.check_documents(stages, reader({(0, 'budget.md'): text.encode()})),
                         [dict(stage=0, doc='budget.md', reason='section_missing', section='Cap')])

    def test_sections_present_but_empty(self):
        stages = stages_for('appetite-led')
        text = '## Cap\n## Cut list\n\nCut now.\n\n## Stop rule\n\nStop.\n'
        self.assertEqual(codec.check_documents(stages, reader({(0, 'budget.md'): text.encode()})),
                         [dict(stage=0, doc='budget.md', reason='section_empty', section='Cap')])

    def test_section_names_match_case_insensitively_at_any_level(self):
        stages = stages_for('appetite-led')
        text = '### cap\n\nThree days.\n\n# CUT LIST\n\nPolish first.\n\n###### Stop Rule\n\nStop.\n'
        self.assertEqual(codec.check_documents(stages, reader({(0, 'budget.md'): text.encode()})), [])

    def test_two_stories_with_one_missing_acceptance(self):
        stages = stages_for('bmad')
        files = {(0, 'brief.md'): BRIEF.encode(), (0, 'prd.md'): PRD.encode(),
                 (0, 'architecture.md'): ARCH.encode(),
                 (0, 'stories.md'): ('## Story 1: First slice\n\nAcceptance: lid is clean\n\n'
                                     '## Story 2: Second slice\n\nNo checkbox here.\n').encode()}
        self.assertEqual(codec.check_documents(stages, reader(files)),
                         [dict(stage=0, doc='stories.md', reason='story_without_acceptance',
                               section='Story 2: Second slice')])

    def test_stories_only_inside_a_fence_gives_no_story(self):
        stages = stages_for('bmad')
        files = {(0, 'brief.md'): BRIEF.encode(), (0, 'prd.md'): PRD.encode(),
                 (0, 'architecture.md'): ARCH.encode(),
                 (0, 'stories.md'): '```\n## Story 1: Hidden\n\nAcceptance: hidden\n```\n'.encode()}
        self.assertEqual(codec.check_documents(stages, reader(files)),
                         [dict(stage=0, doc='stories.md', reason='no_story')])

    def test_acceptance_inside_a_fence_does_not_count(self):
        stages = stages_for('bmad')
        files = {(0, 'brief.md'): BRIEF.encode(), (0, 'prd.md'): PRD.encode(),
                 (0, 'architecture.md'): ARCH.encode(),
                 (0, 'stories.md'): ('## Story 1: First slice\n\n```\nAcceptance: hidden\n```\n'
                                     'Acceptance: lid is clean\n').encode()}
        self.assertEqual(codec.check_documents(stages, reader(files)), [])


class TamperTests(unittest.TestCase):
    def test_tampered_truncated_and_oversize_bytes_give_corrupt_store(self):
        stages = stages_for('bmad', None, 'experiment-led')
        record = record_for(stages, documents_for(stages))
        raw = codec.encode_record(record)
        tampered = bytearray(raw)
        tampered[len(tampered) // 2] ^= 1
        for bad in (bytes(tampered), raw[:len(raw) // 2], raw + b' ',
                    b'x' * (codec.MAX_METHOD_EVIDENCE_BYTES + 1)):
            with self.subTest(size=len(bad)):
                with self.assertRaises(IdeaError) as caught:
                    codec.decode_record(bad)
                self.assertEqual(caught.exception.code, 'corrupt_store')

    def test_document_and_bundle_hash_mismatches_give_corrupt_store(self):
        stages = stages_for('bmad')
        record = record_for(stages, documents_for(stages))
        changed = copy.deepcopy(record)
        changed['documents'][0]['text'] += 'tampered'
        with self.assertRaises(IdeaError) as caught:
            codec.validate_record(changed)
        self.assertEqual(caught.exception.code, 'corrupt_store')
        changed = copy.deepcopy(record)
        changed['bundle_sha256'] = '0' * 64
        with self.assertRaises(IdeaError) as caught:
            codec.validate_record(changed)
        self.assertEqual(caught.exception.code, 'corrupt_store')


class HandoffTextTests(unittest.TestCase):
    def test_names_every_document_by_stage_scope_and_path_with_bindings(self):
        stages = stages_for('bmad', None, 'experiment-led')
        record = record_for(stages, documents_for(stages))
        trace = 'idea_id: ' + IDEA + '\nidea_revision: 3'
        packet = 'history/' + IDEA + '/metadata/' + 'b' * 64 + '.md'
        docs_root = os.path.join('/workspace', 'docs', 'ideas', IDEA)
        texts = codec.handoff_text(record, trace, packet, docs_root)
        self.assertEqual(set(texts), {'claude', 'codex'})
        self.assertTrue(texts['claude'].startswith('/glitch-plan\n'))
        self.assertTrue(texts['codex'].startswith('$glitch-plan\n'))
        for text in texts.values():
            self.assertIn(trace, text)
            self.assertIn(packet, text)
            self.assertNotRegex(text, r'(?<!/)docs/ideas/')
            self.assertIn('Stage 1 (the whole idea): ' + os.path.join(docs_root, 'brief.md')
                          + ', ' + os.path.join(docs_root, 'prd.md')
                          + ', ' + os.path.join(docs_root, 'architecture.md')
                          + ', ' + os.path.join(docs_root, 'stories.md'), text)
            self.assertIn('Stage 2 (item 2: Item 1): '
                          + os.path.join(docs_root, 'item-2', 'experiment.md'), text)
            self.assertIn('The stories in ' + os.path.join(docs_root, 'stories.md')
                          + ' are the checkpoints of this scope, one story per checkpoint.', text)
            self.assertIn('The stop rule in '
                          + os.path.join(docs_root, 'item-2', 'experiment.md')
                          + ' ends item 2 only.', text)
            self.assertIn("An item's documents bind that item's own checkpoints only; "
                          'they never gate or reorder the rest of the idea.', text)

    def test_fixed_budget_binding_sentence(self):
        stages = stages_for('appetite-led')
        record = record_for(stages, documents_for(stages))
        docs_root = os.path.join('/workspace', 'docs', 'ideas', IDEA)
        texts = codec.handoff_text(record, 'idea_id: ' + IDEA + '\nidea_revision: 1', 'packet.md', docs_root)
        for text in texts.values():
            self.assertIn('The cap and cut list in ' + os.path.join(docs_root, 'budget.md')
                          + ' bound this scope.', text)
            self.assertNotIn("An item's documents bind that item's own checkpoints only", text)
            self.assertNotRegex(text, r'(?<!/)docs/ideas/')

    def test_docs_root_must_be_absolute(self):
        stages = stages_for('appetite-led')
        record = record_for(stages, documents_for(stages))
        with self.assertRaises(IdeaError):
            codec.handoff_text(record, 'idea_id: ' + IDEA + '\nidea_revision: 1', 'packet.md',
                               os.path.join('docs', 'ideas', IDEA))


if __name__ == '__main__':
    unittest.main()
