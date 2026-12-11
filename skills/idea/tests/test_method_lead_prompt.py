"""The planning prompt leads with the method skill: order, coordinator, quoting, no-stage sweeps.

A method idea's prompt starts with /<first stage skill>, lists its stages in order
under ## Method stages, and ends with ## Record and plan, which records the
documents once and then runs /glitch-plan. The coordinator cases below cover an
overall method with an inner item method, two inner items with the overall
method, and Full Plan Up Front overall with one inner item method.

No-stage compatibility: the LITERAL_* strings are the no-stage public
responses of the base commit e558c75. They were computed once in a read-only
worktree of that commit: compute_literals.py (in
/var/tmp/skills490-build/muse-scratch/cp2-part-a/) builds the default
test_handoff_evidence.fixture there and prints repr() of render_prompt, of the
canonical projection and receipt-replay responses, and of the near-limit
projection prompt (MAX_INPUT pinned to the without-Method size, where the old
fallback drops the Method block). The sweep tests below pass on the base commit
by design; every other test in this file fails there by assertion.

Uses the `fixture` helper from tests/test_handoff_evidence.py, as
tests/test_prompt_method_contract.py does.
"""
import json
import shlex
import subprocess
import sys
from pathlib import Path
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'idea/scripts'))
import idea_handoff_evidence as codec
import idea_handoff as handoffs
import idea_store as storage
from idea_domain import IdeaError
from test_handoff_evidence import fixture

INVESTMENT = dict(cap=3, unit='days', boundary='Lid only')
EXPERIMENT = dict(question='Does it clean?', evidence='A trial', success_criterion='Clean lid', stop_rule='Two failures')
EXTRA = {'bounded-plan': {}, 'bmad': {}, 'appetite-led': dict(investment=INVESTMENT),
         'experiment-led': dict(experiment=EXPERIMENT)}
FIRST_SKILL = {'bmad': 'idea-bmad', 'appetite-led': 'idea-fixed-budget', 'experiment-led': 'idea-experiment'}
STAGE_DOCS = {'bmad': ('brief.md', 'prd.md', 'architecture.md', 'stories.md'),
              'appetite-led': ('budget.md',), 'experiment-led': ('experiment.md',)}
ORDERED_HEADINGS = ['## Idea trace', '## Method', '## Method stages', '## Planning source', '## Record and plan']


def item(title, method):
    return dict(title=title, why_next='Why', done_when='Done', method=method)


def prompt_for(method, items=None):
    exploration = dict(EXTRA.get(method, {}))
    if items is not None:
        exploration['sketch'] = items
    state, idea, design, record = fixture(method=dict(selection=method), exploration=exploration)
    raw = codec.encode_record(record)
    link = codec.record_link(record, raw)
    root = record['source_files']['detail']['path'].rsplit('/', 1)[0]
    path = root + '/' + link['path']
    return codec.render_prompt(record, path), (state, idea, design, record, link, path)


def headings(prompt):
    return [line for line in prompt.splitlines() if line.startswith('## ')]


def stage_lines(prompt):
    """The numbered stage lines: they run until the blank line before the method-dir command."""
    section = prompt.split('## Method stages\n', 1)[1].split('\n## Planning source', 1)[0]
    numbered = []
    for line in section.splitlines():
        if not line.strip():
            break
        numbered.append(line)
    return numbered


