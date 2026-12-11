"""Method records in the store, method-dir and record-method. Operator.

Every CLI verb runs through the hermetic skill copy; managed ideas are built
through the real Service acceptance handlers. Store bytes before and after
each refusal prove that a refused verb writes nothing.
"""
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'idea/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from hermetic_cli import idea_script
import idea_markdown as md
import idea_handoff_evidence as handoff_codec
from idea_handoff_evidence import recorded_packet_path
from test_handoff_store import publication_payload
from idea_service import Service, TrustedContext
from idea_domain import IdeaError, digest, encoded
from idea_store import Store
from idea_workflow import STEP_ORDER
from test_method_evidence import TEXTS
from test_workflow import fields
from idea_steps.discovery import HANDLER as DISCOVERY
from idea_steps.exploration import HANDLER as EXPLORATION
from idea_steps.method import HANDLER as METHOD
from idea_steps.visualize import HANDLER as VISUALIZE
from idea_steps.assess import HANDLER as ASSESS

ACTOR = 'Operator'
HANDLERS = {'discovery': DISCOVERY, 'exploration': EXPLORATION, 'method': METHOD,
            'visualize': VISUALIZE, 'assess': ASSESS}


def method_fields(selection):
    value = dict(fields()['method'])
    value['selection'] = selection
    return value


def exploration_with(*methods):
    value = copy.deepcopy(fields()['exploration'])
    value['sketch'] = [dict(title='Slice '+str(number), why_next='Cheapest test',
                            done_when='Slice is done', method=method)
                       for number, method in enumerate(methods, 1)]
    return value


class RecordMethodTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.root = self.directory/'ideas'
        self.workspace = self.directory/'workspace'
        self.workspace.mkdir()
        self.script = idea_script()
        self.store = Store(self.root, observer=ACTOR)
        self.sid = self.store.create_session()
        self.sequence = 0
        self.created = []
        self.handoff_sequence = 0

    def publish_handoff(self, key, store=None, sid=None):
        """A real planning-source packet through the publish road the handoff tests use."""
        store = self.store if store is None else store
        sid = self.sid if sid is None else sid
        self.handoff_sequence += 1
        request = 'record-handoff-%d' % self.handoff_sequence
        return store.publish_handoff(sid, request, publication_payload(store, key, request),
                                     handoff_codec.build_record)

    def handoff_packet_path(self, key, store=None, revision=None):
        """The newest packet path the planning prompt named for this idea and revision."""
        store = self.store if store is None else store
        with store.transaction() as state:
            entries = store.handoffs(state, key, with_links=True)
        if revision is not None:
            entries = [entry for entry in entries if entry['record']['source_revision'] == revision]
        self.assertTrue(entries)
        newest = entries[-1]
        return recorded_packet_path(newest['record'], newest['evidence'])

    def assert_names_packet(self, result, key, store=None, revision=None):
        packet = self.handoff_packet_path(key, store=store, revision=revision)
        self.assertIn(packet, result['next']['claude'])
        self.assertIn(packet, result['next']['codex'])
        self.assertNotIn('/metadata/'+result['method']['record_id'], result['next']['claude'])
        self.assertNotIn('/metadata/'+result['method']['record_id'], result['next']['codex'])
        return packet

    def managed(self, selection='bmad', items=('experiment-led',), through='assess',
                investment=None, experiment=None):
        service = Service(self.store, {}, TrustedContext(ACTOR, self.sid), handlers=HANDLERS)
        self.sequence += 1
        tag = 'managed-%d-' % self.sequence
        position = len(self.created)+1
        answers = fields()
        answers['capture']['workspace'] = dict(name='fixture workspace', path=str(self.workspace.resolve()),
                                               confirmed=True)
        answers['method'] = method_fields(selection)
        answers['exploration'] = exploration_with(*items)
        answers['exploration']['investment'] = investment
        answers['exploration']['experiment'] = experiment
        answers['assess']['position'] = dict(proposed_position=position, actual_position=position,
                                             neighbors=dict(before=self.created[-1] if self.created else None,
                                                            after=None),
                                             override_reason=None)
        captured = service.capture(dict(request_id=tag+'capture', raw_text='Caf\u00e9 idea',
                                        workspace=answers['capture']['workspace']))
        key = captured['idea_id']
        self.created.append(key)
        for step in STEP_ORDER[1:-1]:
            state = service.state()
            service.accept(dict(request_id=tag+step, idea_id=key,
                                expected_revision=state['revision'],
                                expected_draft_version=state['draft_version'], step=step,
                                fields=answers[step], proposal_id=None,
                                expected_backlog_revision=state['backlog_revision'] if step == 'assess' else None))
            if step == through:
                break
        return service, key

    def resettle(self, key, steps=('assess',), position=1, before=None, after=None):
        """Re-accept steps a neighbor's arrival or a new slice invalidated.

        Capturing another idea shifts backlog neighbors (assess only); a CLI
        exploration reopen drafts exploration and invalidates everything after
        it (exploration, visualize, assess). Each accept is its own revision.
        """
        service = Service(self.store, {}, TrustedContext(ACTOR, self.sid), handlers=HANDLERS)
        for step in steps:
            self.sequence += 1
            tag = 'resettle-%d-' % self.sequence
            state = service.state(key)
            if step == 'assess':
                answer = dict(assessment=fields()['assess']['assessment'],
                              position=dict(proposed_position=position, actual_position=position,
                                            neighbors=dict(before=before, after=after),
                                            override_reason=None))
            elif step == 'exploration':
                answer = exploration_with('experiment-led')
            else:
                answer = fields()[step]
            service.accept(dict(request_id=tag+step, idea_id=key, expected_revision=state['revision'],
                                expected_draft_version=state['draft_version'], step=step, fields=answer,
                                proposal_id=None,
                                expected_backlog_revision=state['backlog_revision'] if step == 'assess' else None))

    def cli(self, *args, ok=True, store=None):
        result = subprocess.run([sys.executable, str(self.script), '--store',
                                 str(self.root if store is None else store),
                                 *map(str, args)], capture_output=True, timeout=60)
        body = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0 if ok else 1, body)
        self.assertEqual(body['ok'], ok)
        return body

    def files(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()}

    def show(self, key):
        return self.cli('show', key)['idea']

    def revision(self, key):
        return self.show(key)['revision']

    def record_ready(self, key):
        """method-dir, then every required document written from the shared texts."""
        shown = self.cli('method-dir', key)
        for stage in shown['stages']:
            for name in stage['required']:
                (Path(stage['path'])/name).write_text(TEXTS[name], encoding='utf-8')
        return shown

    def record(self, key, revision, folder=None, actor=ACTOR):
        folder = self.cli('method-dir', key)['dir'] if folder is None else folder
        return self.cli('record-method', key, '--dir', folder,
                        '--expected-revision', revision, '--actor', actor)

    def plan_file(self, key, revision, name='Plan.md'):
        path = self.directory/name
        path.write_text('# Plan\n\n## Goal\nActual goal.\n\n## Tasks\nBounded task.\n\n'
                        '## Validation\nObserve result.\n\n## Idea trace\nidea_id: '+key+
                        '\nidea_revision: '+str(revision)+'\n', encoding='utf-8')
        return path

    def workspace_snapshot(self):
        return {path.relative_to(self.workspace).as_posix(): path.read_bytes()
                for path in self.workspace.rglob('*') if path.is_file()}

    def refused(self, code, *args):
        before, before_workspace = self.files(), self.workspace_snapshot()
        body = self.cli(*args, ok=False)
        self.assertEqual(body['error']['code'], code, body)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.workspace_snapshot(), before_workspace)
        return body

    def test_method_dir_creates_folders_lists_required_and_existing(self):
        _, key = self.managed()
        shown = self.cli('method-dir', key)
        root = Path(shown['dir'])
        self.assertEqual(shown['dir'], str(self.workspace.resolve()/'docs'/'ideas'/key))
        self.assertTrue(root.is_dir())
        self.assertEqual([(stage['scope'], stage['method'], stage['subdir'], stage['path'])
                          for stage in shown['stages']],
                         [('idea', 'bmad', '', shown['dir']),
                          ('item', 'experiment-led', 'item-1', shown['dir']+'/item-1')])
        self.assertEqual(shown['stages'][0]['required'], ['brief.md', 'prd.md', 'architecture.md', 'stories.md'])
        self.assertEqual(shown['stages'][0]['existing'], [])
        self.assertEqual(shown['stages'][1]['required'], ['experiment.md'])
        (root/'brief.md').write_text(TEXTS['brief.md'], encoding='utf-8')
        again = self.cli('method-dir', key)
        self.assertEqual(again['stages'][0]['existing'], ['brief.md'])
        self.assertEqual(again['stages'][1]['existing'], [])

    def test_method_extension_absent_until_first_record(self):
        _, key = self.managed()
        with self.store.transaction() as state:
            records = self.store.method_records(state, key)
        self.assertEqual(records, [])
        raw = (self.root/(key+'.md')).read_bytes()
        self.assertNotIn(md.METHOD_EXTENSION, md.parse_document(raw).metadata['extensions'])

    def test_record_method_ok_freezes_documents_and_hands_off(self):
        _, key = self.managed()
        revision = self.revision(key)
        shown = self.record_ready(key)
        self.publish_handoff(key)
        result = self.record(key, revision, shown['dir'])
        self.assert_names_packet(result, key, revision=revision)
        method = result['method']
        self.assertEqual(method['idea_id'], key)
        self.assertEqual(method['revision'], revision)
        self.assertEqual(len(method['record_id']), 64)
        self.assertEqual([(entry['stage'], entry['scope'], entry['path']) for entry in method['documents']],
                         [(0, 'idea', 'brief.md'), (0, 'idea', 'prd.md'), (0, 'idea', 'architecture.md'),
                          (0, 'idea', 'stories.md'), (1, 'item', 'item-1/experiment.md')])
        for entry, stage in zip(method['documents'], (shown['stages'][0],)*4+(shown['stages'][1],)):
            folder = shown['dir'] if stage['subdir'] == '' else shown['dir']+'/'+stage['subdir']
            self.assertEqual(entry['sha256'], digest((Path(folder)/entry['path'].rsplit('/', 1)[-1]).read_bytes()))
        self.assertTrue(result['next']['claude'].startswith('/glitch-plan'))
        self.assertTrue(result['next']['codex'].startswith('$glitch-plan'))
        for line in (shown['dir']+'/brief.md', shown['dir']+'/item-1/experiment.md',
                     '## Idea trace\nidea_id: '+key+'\nidea_revision: '+str(revision),
                     'The stories in '+shown['dir']+'/stories.md are the checkpoints of this scope',
                     'The stop rule in '+shown['dir']+'/item-1/experiment.md ends item 1 only',
                     "An item's documents bind that item's own checkpoints only; "
                     'they never gate or reorder the rest of the idea'):
            self.assertIn(line, result['next']['claude'])
        self.assertNotRegex(result['next']['claude'], r'(?<!/)docs/ideas/'+key)
        named = set(re.findall(re.escape(shown['dir'])+r'[^\s,]*?\.md', result['next']['claude']))
        self.assertTrue(named)
        for path in named:
            self.assertTrue(os.path.isfile(path), path)
        with self.store.transaction() as state:
            records = self.store.method_records(state, key, with_links=True)
        self.assertEqual(len(records), 1)
        link = records[0]['evidence']
        self.assertEqual(link, dict(record_id=method['record_id'],
                                    path='history/'+key+'/metadata/'+method['record_id']+'.md',
                                    sha256=method['record_id']))
        frozen = self.root/link['path']
        self.assertTrue(frozen.is_file())
        record = records[0]['record']
        self.assertEqual(record['revision'], revision)
        detail = md.parse_document((self.root/(key+'.md')).read_bytes())
        self.assertEqual(detail.metadata['extensions'][md.METHOD_EXTENSION], [link])

    def test_cold_start_twin_second_revision_appends(self):
        _, key = self.managed()
        first = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        first_result = self.record(key, first)
        self.assert_names_packet(first_result, key, revision=first)
        # A new slice reopens the idea; resettling re-accepts without touching
        # the accepted priorities, so the planning source stays publishable.
        self.cli('exploration', key, '--expected-revision', first, '--file',
                 self.legacy_file(exploration_with('experiment-led'), name='reopen.json'),
                 '--actor', ACTOR)
        self.resettle(key, steps=('exploration', 'visualize', 'assess'))
        second = self.revision(key)
        self.assertGreater(second, first)
        # The documents still describe the new revision: recording again appends a second record.
        self.publish_handoff(key)
        second_result = self.record(key, second)
        self.assert_names_packet(second_result, key, revision=second)
        with self.store.transaction() as state:
            records = self.store.method_records(state, key, with_links=True)
        self.assertEqual(sorted(entry['record']['revision'] for entry in records), [first, second])
        detail = md.parse_document((self.root/(key+'.md')).read_bytes())
        self.assertEqual(len(detail.metadata['extensions'][md.METHOD_EXTENSION]), 2)

    def test_stale_revision_refuses(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.refused('stale_revision', 'record-method', key, '--dir', self.cli('method-dir', key)['dir'],
                     '--expected-revision', revision-1, '--actor', ACTOR)

    def test_recording_after_local_register_plan_is_allowed(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        registered = self.cli('register-plan', key, '--path', self.plan_file(key, revision),
                              '--expected-revision', revision, '--actor', ACTOR)
        self.assertEqual(registered['idea']['status'], 'archived')
        result = self.record(key, revision)
        self.assertNotIn('repeated', result)
        self.assertEqual(result['method']['revision'], revision)
        self.assert_names_packet(result, key, revision=revision)

    def test_moved_and_delivered_ideas_refuse(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        target = self.directory/'elsewhere'
        target.mkdir()
        registered = self.cli('register-plan', key, '--path', self.plan_file(key, revision),
                              '--expected-revision', revision, '--actor', ACTOR,
                              '--workspace-name', 'Elsewhere', '--workspace-path', str(target.resolve()))
        self.assertIn('moved_sha256', registered)
        moved = self.refused('idea_moved', 'method-dir', key)
        self.assertIn('home', moved)
        self.refused('idea_moved', 'record-method', key, '--dir', str(target.resolve()/'docs'/'ideas'/key),
                     '--expected-revision', revision, '--actor', ACTOR)
        delivered = self.cli('deliver', key, '--ref', 'Shipped', '--actor', ACTOR)
        self.assertEqual(self.cli('show', key)['lifecycle'], 'delivered')
        self.assertEqual(delivered['delivery']['ref'], 'Shipped')
        self.refused('idea_moved', 'method-dir', key)
        self.refused('idea_moved', 'record-method', key, '--dir', str(target.resolve()/'docs'/'ideas'/key),
                     '--expected-revision', revision, '--actor', ACTOR)

    def test_no_method_stage_refuses(self):
        _, key = self.managed(selection='bounded-plan', items=(None,))
        folder = str(self.workspace.resolve()/'docs'/'ideas'/key)
        self.refused('no_method_stage', 'method-dir', key)
        self.refused('no_method_stage', 'record-method', key, '--dir', folder,
                     '--expected-revision', self.revision(key), '--actor', ACTOR)

    def test_legacy_idea_has_no_method_stage(self):
        captured = self.cli('capture', '--text-file', self.legacy_text(), '--actor', 'legacy')['idea']
        key = captured['idea_id']
        current = self.cli('exploration', key, '--expected-revision', 1, '--file',
                           self.legacy_file(fields()['exploration']), '--actor', 'legacy')['idea']
        current = self.cli('rate', key, '--expected-revision', 2, '--urgency', 7,
                           '--importance', 9, '--actor', 'legacy')['idea']
        current = self.cli('assess', key, '--expected-revision', 3, '--file',
                           self.legacy_file(self.legacy_assessment()), '--actor', 'legacy')['idea']
        self.refused('no_method_stage', 'method-dir', key)
        registered = self.cli('register-plan', key, '--path', self.plan_file(key, current['revision']),
                              '--expected-revision', current['revision'], '--actor', 'legacy')
        self.assertEqual(registered['idea']['status'], 'archived')
        doctor = self.cli('doctor')
        self.assertTrue(doctor['healthy'])
        self.assertNotIn('advisories', doctor)

    def legacy_text(self, name='legacy.txt'):
        path = self.directory/name
        path.write_text('Exact legacy words\n', encoding='utf-8')
        return path

    def legacy_file(self, data, name='legacy.json'):
        path = self.directory/name
        path.write_bytes(encoded(data) if isinstance(data, dict) else data.encode())
        return path

    def legacy_assessment(self):
        return dict(method='wsjf', version='1', inputs=dict(value=8, time_criticality=4, enablement=2, effort=2),
                    basis='Fixture', assumptions=[], confidence='low', provenance='Fixture discussion')

    def test_missing_document_lists_gaps_and_writes_nothing(self):
        _, key = self.managed()
        revision = self.revision(key)
        shown = self.cli('method-dir', key)
        (Path(shown['dir'])/'brief.md').write_text(TEXTS['brief.md'], encoding='utf-8')
        body = self.refused('method_docs_incomplete', 'record-method', key, '--dir', shown['dir'],
                            '--expected-revision', revision, '--actor', ACTOR)
        missing = {(gap['stage'], gap['doc'], gap['reason']) for gap in body['missing']}
        self.assertIn((0, 'prd.md', 'missing'), missing)
        self.assertIn((0, 'architecture.md', 'missing'), missing)
        self.assertIn((0, 'stories.md', 'missing'), missing)
        self.assertIn((1, 'experiment.md', 'missing'), missing)
        self.assertNotIn((0, 'brief.md', 'missing'), missing)

    def test_empty_document_is_a_gap(self):
        _, key = self.managed(items=(None,))
        revision = self.revision(key)
        shown = self.record_ready(key)
        (Path(shown['dir'])/'brief.md').write_text('', encoding='utf-8')
        body = self.refused('method_docs_incomplete', 'record-method', key, '--dir', shown['dir'],
                            '--expected-revision', revision, '--actor', ACTOR)
        self.assertIn({'stage': 0, 'doc': 'brief.md', 'reason': 'empty'}, body['missing'])

    def test_heading_only_inside_a_fence_is_a_gap(self):
        _, key = self.managed(selection='appetite-led', items=(None,),
                              investment=dict(cap=3, unit='days', boundary='One lid'))
        revision = self.revision(key)
        shown = self.record_ready(key)
        (Path(shown['dir'])/'budget.md').write_text('~~~\n## Cap\n~~~\n', encoding='utf-8')
        body = self.refused('method_docs_incomplete', 'record-method', key, '--dir', shown['dir'],
                            '--expected-revision', revision, '--actor', ACTOR)
        missing = {(gap['stage'], gap['doc'], gap['reason'], gap.get('section')) for gap in body['missing']}
        self.assertIn((0, 'budget.md', 'section_missing', 'Cap'), missing)
        self.assertIn((0, 'budget.md', 'section_missing', 'Cut list'), missing)
        self.assertIn((0, 'budget.md', 'section_missing', 'Stop rule'), missing)

    def test_story_without_acceptance_is_a_gap(self):
        _, key = self.managed(items=(None,))
        revision = self.revision(key)
        shown = self.record_ready(key)
        (Path(shown['dir'])/'stories.md').write_text(
            '## Story 1: First slice\n\nAcceptance: lid is clean\n\n## Story 2: Second slice\n\nNo promise yet.\n',
            encoding='utf-8')
        body = self.refused('method_docs_incomplete', 'record-method', key, '--dir', shown['dir'],
                            '--expected-revision', revision, '--actor', ACTOR)
        self.assertIn({'stage': 0, 'doc': 'stories.md', 'reason': 'story_without_acceptance',
                       'section': 'Story 2: Second slice'}, body['missing'])

    def test_identical_replay_returns_repeated_and_writes_nothing(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        first = self.record(key, revision)
        self.assertNotIn('repeated', first)
        self.assert_names_packet(first, key, revision=revision)
        before = self.files()
        second = self.record(key, revision)
        self.assertTrue(second['repeated'])
        self.assertEqual(second['method'], first['method'])
        self.assertEqual(second['next'], first['next'])
        self.assert_names_packet(second, key, revision=revision)
        self.assertEqual(self.files(), before)
        with self.store.transaction() as state:
            self.assertEqual(len(self.store.method_records(state, key)), 1)

    def test_no_handoff_refuses_and_writes_nothing(self):
        _, key = self.managed()
        revision = self.revision(key)
        shown = self.record_ready(key)
        self.refused('no_handoff', 'record-method', key, '--dir', shown['dir'],
                     '--expected-revision', revision, '--actor', ACTOR)

    def test_handoff_only_at_older_revision_refuses(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        self.cli('exploration', key, '--expected-revision', revision, '--file',
                 self.legacy_file(exploration_with('experiment-led'), name='reopen.json'),
                 '--actor', ACTOR)
        self.resettle(key, steps=('exploration', 'visualize', 'assess'))
        current = self.revision(key)
        self.assertGreater(current, revision)
        self.refused('no_handoff', 'record-method', key, '--dir', self.cli('method-dir', key)['dir'],
                     '--expected-revision', current, '--actor', ACTOR)

    def test_two_handoffs_at_current_revision_names_the_newest(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        first = self.publish_handoff(key)
        # A store copy keeps the same revision and source but moves every
        # absolute path, so the relocated store publishes a second packet
        # for the same revision instead of replaying the first.
        relocated = self.directory/'relocated-ideas'
        shutil.copytree(self.root, relocated)
        other = Store(relocated, observer=ACTOR)
        second = self.publish_handoff(key, store=other, sid=other.create_session())
        self.assertEqual(second['write_state'], 'applied')
        self.assertEqual(second['handoff_index'], 2)
        self.assertNotEqual(second['path'], first['path'])
        with other.transaction() as state:
            entries = other.handoffs(state, key, with_links=True)
        self.assertEqual(len(entries), 2)
        self.assertEqual([entry['record']['source_revision'] for entry in entries], [revision, revision])
        oldest = recorded_packet_path(entries[0]['record'], entries[0]['evidence'])
        result = self.cli('record-method', key, '--dir',
                          str(self.workspace.resolve()/'docs'/'ideas'/key),
                          '--expected-revision', revision, '--actor', ACTOR, store=relocated)
        self.assertNotIn('repeated', result)
        newest = self.assert_names_packet(result, key, store=other, revision=revision)
        self.assertNotEqual(newest, oldest)
        self.assertNotIn(oldest, result['next']['claude'])

    def test_wrong_folder_refuses(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        folder = self.cli('method-dir', key)['dir']
        self.refused('method_path_refused', 'record-method', key, '--dir', folder+'/', '--expected-revision',
                     revision, '--actor', ACTOR)
        self.refused('method_path_refused', 'record-method', key, '--dir', str(self.directory),
                     '--expected-revision', revision, '--actor', ACTOR)

    def test_symlinked_folder_component_refuses_both_verbs(self):
        _, key = self.managed()
        folder = self.cli('method-dir', key)['dir']
        self.record_ready(key)
        revision = self.revision(key)
        docs = self.workspace/'docs'
        spare = self.directory/'spare-target'
        spare.mkdir()
        shutil.rmtree(docs)
        docs.symlink_to(spare)
        try:
            before, before_workspace = self.files(), self.workspace_snapshot()
            for args in (('method-dir', key),
                         ('record-method', key, '--dir', folder, '--expected-revision', revision,
                          '--actor', ACTOR)):
                body = self.cli(*args, ok=False)
                self.assertEqual(body['error']['code'], 'method_path_refused', body)
            self.assertEqual(self.files(), before)
            self.assertEqual(self.workspace_snapshot(), before_workspace)
        finally:
            docs.unlink()
            spare.rmdir()

    def test_symlinked_file_refuses_both_verbs(self):
        _, key = self.managed(items=(None,))
        shown = self.record_ready(key)
        target = Path(shown['stages'][0]['path'])/'brief.md'
        outside = self.directory/'outside.md'
        outside.write_text(TEXTS['brief.md'], encoding='utf-8')
        target.unlink()
        target.symlink_to(outside)
        self.refused('method_path_refused', 'method-dir', key)
        self.refused('method_path_refused', 'record-method', key, '--dir', shown['dir'],
                     '--expected-revision', self.revision(key), '--actor', ACTOR)

    def test_doctor_healthy_with_record_and_no_advisory_key(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        registered = self.cli('register-plan', key, '--path', self.plan_file(key, revision),
                              '--expected-revision', revision, '--actor', ACTOR)
        self.assertEqual(registered['idea']['status'], 'archived')
        result = self.record(key, revision)
        self.assert_names_packet(result, key, revision=revision)
        doctor = self.cli('doctor')
        self.assertEqual(set(doctor), {'ok', 'healthy', 'ideas', 'transaction_revision'})
        self.assertTrue(doctor['healthy'])

    def test_doctor_fails_on_altered_or_missing_frozen_file(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        link = self.record(key, revision)['method']['record_id']
        frozen = self.root/('history/'+key+'/metadata/'+link+'.md')
        raw = frozen.read_bytes()
        frozen.write_bytes(raw[:-1]+(b' ' if raw[-1:] != b' ' else b'X'))
        altered = self.cli('doctor', ok=False)
        self.assertEqual(altered['error']['code'], 'corrupt_store')
        frozen.write_bytes(raw)
        self.assertTrue(self.cli('doctor')['healthy'])
        frozen.unlink()
        missing = self.cli('doctor', ok=False)
        self.assertEqual(missing['error']['code'], 'missing_artifact')

    def test_doctor_advisory_per_plan_revision(self):
        _, staged = self.managed()
        first = self.revision(staged)
        first_plan = self.plan_file(staged, first, name='First.md')
        self.cli('register-plan', staged, '--path', first_plan, '--expected-revision', first, '--actor', ACTOR)
        doctor = self.cli('doctor')
        self.assertTrue(doctor['healthy'])
        staged_source = self.cli('show', staged)['idea']['plans'][0]['source_path']
        self.assertEqual(doctor['advisories'], {'method_stage_missing': [
            dict(idea_id=staged, revision=first, source_path=staged_source)]})
        # A new slice reopens the idea; a second plan at the new revision is advised too.
        reopened = self.cli('exploration', staged, '--expected-revision', first, '--file',
                            self.legacy_file(exploration_with('experiment-led'), name='reopen.json'),
                            '--actor', ACTOR)['idea']
        self.resettle(staged, steps=('exploration', 'visualize', 'assess'))
        reopened = self.show(staged)
        self.publish_handoff(staged)
        second_plan = self.plan_file(staged, reopened['revision'], name='Second.md')
        self.cli('register-plan', staged, '--path', second_plan, '--expected-revision',
                 reopened['revision'], '--actor', ACTOR)
        staged_sources = [plan['source_path'] for plan in self.cli('show', staged)['idea']['plans']]
        doctor = self.cli('doctor')
        self.assertEqual(doctor['advisories'], {'method_stage_missing': [
            dict(idea_id=staged, revision=first, source_path=staged_sources[0]),
            dict(idea_id=staged, revision=reopened['revision'], source_path=staged_sources[1])]})
        self.record_ready(staged)
        recorded = self.record(staged, reopened['revision'])
        self.assert_names_packet(recorded, staged, revision=reopened['revision'])
        doctor = self.cli('doctor')
        self.assertEqual(doctor['advisories'], {'method_stage_missing': [
            dict(idea_id=staged, revision=first, source_path=staged_sources[0])]})

    def advisory_check(self, staged_first):
        staged_args = dict(selection='bmad', items=('experiment-led',))
        plain_args = dict(selection='bounded-plan', items=(None,))
        first_args, second_args = (staged_args, plain_args) if staged_first else (plain_args, staged_args)
        _, first = self.managed(**first_args)
        _, second = self.managed(**second_args)
        staged = first if staged_first else second
        # The second capture shifted the first idea's neighbors, invalidating its assess.
        self.resettle(first, position=1, after=second)
        for key in (first, second):
            revision = self.revision(key)
            self.cli('register-plan', key, '--path', self.plan_file(key, revision),
                     '--expected-revision', revision, '--actor', ACTOR)
        doctor = self.cli('doctor')
        self.assertTrue(doctor['healthy'])
        staged_source = self.cli('show', staged)['idea']['plans'][0]['source_path']
        staged_revision = self.cli('show', staged)['idea']['plans'][0]['idea_revision']
        self.assertEqual(doctor['advisories'], {'method_stage_missing': [
            dict(idea_id=staged, revision=staged_revision, source_path=staged_source)]})

    def test_doctor_advisory_staged_before_plain(self):
        self.advisory_check(True)

    def test_doctor_advisory_plain_before_staged(self):
        self.advisory_check(False)

    def test_import_carries_method_records(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        recorded = self.record(key, revision)
        self.assert_names_packet(recorded, key, revision=revision)
        source_bytes = (self.root/('history/'+key+'/metadata/'+recorded['method']['record_id']+'.md')).read_bytes()
        target = self.directory/'target-ideas'
        preview = self.cli('import-idea', '--from', str(self.root), '--idea', key, '--actor', ACTOR,
                           '--dry-run', store=target)
        imported = self.cli('import-idea', '--from', str(self.root), '--idea', key, '--actor', ACTOR,
                            store=target)
        self.assertFalse(imported['repeated'])
        self.assertEqual(imported['files'], preview['files'])
        other = Store(target, observer=ACTOR)
        with other.transaction() as state:
            records = other.method_records(state, key, with_links=True)
        self.assertEqual(len(records), 1)
        link = records[0]['evidence']
        self.assertEqual(link['record_id'], recorded['method']['record_id'])
        self.assertEqual((target/('history/'+key+'/metadata/'+link['record_id']+'.md')).read_bytes(),
                         source_bytes)
        detail = md.parse_document((target/(key+'.md')).read_bytes())
        self.assertEqual(detail.metadata['extensions'][md.METHOD_EXTENSION], [link])
        repeated = self.cli('import-idea', '--from', str(self.root), '--idea', key, '--actor', ACTOR,
                            store=target)
        self.assertTrue(repeated['repeated'])
        self.assertTrue(self.cli('doctor', store=target)['healthy'])

    def test_removal_deletes_method_metadata_and_keeps_workspace_documents(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        link = self.record(key, revision)['method']['record_id']
        workspace_before = self.workspace_snapshot()
        preview = self.cli('remove-idea', '--idea', key, '--actor', ACTOR)
        self.assertFalse(preview['removed'])
        roles = {entry['path']: entry['role'] for entry in preview['files']}
        self.assertEqual(roles['history/'+key+'/metadata/'+link+'.md'], 'method metadata')
        removed = self.cli('remove-idea', '--idea', key, '--actor', ACTOR, '--confirm')
        self.assertTrue(removed['removed'])
        leftovers = [relative for relative in self.files()
                     if relative.startswith('history/'+key+'/metadata/')]
        self.assertEqual(leftovers, [])
        tombstone = next(relative for relative in self.files() if relative.startswith('history/removed/'))
        self.assertIn('history/'+key+'/metadata/'+link+'.md', (self.root/tombstone).read_text())
        self.assertEqual(self.workspace_snapshot(), workspace_before)
        self.assertTrue(self.cli('doctor')['healthy'])

    def test_unrelated_details_are_byte_identical_after_a_record(self):
        _, key = self.managed(selection='bounded-plan', items=(None,))
        _, staged = self.managed()
        self.resettle(key, position=1, after=staged)
        untouched = (self.root/(key+'.md')).read_bytes()
        staged_before = (self.root/(staged+'.md')).read_bytes()
        self.record_ready(staged)
        self.publish_handoff(staged)
        recorded = self.record(staged, self.revision(staged))
        self.assert_names_packet(recorded, staged)
        self.assertEqual((self.root/(key+'.md')).read_bytes(), untouched)
        self.assertNotEqual((self.root/(staged+'.md')).read_bytes(), staged_before)
        detail = md.parse_document(untouched)
        self.assertNotIn(md.METHOD_EXTENSION, detail.metadata['extensions'])

    def test_method_records_accessor_is_detached_memory_only(self):
        _, key = self.managed()
        revision = self.revision(key)
        self.record_ready(key)
        self.publish_handoff(key)
        self.record(key, revision)
        with self.store.transaction() as state:
            with patch('idea_store.read_bytes', side_effect=AssertionError('accessor did I/O')):
                entries = self.store.method_records(state, key, with_links=True)
            self.assertEqual(entries, self.store.method_records(state, key, with_links=True))
            entries[0]['record']['documents'].clear()
            entries[0]['evidence']['sha256'] = 'e'*64
            fresh = self.store.method_records(state, key)
            self.assertEqual(len(fresh), 1)
            self.assertEqual(len(fresh[0]['documents']), 5)
            with self.assertRaises(IdeaError) as caught:
                self.store.method_records(state, key, with_links=1)
            self.assertEqual(caught.exception.code, 'invalid_input')
            with self.assertRaises(IdeaError) as caught:
                self.store.method_records(copy.deepcopy(state), key)
            self.assertEqual(caught.exception.code, 'invalid_transaction')
        with self.assertRaises(IdeaError) as caught:
            self.store.method_records(None, key)
        self.assertEqual(caught.exception.code, 'invalid_transaction')
        with self.store.transaction() as state:
            with self.assertRaises(IdeaError) as caught:
                self.store.method_records(state, 'idea_'+'0'*32)
            self.assertEqual(caught.exception.code, 'not_found')


if __name__ == '__main__':
    unittest.main()