class MethodLeadPromptTests(unittest.TestCase):
    def test_first_line_and_section_order_per_method(self):
        for method, skill in FIRST_SKILL.items():
            with self.subTest(method=method):
                prompt, _ = prompt_for(method)
                lines = prompt.splitlines()
                self.assertEqual(lines[0], '/' + skill)
                self.assertEqual(lines[1], '')
                self.assertEqual(headings(prompt), ORDERED_HEADINGS)

    def test_codex_paragraph_names_the_dollar_skill_and_keeps_todays_sentences(self):
        for method, skill in FIRST_SKILL.items():
            with self.subTest(method=method):
                prompt, _ = prompt_for(method)
                paragraph = ('Paste this prompt into a NEW window or pane. '
                             'In Codex, replace the first line with $' + skill + ' and keep the rest. '
                             'Use the confirmed workspace and immutable planning source below. '
                             'Align is done; this is the input for Plan. '
                             'Retain this exact Idea trace in the plan.')
                self.assertEqual(prompt.splitlines()[2], paragraph)

    def test_bmad_with_an_experiment_first_item_runs_both_stages_in_order(self):
        prompt, (_, idea, _, record, _, _) = prompt_for('bmad', [item('Try the lid', 'experiment-led')])
        self.assertTrue(prompt.startswith('/idea-bmad\n'))
        lines = stage_lines(prompt)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith('1. '))
        self.assertIn('BMAD (Roles and Stories)', lines[0])
        self.assertIn('the whole idea', lines[0])
        self.assertIn('/idea-bmad', lines[0])
        self.assertIn('$idea-bmad in Codex', lines[0])
        self.assertTrue(lines[1].startswith('2. '))
        self.assertIn('Experiment First', lines[1])
        self.assertIn('Item 1: Try the lid', lines[1])
        self.assertIn('/idea-experiment', lines[1])
        self.assertIn('$idea-experiment in Codex', lines[1])
        self.assertIn('item-1', lines[1])
        self.assertIn('experiment.md', lines[1])
        for line in lines:
            self.assertIn('Ask the operator every open question first.', line)

    def test_bmad_with_two_bmad_items_lists_three_stages_with_item_folders(self):
        prompt, (_, idea, _, record, _, _) = prompt_for(
            'bmad', [item('First cut', 'bmad'), item('Second cut', 'bmad')])
        self.assertTrue(prompt.startswith('/idea-bmad\n'))
        lines = stage_lines(prompt)
        self.assertEqual(len(lines), 3)
        root = '/example/Work \U0001f4a1/docs/ideas/' + idea['idea_id']
        self.assertIn(root, lines[0])
        self.assertIn('brief.md, prd.md, architecture.md, stories.md', lines[0])
        self.assertIn('Item 1: First cut', lines[1])
        self.assertIn(root + '/item-1', lines[1])
        self.assertIn('Item 2: Second cut', lines[2])
        self.assertIn(root + '/item-2', lines[2])

    def test_full_plan_up_front_with_one_experiment_item_starts_the_experiment_skill(self):
        prompt, _ = prompt_for('bounded-plan', [item('Try the lid', 'experiment-led')])
        self.assertTrue(prompt.startswith('/idea-experiment\n'))
        lines = stage_lines(prompt)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('1. '))
        self.assertIn('Experiment First', lines[0])
        self.assertIn('Item 1: Try the lid', lines[0])
        self.assertNotIn('the whole idea', '\n'.join(lines))

    def test_exactly_one_record_and_plan_and_it_is_last(self):
        prompts = [prompt_for(method)[0] for method in FIRST_SKILL]
        prompts.append(prompt_for('bmad', [item('Try the lid', 'experiment-led')])[0])
        handoff = ('On ok, run the glitch-plan skill (/glitch-plan, or $glitch-plan in Codex) '
                   'with the text record-method returns as its input. '
                   'On method_docs_incomplete, fix the named gaps in the stage that owns them and run it again.')
        for prompt in prompts:
            with self.subTest(first=prompt.splitlines()[0]):
                self.assertEqual(prompt.count('\n## Record and plan\n'), 1)
                self.assertEqual(headings(prompt)[-1], '## Record and plan')
                self.assertTrue(prompt.endswith(handoff + '\n'))
                self.assertIn('\n## Record and plan\nWhen every stage is done, run:\n', prompt)
                self.assertIn('Run method-dir once before the first stage to make the folders: ', prompt)

    def test_command_lines_name_the_rendering_install_and_quote_every_argument(self):
        prompt, (_, idea, _, record, _, path) = prompt_for(
            'bmad', [item('Try the lid', 'experiment-led')])
        self.assertIn('Run method-dir once before the first stage to make the folders: ', prompt)
        method_dir_line = [line for line in prompt.splitlines()
                           if line.startswith('Run method-dir once before the first stage')][0]
        self.assertIn('\n## Record and plan\nWhen every stage is done, run:\n', prompt)
        record_line = prompt.split('When every stage is done, run:\n', 1)[1].splitlines()[0]
        tool = str(Path(codec.__file__).resolve().parent / 'idea.py')
        store = record['source_files']['detail']['path'].rsplit('/', 1)[0]
        folder = '/example/Work \U0001f4a1/docs/ideas/' + idea['idea_id']
        self.assertEqual(shlex.split(method_dir_line.split(': ', 1)[1]),
                         [sys.executable, tool, '--store', store, 'method-dir', idea['idea_id']])
        self.assertEqual(shlex.split(record_line),
                         [sys.executable, tool, '--store', store, 'record-method', idea['idea_id'],
                          '--dir', folder, '--expected-revision', str(record['source_revision']),
                          '--actor', 'assistant'])

    def test_command_quoting_covers_both_shells_for_a_tricky_workspace(self):
        quote = getattr(codec, '_command_line', None)
        if quote is None:
            self.fail('method command quoting helper is missing')
        tricky = "/tmp/a b'c$d"
        argv = [sys.executable, '/tmp/idea.py', '--store', tricky + '/store', 'record-method',
                'idea_x', '--dir', tricky + '/docs', '--expected-revision', '7', '--actor', 'assistant']
        posix = quote(argv, False)
        self.assertEqual(posix, ' '.join(shlex.quote(part) for part in argv))
        self.assertEqual(shlex.split(posix), argv)
        self.assertIn('$', posix)
        windows = quote(argv, True)
        self.assertEqual(windows, subprocess.list2cmdline(argv))
        self.assertIn('"', windows)
        self.assertIn('$', windows)


# The no-stage literals below come from the base commit; see the module docstring.
LITERAL_PROJECTION = '{"handoff":{"design_set":null,"handoff_id":"handoff_44444444444444444444444444444444","path":"/example/Café Store/history/idea_11111111111111111111111111111111/metadata/4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3.md","prompt":"/glitch-plan\\n\\nPaste this prompt into a NEW window or pane. Use the confirmed workspace and immutable planning source below. Align is done; this is the input for Plan. Retain this exact Idea trace in the plan.\\n\\n## Idea trace\\nidea_id: idea_11111111111111111111111111111111\\nidea_revision: 7\\n\\n## Method\\nFull Plan Up Front\\nFixed now: Clear scope and acceptance criteria\\nEarns the next step: Verification of the bounded change\\nPlan to this contract: what is fixed now comes first in the plan; nothing later starts before it has earned the next step.\\n\\n## Planning source\\n    {\\n      \\"design_set\\": null,\\n      \\"discovery\\": {\\n        \\"audience\\": \\"Home cooks\\",\\n        \\"challenges\\": [\\n          {\\n            \\"challenge\\": \\"Is this a real pain?\\",\\n            \\"response\\": \\"Reported three times\\"\\n          }\\n        ],\\n        \\"evidence\\": \\"Three complaints\\",\\n        \\"kill_criteria\\": \\"Nobody cleans lids\\",\\n        \\"prior_art\\": [\\n          {\\n            \\"differs\\": \\"Ours needs no scrubbing\\",\\n            \\"does\\": \\"Scrubs lids\\",\\n            \\"licence\\": \\"Not stated\\",\\n            \\"link\\": \\"https://example.invalid/brush\\",\\n            \\"name\\": \\"Lid brush\\"\\n          }\\n        ],\\n        \\"prior_art_none\\": false,\\n        \\"prior_art_searched\\": \\"\\",\\n        \\"problem\\": \\"Lids are hard to clean\\",\\n        \\"workaround\\": \\"Scrub by hand\\"\\n      },\\n      \\"exploration\\": {\\n        \\"alternatives\\": [\\n          {\\n            \\"reason\\": \\"Simpler\\",\\n            \\"route\\": \\"Clean existing lid\\"\\n          }\\n        ],\\n        \\"assumptions\\": [],\\n        \\"experiment\\": null,\\n        \\"investment\\": null,\\n        \\"learning\\": [],\\n        \\"next_slice\\": \\"Check lid\\",\\n        \\"outcome\\": \\"Easier cleaning\\",\\n        \\"scope\\": \\"small-change\\",\\n        \\"scope_reason\\": \\"One lid\\",\\n        \\"sketch\\": [\\n          {\\n            \\"done_when\\": \\"Lid is checked\\",\\n            \\"method\\": null,\\n            \\"title\\": \\"Check the lid\\",\\n            \\"why_next\\": \\"Cheapest test\\"\\n          }\\n        ]\\n      },\\n      \\"live_detail\\": \\"/example/Café Store/idea_11111111111111111111111111111111.md\\",\\n      \\"method\\": {\\n        \\"memory\\": {\\n          \\"rationale\\": null,\\n          \\"sources\\": [],\\n          \\"status\\": \\"unavailable\\"\\n        },\\n        \\"reason\\": \\"Known change\\",\\n        \\"selection\\": \\"bounded-plan\\"\\n      },\\n      \\"packet_path\\": \\"/example/Café Store/history/idea_11111111111111111111111111111111/metadata/4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3.md\\",\\n      \\"revision_evidence\\": {\\n        \\"path\\": \\"/example/Café Store/history/idea_11111111111111111111111111111111/r7.md\\",\\n        \\"sha256\\": \\"3333333333333333333333333333333333333333333333333333333333333333\\"\\n      },\\n      \\"workspace\\": {\\n        \\"confirmed\\": true,\\n        \\"name\\": \\"fixture\\",\\n        \\"path\\": \\"/example/Work 💡\\"\\n      }\\n    }\\n","sha256":"4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3","source_digest":"3b21218903190c32e27739f744b69c2da265d0086d924c069a07f5b72c2d35ad","source_files":{"detail":{"path":"/example/Café Store/idea_11111111111111111111111111111111.md","sha256":"1111111111111111111111111111111111111111111111111111111111111111"},"index":{"path":"/example/Café Store/IDEAS.md","sha256":"2222222222222222222222222222222222222222222222222222222222222222"},"revision":{"path":"/example/Café Store/history/idea_11111111111111111111111111111111/r7.md","sha256":"3333333333333333333333333333333333333333333333333333333333333333"}},"source_revision":7},"handoff_status":{"available":true,"code":"ok"}}'

LITERAL_REPLAY = '{"backlog_revision":2,"code":"ok","draft_version":1,"handoff":{"design_set":null,"handoff_id":"handoff_44444444444444444444444444444444","path":"/example/Café Store/history/idea_11111111111111111111111111111111/metadata/4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3.md","prompt":"/glitch-plan\\n\\nPaste this prompt into a NEW window or pane. Use the confirmed workspace and immutable planning source below. Align is done; this is the input for Plan. Retain this exact Idea trace in the plan.\\n\\n## Idea trace\\nidea_id: idea_11111111111111111111111111111111\\nidea_revision: 7\\n\\n## Method\\nFull Plan Up Front\\nFixed now: Clear scope and acceptance criteria\\nEarns the next step: Verification of the bounded change\\nPlan to this contract: what is fixed now comes first in the plan; nothing later starts before it has earned the next step.\\n\\n## Planning source\\n    {\\n      \\"design_set\\": null,\\n      \\"discovery\\": {\\n        \\"audience\\": \\"Home cooks\\",\\n        \\"challenges\\": [\\n          {\\n            \\"challenge\\": \\"Is this a real pain?\\",\\n            \\"response\\": \\"Reported three times\\"\\n          }\\n        ],\\n        \\"evidence\\": \\"Three complaints\\",\\n        \\"kill_criteria\\": \\"Nobody cleans lids\\",\\n        \\"prior_art\\": [\\n          {\\n            \\"differs\\": \\"Ours needs no scrubbing\\",\\n            \\"does\\": \\"Scrubs lids\\",\\n            \\"licence\\": \\"Not stated\\",\\n            \\"link\\": \\"https://example.invalid/brush\\",\\n            \\"name\\": \\"Lid brush\\"\\n          }\\n        ],\\n        \\"prior_art_none\\": false,\\n        \\"prior_art_searched\\": \\"\\",\\n        \\"problem\\": \\"Lids are hard to clean\\",\\n        \\"workaround\\": \\"Scrub by hand\\"\\n      },\\n      \\"exploration\\": {\\n        \\"alternatives\\": [\\n          {\\n            \\"reason\\": \\"Simpler\\",\\n            \\"route\\": \\"Clean existing lid\\"\\n          }\\n        ],\\n        \\"assumptions\\": [],\\n        \\"experiment\\": null,\\n        \\"investment\\": null,\\n        \\"learning\\": [],\\n        \\"next_slice\\": \\"Check lid\\",\\n        \\"outcome\\": \\"Easier cleaning\\",\\n        \\"scope\\": \\"small-change\\",\\n        \\"scope_reason\\": \\"One lid\\",\\n        \\"sketch\\": [\\n          {\\n            \\"done_when\\": \\"Lid is checked\\",\\n            \\"method\\": null,\\n            \\"title\\": \\"Check the lid\\",\\n            \\"why_next\\": \\"Cheapest test\\"\\n          }\\n        ]\\n      },\\n      \\"live_detail\\": \\"/example/Café Store/idea_11111111111111111111111111111111.md\\",\\n      \\"method\\": {\\n        \\"memory\\": {\\n          \\"rationale\\": null,\\n          \\"sources\\": [],\\n          \\"status\\": \\"unavailable\\"\\n        },\\n        \\"reason\\": \\"Known change\\",\\n        \\"selection\\": \\"bounded-plan\\"\\n      },\\n      \\"packet_path\\": \\"/example/Café Store/history/idea_11111111111111111111111111111111/metadata/4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3.md\\",\\n      \\"revision_evidence\\": {\\n        \\"path\\": \\"/example/Café Store/history/idea_11111111111111111111111111111111/r7.md\\",\\n        \\"sha256\\": \\"3333333333333333333333333333333333333333333333333333333333333333\\"\\n      },\\n      \\"workspace\\": {\\n        \\"confirmed\\": true,\\n        \\"name\\": \\"fixture\\",\\n        \\"path\\": \\"/example/Work 💡\\"\\n      }\\n    }\\n","sha256":"4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3","source_digest":"3b21218903190c32e27739f744b69c2da265d0086d924c069a07f5b72c2d35ad","source_files":{"detail":{"path":"/example/Café Store/idea_11111111111111111111111111111111.md","sha256":"1111111111111111111111111111111111111111111111111111111111111111"},"index":{"path":"/example/Café Store/IDEAS.md","sha256":"2222222222222222222222222222222222222222222222222222222222222222"},"revision":{"path":"/example/Café Store/history/idea_11111111111111111111111111111111/r7.md","sha256":"3333333333333333333333333333333333333333333333333333333333333333"}},"source_revision":7},"handoff_current":true,"handoff_id":"handoff_44444444444444444444444444444444","handoff_index":1,"idea_id":"idea_11111111111111111111111111111111","ok":true,"path":"history/idea_11111111111111111111111111111111/metadata/4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3.md","request_id":"handoff:fixture-1","revision":7,"sha256":"4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3","write_state":"applied"}'


def _canon(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


class NoStageCompatibilitySweepTests(unittest.TestCase):
    def _no_stage(self):
        state, idea, design, record = fixture()
        raw = codec.encode_record(record)
        link = codec.record_link(record, raw)
        root = record['source_files']['detail']['path'].rsplit('/', 1)[0]
        return state, idea, design, record, link, root + '/' + link['path']

    def test_render_matches_the_base_commit_bytes(self):
        _, _, _, record, _, path = self._no_stage()
        self.assertEqual(codec.render_prompt(record, path), LITERAL_PROMPT)

    def _project(self, state, idea, record, link):
        entry = dict(record=record, evidence=link)
        provider = handoffs.HandoffProvider(mock.Mock(handoffs=mock.Mock(return_value=[entry])))
        with mock.patch.object(provider, '_current', return_value=dict(available=True, code='ok')):
            return _canon(provider.project(state, idea, None))

    def test_projection_matches_the_base_commit_bytes(self):
        state, idea, _, record, link, _ = self._no_stage()
        self.assertEqual(self._project(state, idea, record, link), LITERAL_PROJECTION)

    def test_preflight_settles_on_the_base_commit_prompt(self):
        _, _, _, record, link, _ = self._no_stage()
        seen = []
        real = codec.render_prompt_that_fits

        def wrapped(*args):
            seen.append(real(*args))
            return seen[-1]

        result = dict(ok=True, code='ok', request_id='handoff:fixture-1')
        with mock.patch.object(codec, 'render_prompt_that_fits', wrapped):
            storage.Store._handoff_http_preflight(None, record, link, result)
        self.assertEqual(seen[-1], LITERAL_PROMPT)

    def test_near_limit_projection_matches_the_base_commit_bytes(self):
        state, idea, _, record, link, path = self._no_stage()
        entry = dict(record=record, evidence=link)
        status = dict(available=True, code='ok')
        public = handoffs.HandoffProvider(mock.Mock())._public

        def size(prompt):
            handoff = public(entry, prompt)
            return len(storage._request_json(dict(handoff=handoff, handoff_status=status)))

        old_size = size(codec.render_prompt(record, path, with_method=False))
        provider = handoffs.HandoffProvider(mock.Mock(handoffs=mock.Mock(return_value=[entry])))
        with mock.patch.object(storage, 'MAX_INPUT', old_size):
            with mock.patch.object(provider, '_current', return_value=status):
                prompt = provider.project(state, idea, None)['handoff']['prompt']
        self.assertEqual(prompt, LITERAL_NEAR_LIMIT_PROMPT)
        self.assertNotIn('## Method', prompt)

    def test_receipt_replay_matches_the_base_commit_bytes(self):
        _, idea, _, record, link, _ = self._no_stage()
        session, request = 'session_' + '5' * 32, 'handoff:fixture-1'
        receipt = dict(ok=True, code='ok', request_id=request, write_state='applied', idea_id=idea['idea_id'],
                       revision=idea['revision'], draft_version=1, backlog_revision=2, handoff_index=1,
                       handoff_id=record['handoff_id'], path=link['path'], sha256=link['sha256'])
        expected = dict(operation='handoff', payload=dict(request_id=request, idea_id=idea['idea_id'],
                        expected_revision=idea['revision'], expected_draft_version=1, expected_backlog_revision=2))
        store = mock.MagicMock()
        store.transaction.return_value.__enter__.return_value = dict(ideas={idea['idea_id']: idea})
        store._read_receipts.return_value = (None, None, dict(receipts={request: dict(result=receipt,
            payload_sha256=handoffs.digest(storage._request_json(expected)))}))
        store.handoffs.return_value = [dict(record=record, evidence=link)]
        provider = handoffs.HandoffProvider(store)
        context = mock.Mock(session_id=session)
        with mock.patch.object(provider, '_current', return_value=dict(available=True, code='ok')):
            replayed = provider.reconcile(receipt, context, request)
        self.assertEqual(_canon(replayed), LITERAL_REPLAY)


LITERAL_PROMPT = '/glitch-plan\n\nPaste this prompt into a NEW window or pane. Use the confirmed workspace and immutable planning source below. Align is done; this is the input for Plan. Retain this exact Idea trace in the plan.\n\n## Idea trace\nidea_id: idea_11111111111111111111111111111111\nidea_revision: 7\n\n## Method\nFull Plan Up Front\nFixed now: Clear scope and acceptance criteria\nEarns the next step: Verification of the bounded change\nPlan to this contract: what is fixed now comes first in the plan; nothing later starts before it has earned the next step.\n\n## Planning source\n    {\n      "design_set": null,\n      "discovery": {\n        "audience": "Home cooks",\n        "challenges": [\n          {\n            "challenge": "Is this a real pain?",\n            "response": "Reported three times"\n          }\n        ],\n        "evidence": "Three complaints",\n        "kill_criteria": "Nobody cleans lids",\n        "prior_art": [\n          {\n            "differs": "Ours needs no scrubbing",\n            "does": "Scrubs lids",\n            "licence": "Not stated",\n            "link": "https://example.invalid/brush",\n            "name": "Lid brush"\n          }\n        ],\n        "prior_art_none": false,\n        "prior_art_searched": "",\n        "problem": "Lids are hard to clean",\n        "workaround": "Scrub by hand"\n      },\n      "exploration": {\n        "alternatives": [\n          {\n            "reason": "Simpler",\n            "route": "Clean existing lid"\n          }\n        ],\n        "assumptions": [],\n        "experiment": null,\n        "investment": null,\n        "learning": [],\n        "next_slice": "Check lid",\n        "outcome": "Easier cleaning",\n        "scope": "small-change",\n        "scope_reason": "One lid",\n        "sketch": [\n          {\n            "done_when": "Lid is checked",\n            "method": null,\n            "title": "Check the lid",\n            "why_next": "Cheapest test"\n          }\n        ]\n      },\n      "live_detail": "/example/Café Store/idea_11111111111111111111111111111111.md",\n      "method": {\n        "memory": {\n          "rationale": null,\n          "sources": [],\n          "status": "unavailable"\n        },\n        "reason": "Known change",\n        "selection": "bounded-plan"\n      },\n      "packet_path": "/example/Café Store/history/idea_11111111111111111111111111111111/metadata/4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3.md",\n      "revision_evidence": {\n        "path": "/example/Café Store/history/idea_11111111111111111111111111111111/r7.md",\n        "sha256": "3333333333333333333333333333333333333333333333333333333333333333"\n      },\n      "workspace": {\n        "confirmed": true,\n        "name": "fixture",\n        "path": "/example/Work 💡"\n      }\n    }\n'

LITERAL_NEAR_LIMIT_PROMPT = '/glitch-plan\n\nPaste this prompt into a NEW window or pane. Use the confirmed workspace and immutable planning source below. Align is done; this is the input for Plan. Retain this exact Idea trace in the plan.\n\n## Idea trace\nidea_id: idea_11111111111111111111111111111111\nidea_revision: 7\n\n## Planning source\n    {\n      "design_set": null,\n      "discovery": {\n        "audience": "Home cooks",\n        "challenges": [\n          {\n            "challenge": "Is this a real pain?",\n            "response": "Reported three times"\n          }\n        ],\n        "evidence": "Three complaints",\n        "kill_criteria": "Nobody cleans lids",\n        "prior_art": [\n          {\n            "differs": "Ours needs no scrubbing",\n            "does": "Scrubs lids",\n            "licence": "Not stated",\n            "link": "https://example.invalid/brush",\n            "name": "Lid brush"\n          }\n        ],\n        "prior_art_none": false,\n        "prior_art_searched": "",\n        "problem": "Lids are hard to clean",\n        "workaround": "Scrub by hand"\n      },\n      "exploration": {\n        "alternatives": [\n          {\n            "reason": "Simpler",\n            "route": "Clean existing lid"\n          }\n        ],\n        "assumptions": [],\n        "experiment": null,\n        "investment": null,\n        "learning": [],\n        "next_slice": "Check lid",\n        "outcome": "Easier cleaning",\n        "scope": "small-change",\n        "scope_reason": "One lid",\n        "sketch": [\n          {\n            "done_when": "Lid is checked",\n            "method": null,\n            "title": "Check the lid",\n            "why_next": "Cheapest test"\n          }\n        ]\n      },\n      "live_detail": "/example/Café Store/idea_11111111111111111111111111111111.md",\n      "method": {\n        "memory": {\n          "rationale": null,\n          "sources": [],\n          "status": "unavailable"\n        },\n        "reason": "Known change",\n        "selection": "bounded-plan"\n      },\n      "packet_path": "/example/Café Store/history/idea_11111111111111111111111111111111/metadata/4aae205fe72a23d0b7dd25fb1777f872d9b42932b46c4fd401f432e12333a4b3.md",\n      "revision_evidence": {\n        "path": "/example/Café Store/history/idea_11111111111111111111111111111111/r7.md",\n        "sha256": "3333333333333333333333333333333333333333333333333333333333333333"\n      },\n      "workspace": {\n        "confirmed": true,\n        "name": "fixture",\n        "path": "/example/Work 💡"\n      }\n    }\n'


if __name__ == '__main__':
    unittest.main()
