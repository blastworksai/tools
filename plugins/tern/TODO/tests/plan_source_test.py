"""CP2 (SKILLS-360): plan_source move, plan outline, and the adapters' common helpers."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin' / 'adapters'))
sys.path.insert(0, str(ROOT / 'bin'))
import common  # noqa: E402
import plan_outline  # noqa: E402
import plan_source  # noqa: E402
import todo  # noqa: E402

LIVE_PLAN = Path('/opt/glitch/plans/tern-todo-watch-the-pane.md')
MOVED = ('START', 'END', 'CHECKPOINT_BLOCK_BYTES', 'SCAN_CHUNK_BYTES', 'START_MARKER', 'END_MARKER',
         'MARKERS', 'MARKER_TAIL_BYTES', 'STATES', 'MAX_CHECKPOINTS', 'MAX_TASKS', 'MAX_ITEMS',
         'MAX_ENTITIES', 'ITEM_KINDS', 'ID_RE', 'LegacyPlan', 'InvalidCheckpointBlock',
         'CatalogScanExceeded', '_text', '_entity', 'validate', '_plan_chunks', '_scan_checkpoint_block',
         'read_plan', 'verify_glitch_root', '_plan_area', '_canonical_plan', 'catalog_root',
         '_raise_walk_error', 'resolve_execute_plan')

SYNTHETIC_PLAN = '''# Feature: Synthetic outline

## START HERE

First line to resume.
Second line.

## Steps

### CP1 — Build the first thing

```bash
### CP9 — not a heading, inside a fence
```

### CP2 — Build the second thing

## Progress

- one
  - nested detail
- two
- three
- four
- five
- six

''' + plan_source.START + '''
```json
{"schema": 2, "plan_id": "plan-0123456789ab", "title": "Synthetic outline", "current": null,
 "checkpoints": [{"id": "cp1", "text": "Build the first thing", "state": "done"},
                 {"id": "cp2", "text": "Build the second thing", "state": "pending"}]}
```
''' + plan_source.END + '\n'


def checkpoint_ids(titles):
    ids = []
    for title in titles:
        match = re.match(r'CP\s?(\d+)', title, re.IGNORECASE)
        ids.append(f'cp{int(match.group(1))}' if match else title)
    return ids


class Scratch(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='plan-source-test-')).resolve()
        os.chmod(self.base, 0o700)
        self.addCleanup(shutil.rmtree, self.base)


class PlanSourceMove(Scratch):
    def test_todo_names_resolve_to_the_moved_objects(self):
        for name in MOVED:
            with self.subTest(name=name):
                self.assertIs(getattr(todo, name), getattr(plan_source, name))
        self.assertIs(todo._catalog_root, plan_source.catalog_root)

    def test_plan_source_imports_nothing_from_the_plugin(self):
        source = (ROOT / 'bin' / 'plan_source.py').read_text()
        imported = set(re.findall(r'^\s*(?:from|import)\s+([A-Za-z_][\w.]*)', source, re.MULTILINE))
        self.assertTrue(imported <= {'__future__', 'codecs', 'collections.abc', 'json', 'os', 'pathlib',
                                     're', 'stat', 'typing'}, imported)

    def test_read_plan_on_a_plan_with_a_block(self):
        path = self.base / 'plan.md'
        path.write_text(SYNTHETIC_PLAN)
        plan = plan_source.read_plan(path)
        self.assertEqual((plan['plan_id'], [c['id'] for c in plan['checkpoints']]),
                         ('plan-0123456789ab', ['cp1', 'cp2']))
        legacy = self.base / 'legacy.md'
        legacy.write_text('# Feature: no block\n')
        with self.assertRaises(plan_source.LegacyPlan):
            plan_source.read_plan(legacy)

    def test_ssh_reader_bundle_runs_standalone_from_stdin(self):
        path = self.base / 'plan.md'
        path.write_text(SYNTHETIC_PLAN)
        payload = todo._ssh_reader_bytes()
        payload.decode('ascii')
        result = subprocess.run([sys.executable, '-I', '-', 'source', '--plan', str(path)], input=payload,
                                capture_output=True, timeout=10, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['plan'], plan_source.read_plan(path))

    def test_installed_entry_point_finds_plan_source_under_isolated_mode(self):
        path = self.base / 'plan.md'
        path.write_text(SYNTHETIC_PLAN)
        result = subprocess.run([sys.executable, '-I', str(ROOT / 'bin' / 'todo.py'), 'source', '--plan', str(path)],
                                capture_output=True, text=True, timeout=10, cwd=self.base)
        self.assertEqual((result.returncode, json.loads(result.stdout)['plan']['plan_id']), (0, 'plan-0123456789ab'))


class Outline(Scratch):
    def test_synthetic_outline_and_drift_against_its_block(self):
        path = self.base / 'plan.md'
        path.write_text(SYNTHETIC_PLAN)
        view = plan_outline.outline(path)
        self.assertEqual(view, {
            'title': 'Synthetic outline',
            'start_here': ['First line to resume.', 'Second line.'],
            'checkpoints': ['CP1 — Build the first thing', 'CP2 — Build the second thing'],
            'progress': ['two', 'three', 'four', 'five', 'six'],
            'source': 'plan text'})
        block = plan_source.read_plan(path)
        self.assertEqual(checkpoint_ids(view['checkpoints']), [c['id'] for c in block['checkpoints']])

    @unittest.skipUnless(LIVE_PLAN.is_file(), 'the live CP2 plan is only on the Glitch estate host')
    def test_real_plan_copy_outline_names_the_same_checkpoints_as_its_block(self):
        copy = self.base / LIVE_PLAN.name
        shutil.copyfile(LIVE_PLAN, copy)
        view = plan_outline.outline(copy)
        block = plan_source.read_plan(copy)
        self.assertEqual(view['title'], 'TODO watches the pane')
        self.assertEqual(view['source'], 'plan text')
        self.assertTrue(view['start_here'] and len(view['start_here']) <= 12)
        self.assertTrue(1 <= len(view['progress']) <= 5)
        self.assertTrue(all(len(line) <= 240 for line in view['start_here'] + view['progress'] + view['checkpoints']))
        self.assertEqual(checkpoint_ids(view['checkpoints']), [c['id'] for c in block['checkpoints']])

    def test_first_heading_is_the_fallback_title(self):
        path = self.base / 'plain.md'
        path.write_text('# Plain plan\n\n## Checkpoint one\n')
        self.assertEqual(plan_outline.outline(path)['title'], 'Plain plan')
        self.assertEqual(plan_outline.outline(path)['checkpoints'], ['Checkpoint one'])

    def test_outline_refuses_symlink_fifo_and_oversize(self):
        real = self.base / 'real.md'
        real.write_text(SYNTHETIC_PLAN)
        link = self.base / 'link.md'
        link.symlink_to(real)
        with self.assertRaises(OSError):
            plan_outline.outline(link)
        fifo = self.base / 'fifo.md'
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ValueError, 'regular'):
            plan_outline.outline(fifo)
        with self.assertRaisesRegex(ValueError, 'outline limit'):
            plan_outline.outline(real, limit_bytes=100)


class OpenAndTail(Scratch):
    def write_records(self, path, count, marker_at=None, pad=40):
        with open(path, 'w') as stream:
            for index in range(count):
                record = {'n': index, 'pad': 'x' * pad}
                if index == marker_at:
                    record['marker'] = True
                stream.write(json.dumps(record) + '\n')

    def test_tail_extends_backwards_until_found(self):
        path = self.base / 's.jsonl'
        self.write_records(path, 200, marker_at=5)
        limits = common.Limits(tail_bytes=128, max_bytes=1 << 20)
        calls = []

        def until(records):
            calls.append(len(records))
            return any(r.get('marker') for r in records)

        records = common.tail_jsonl(path, [self.base], limits, until)
        self.assertTrue(any(r.get('marker') for r in records))
        self.assertEqual(records[-1]['n'], 199)
        self.assertGreater(len(calls), 3)  # it doubled several times
        self.assertEqual([r['n'] for r in records], sorted(r['n'] for r in records))

    def test_tail_stops_at_the_cap_and_drops_the_partial_first_line(self):
        path = self.base / 's.jsonl'
        self.write_records(path, 500)
        with open(path, 'ab') as stream:
            stream.write(b'\xff\xfe not json\n{"n": 500, "pad": "tail"}\n')
        limits = common.Limits(tail_bytes=100, max_bytes=1000)
        records = common.tail_jsonl(path, [self.base], limits, lambda records: False)
        self.assertEqual(records[-1], {'n': 500, 'pad': 'tail'})
        line = len(json.dumps({'n': 100, 'pad': 'x' * 40})) + 1
        self.assertLessEqual(len(records), 1000 // line + 1)
        self.assertTrue(all(set(r) == {'n', 'pad'} for r in records))  # no cut first line survived
        self.assertGreater(records[0]['n'], 400)

    def test_small_file_is_read_whole(self):
        path = self.base / 's.jsonl'
        self.write_records(path, 3)
        self.assertEqual([r['n'] for r in common.tail_jsonl(path, [self.base], common.Limits(), lambda r: False)],
                         [0, 1, 2])

    def test_open_regular_refuses_symlink_fifo_and_outside_root(self):
        inside = self.base / 'home'
        inside.mkdir()
        good = inside / 'a.jsonl'
        good.write_text('{}\n')
        os.close(common.open_regular(good, [inside]))
        link = inside / 'link.jsonl'
        link.symlink_to(good)
        with self.assertRaises(OSError):
            common.open_regular(link, [inside])
        fifo = inside / 'pipe.jsonl'
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ValueError, 'regular'):
            common.open_regular(fifo, [inside])
        outside = self.base / 'outside.jsonl'
        outside.write_text('{}\n')
        with self.assertRaisesRegex(ValueError, 'outside'):
            common.open_regular(outside, [inside])
        escape = inside / 'escape'
        escape.symlink_to(self.base)
        with self.assertRaises(OSError):  # a link at any level is refused by the openat walk
            common.open_regular(escape / 'outside.jsonl', [inside])
        with self.assertRaisesRegex(ValueError, 'absolute'):
            common.open_regular(Path('relative.jsonl'), [inside])


class States(unittest.TestCase):
    def test_table(self):
        table = {'pending': 'pending', 'todo': 'pending', 'not_started': 'pending',
                 'in_progress': 'active', 'active': 'active', 'running': 'active',
                 'completed': 'done', 'done': 'done', 'complete': 'done', 'blocked': 'blocked',
                 'cancelled': 'cancelled', 'canceled': 'cancelled', 'deleted': 'cancelled'}
        for word, state in table.items():
            with self.subTest(word=word):
                self.assertEqual(common.normalise_state(word), state)
        for word in ('in-progress-ish', 'finished', '', None, 3):
            with self.subTest(word=word), self.assertRaises(common.FormatChanged):
                common.normalise_state(word)


class PlanArg(unittest.TestCase):
    def test_matches(self):
        cases = {'/glitch-execute p.md': 'p.md',
                 '$glitch-execute  p.md': 'p.md',
                 '/skill:glitch-execute "a b.md"': 'a b.md',
                 "/glitch-execute 'plans/x y.md' now": 'plans/x y.md',
                 'please run\n$glitch-execute\tplans/z.md': 'plans/z.md'}
        for text, argument in cases.items():
            with self.subTest(text=text):
                self.assertEqual(common.extract_plan_arg(text), argument)

    def test_non_matches(self):
        for text in ('/glitch-executes p.md', 'glitch-execute p.md', '/glitch-execute', '/glitch-execute   ',
                     '/glitch-plan p.md', 'see foo/glitch-execute p.md', '/glitch-execute ""',
                     '/glitch-execute ' + 'a' * 1025, None):
            with self.subTest(text=text):
                self.assertIsNone(common.extract_plan_arg(text))


GOOD_PLAN = {'schema': 2, 'plan_id': 'plan-0123456789ab', 'title': 'T', 'current': 'cp1', 'checkpoints': [
    {'id': 'cp1', 'text': 'one', 'state': 'active', 'tasks': [
        {'id': 't1', 'text': 'task', 'state': 'pending', 'items': [
            {'id': 'i1', 'text': 'edit', 'state': 'pending', 'kind': 'file', 'path': 'a.py'}]}]}]}


def good_output(**changes):
    value = {'status': 'ok', 'adapter': 'claude', 'session_ref': 'abc', 'proof': 'exact',
             'todos': {'status': 'ok', 'items': [{'text': 'Write tests', 'state': 'active'}]},
             'plan': {'status': 'ok', 'path': '/opt/glitch/plans/p.md', 'label': 'Last requested plan',
                      'view': {'kind': 'outline', 'title': 'P', 'start_here': [], 'checkpoints': ['CP1 — a'],
                               'progress': [], 'source': 'plan text'}},
             'observed_at': 1764800000000}
    value.update(changes)
    return value


class Output(unittest.TestCase):
    def test_accepts_good_objects(self):
        common.validate_output(good_output())
        common.validate_output(good_output(status='no_agent', adapter=None, session_ref=None, proof=None,
                                           todos={'status': 'none', 'items': []},
                                           plan={'status': 'none', 'path': None, 'label': None, 'view': None}))
        common.validate_output(good_output(status='ambiguous', candidates=[{'pid': 10, 'adapter': 'claude'},
                                                                           {'pid': 11, 'adapter': 'codex'}]))
        common.validate_output(good_output(plan={'status': 'ok', 'path': '/p.md', 'label': 'Executing',
                                                 'view': {'kind': 'checkpoints', 'plan': GOOD_PLAN}}))

    def test_rejects(self):
        bad = [good_output(extra=1),
               good_output(status='finished'),
               good_output(candidates=[{'pid': 1, 'adapter': 'a'}, {'pid': 2, 'adapter': 'b'}]),
               good_output(error_code='boom'),
               good_output(proof='guess'),
               good_output(todos={'status': 'ok', 'items': [{'text': 'x', 'state': 'in_progress'}]}),
               good_output(todos={'status': 'ok', 'items': [{'text': 'x' * 241, 'state': 'done'}]}),
               good_output(todos={'status': 'ok', 'items': [{'text': 'x', 'state': 'done', 'raw': 'y'}]}),
               good_output(plan={'status': 'ok', 'path': '/p.md', 'label': 'Finished', 'view': None}),
               good_output(plan={'status': 'none', 'path': None, 'label': 'Executing', 'view': None}),
               good_output(observed_at=True)]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                common.validate_output(value)
        missing = good_output()
        del missing['observed_at']
        with self.assertRaises(ValueError):
            common.validate_output(missing)


SAMPLE_LOCKS = '''1: POSIX  ADVISORY  READ 8714 fc:00:2363357 128 128
5: FLOCK  ADVISORY  WRITE 2019219 fc:00:1320091 0 EOF
6: FLOCK  ADVISORY  WRITE 2437 08:30:11798030 0 EOF
12: FLOCK  ADVISORY  WRITE 1985021 08:30:680386 0 EOF
12: -> FLOCK  ADVISORY  WRITE 1985740 08:30:680386 0 EOF
13: OFDLCK ADVISORY  WRITE -1 fc:00:14571592 0 EOF
14: LEASE  ACTIVE    READ 77 fc:00:1 0 EOF
15: POSIX  ADVISORY  WRITE 723 00:1d:1418 0 EOF
'''


class CheckpointViewValidator(unittest.TestCase):
    def view(self, plan):
        return good_output(plan={'status': 'ok', 'path': '/p.md', 'label': 'Executing',
                                 'view': {'kind': 'checkpoints', 'plan': plan}})

    def test_extra_key_with_text_is_rejected_at_every_level(self):
        import copy
        for where in ('plan', 'checkpoint', 'task', 'item'):
            plan = copy.deepcopy(GOOD_PLAN)
            node = {'plan': plan, 'checkpoint': plan['checkpoints'][0],
                    'task': plan['checkpoints'][0]['tasks'][0],
                    'item': plan['checkpoints'][0]['tasks'][0]['items'][0]}[where]
            node['note'] = 'arbitrary text from a file'
            with self.subTest(where=where), self.assertRaises(ValueError):
                common.validate_output(self.view(plan))

    def test_unbounded_strings_and_bad_current_are_rejected(self):
        import copy
        for mutate in (lambda p: p.update(title='x' * 400),
                       lambda p: p['checkpoints'][0].update(text='y' * 5000),
                       lambda p: p.update(current='nope'),
                       lambda p: p['checkpoints'][0]['tasks'][0]['items'][0].pop('path')):
            plan = copy.deepcopy(GOOD_PLAN)
            mutate(plan)
            with self.assertRaises(ValueError):
                common.validate_output(self.view(plan))
        common.validate_output(self.view(GOOD_PLAN))


class OpenBeneath(Scratch):
    def test_archive_depth_limit_does_not_make_a_bare_name_unique(self) -> None:
        root = self.base / 'glitch'
        archive = root / 'plans' / 'archive'
        deep = archive.joinpath(*(['nested'] * (plan_source.MAX_ARCHIVE_DEPTH + 1)))
        for path in (root / '.claude/scripts/plan_check.py', root / '.claude/skills/glitch-execute/SKILL.md',
                     archive / 'probe.md', deep / 'probe.md'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(SYNTHETIC_PLAN)

        with self.assertRaises(ValueError):
            plan_source.resolve_literal_plan(str(root), 'probe.md')
        _, parts = plan_source.resolve_literal_plan(str(root), 'plans/archive/probe.md')
        self.assertEqual(Path('/', *parts), archive / 'probe.md')

    def test_symlinked_parent_inside_the_root_is_refused(self):
        inside = self.base / 'home'
        (inside / 'real').mkdir(parents=True)
        (inside / 'real' / 'a.jsonl').write_text('{}\n')
        (inside / 'via').symlink_to(inside / 'real')
        with self.assertRaises(OSError):
            common.open_regular(inside / 'via' / 'a.jsonl', [inside])
        os.close(common.open_regular(inside / 'real' / 'a.jsonl', [inside]))

    def test_a_parent_swapped_for_a_link_during_the_open_cannot_redirect_it(self):
        inside = self.base / 'home'
        (inside / 'sub').mkdir(parents=True)
        (inside / 'sub' / 'a.jsonl').write_text('original\n')
        other = self.base / 'other'
        other.mkdir()
        (other / 'a.jsonl').write_text('decoy\n')
        real_open, swapped = os.open, []

        def hook(path, *args, **kwargs):
            if not swapped and (str(path).endswith('sub') or str(path).endswith('a.jsonl')):
                swapped.append(1)
                (inside / 'sub').rename(inside / 'sub-moved')
                (inside / 'sub').symlink_to(other)
            return real_open(path, *args, **kwargs)
        from unittest import mock
        with mock.patch('os.open', hook):
            try:
                fd = common.open_regular(inside / 'sub' / 'a.jsonl', [inside])
            except OSError:
                return  # refused: the walk met the link
        with os.fdopen(fd) as stream:
            self.assertNotEqual(stream.read(), 'decoy\n')

    def absolute_opens(self, call):
        """Every os.open made by call() that names a path with a slash and no dir_fd."""
        from unittest import mock
        real_open, seen = os.open, []

        def spy(path, *args, **kwargs):
            if kwargs.get('dir_fd') is None:
                seen.append(os.fspath(path))
            return real_open(path, *args, **kwargs)
        with mock.patch('os.open', spy):
            call()
        return seen

    def test_both_walks_start_from_slash_and_open_no_folder_by_absolute_path(self):
        inside = (self.base / 'home').resolve()
        (inside / 'sub').mkdir(parents=True)
        (inside / 'sub' / 'a.jsonl').write_text('{}\n')
        seen = self.absolute_opens(lambda: os.close(common.open_regular(inside / 'sub' / 'a.jsonl', [inside])))
        self.assertEqual(seen, ['/'])
        plans = self.base / 'plans2'
        plans.mkdir()
        (plans / 'p.md').write_text(SYNTHETIC_PLAN)
        plans = plans.resolve()
        seen = self.absolute_opens(lambda: os.close(plan_source.open_beneath(plans / 'p.md', plans)))
        self.assertEqual(seen, ['/'])

    def swap_start_folder(self, start: Path, other: Path, call):
        """Run call() while the folder `start` is replaced by a link to `other` just before it is opened."""
        from unittest import mock
        real_open, swapped = os.open, []

        def hook(path, *args, **kwargs):
            if not swapped and os.path.basename(os.fspath(path)) == start.name:
                swapped.append(1)
                start.rename(start.with_name(start.name + '-moved'))
                start.symlink_to(other)
            return real_open(path, *args, **kwargs)
        with mock.patch('os.open', hook):
            try:
                fd = call()
            except OSError:
                return None, swapped
        with os.fdopen(fd) as stream:
            return stream.read(), swapped

    def test_the_starting_folder_swapped_for_a_link_cannot_redirect_either_walk(self):
        decoy = (self.base / 'decoy').resolve()
        decoy.mkdir()
        (decoy / 'a.jsonl').write_text('decoy\n')
        (decoy / 'p.md').write_text('decoy\n')
        home = (self.base / 'agent-home').resolve()
        home.mkdir()
        (home / 'a.jsonl').write_text('original\n')
        text, swapped = self.swap_start_folder(home, decoy, lambda: common.open_regular(home / 'a.jsonl', [home]))
        self.assertTrue(swapped)
        self.assertNotEqual(text, 'decoy\n')
        area = (self.base / 'plan-area').resolve()
        area.mkdir()
        (area / 'p.md').write_text('original\n')
        text, swapped = self.swap_start_folder(area, decoy, lambda: plan_source.open_beneath(area / 'p.md', area))
        self.assertTrue(swapped)
        self.assertNotEqual(text, 'decoy\n')

    def test_the_plan_area_is_never_resolved_again_before_the_walk(self):
        decoy = (self.base / 'decoy').resolve()
        decoy.mkdir()
        (decoy / 'p.md').write_text(SYNTHETIC_PLAN.replace('Synthetic outline', 'DECOY'))
        area = (self.base / 'area').resolve()
        area.mkdir()
        (area / 'p.md').write_text(SYNTHETIC_PLAN)
        real, swapped = os.path.realpath, []

        def hook(*args, **kwargs):  # the old code resolved the validated area here; a swap lands first
            if not swapped:
                swapped.append(1)
                area.rename(area.with_name('area-moved'))
                area.symlink_to(decoy)
            return real(*args, **kwargs)
        from unittest import mock
        with mock.patch('os.path.realpath', hook):
            try:
                text = plan_outline.outline(area / 'p.md', beneath=area)['title']
            except OSError:
                return
        self.assertNotEqual(text, 'DECOY')

    def test_literal_helpers_refuse_dots_relative_paths_and_every_link(self):
        for bad in ('relative/p.md', '/a/../b', '/a/\x00b', ''):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan_source.literal_parts(bad)
        self.assertEqual(plan_source.literal_parts('//a/./b//c'), ['a', 'b', 'c'])
        root = (self.base / 'g').resolve()
        for relative in ('.claude/scripts/plan_check.py', '.claude/skills/glitch-execute/SKILL.md', 'plans/archive/old/x.md'):
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / relative).write_text('# x\n')
        (root / 'plans' / 'p.md').write_text('# p\n')
        area, path = plan_source.resolve_literal_plan(str(root), 'p.md')
        self.assertEqual('/' + '/'.join(path), str(root / 'plans' / 'p.md'))
        self.assertEqual('/' + '/'.join(plan_source.resolve_literal_plan(str(root), 'x.md')[1]),
                         str(root / 'plans' / 'archive' / 'old' / 'x.md'))
        with self.assertRaises(ValueError):
            plan_source.resolve_literal_plan(str(root), '../x.md')
        link_root = self.base / 'g-link'
        link_root.symlink_to(root)
        with self.assertRaises(OSError):  # the root reached through a link: refused, not resolved
            plan_source.resolve_literal_plan(str(link_root), 'p.md')
        (root / 'plans' / 'ln.md').symlink_to(root / 'plans' / 'p.md')
        with self.assertRaises(OSError):
            plan_source.resolve_literal_plan(str(root), 'ln.md')

    def test_a_padded_title_the_source_accepts_passes_the_output_validator(self):
        plan = json.loads(json.dumps(GOOD_PLAN))
        plan['title'] = ' ' * 900 + 'T' + ' ' * 900
        plan['checkpoints'][0]['text'] = '\t' * 700 + 'one'
        plan_source.validate(plan)  # the source accepts it: only the trimmed length counts
        common.validate_output(good_output(plan={'status': 'ok', 'path': '/p.md', 'label': 'Executing',
                                                 'view': {'kind': 'checkpoints', 'plan': plan}}))

    def test_plan_source_open_beneath_refuses_links_and_the_reader_scan_is_capped(self):
        plans = self.base / 'plans'
        (plans / 'real').mkdir(parents=True)
        (plans / 'real' / 'p.md').write_text(SYNTHETIC_PLAN)
        (plans / 'via').symlink_to(plans / 'real')
        plans = plans.resolve()
        os.close(plan_source.open_beneath(plans / 'real' / 'p.md', plans))
        with self.assertRaises(OSError):
            plan_source.open_beneath(plans / 'via' / 'p.md', plans)
        with self.assertRaises(OSError):
            plan_outline.outline(plans / 'via' / 'p.md', beneath=plans)
        self.assertEqual(plan_outline.outline(plans / 'real' / 'p.md', beneath=plans)['title'], 'Synthetic outline')
        big = plans / 'big.md'
        with open(big, 'wb') as stream:
            stream.truncate(plan_source.PLAN_SCAN_BYTES + 1)
        reads = []
        real_read = plan_source._plan_chunks
        plan_source._plan_chunks = lambda *a, **k: reads.append(1) or real_read(*a, **k)
        try:
            with self.assertRaisesRegex(ValueError, 'larger'):
                plan_source.read_plan(big, beneath=plans)
        finally:
            plan_source._plan_chunks = real_read
        self.assertEqual(reads, [], 'a file over the cap is refused before any scan')


class Proc(Scratch):
    def test_locks_parses_sample_lines(self):
        (self.base / 'locks').write_text(SAMPLE_LOCKS)
        locks = common.ProcView(self.base).locks()
        self.assertEqual(locks, [
            {'pid': 8714, 'kind': 'POSIX', 'mode': 'READ', 'dev': 'fc:00', 'inode': 2363357},
            {'pid': 2019219, 'kind': 'FLOCK', 'mode': 'WRITE', 'dev': 'fc:00', 'inode': 1320091},
            {'pid': 2437, 'kind': 'FLOCK', 'mode': 'WRITE', 'dev': '08:30', 'inode': 11798030},
            {'pid': 1985021, 'kind': 'FLOCK', 'mode': 'WRITE', 'dev': '08:30', 'inode': 680386},
            {'pid': -1, 'kind': 'OFDLCK', 'mode': 'WRITE', 'dev': 'fc:00', 'inode': 14571592},
            {'pid': 723, 'kind': 'POSIX', 'mode': 'WRITE', 'dev': '00:1d', 'inode': 1418}])

    @unittest.skipUnless(Path('/proc/locks').is_file(), 'Linux /proc only')
    def test_real_flock_matches_stat_dev_inode_fd_targets_and_fdinfo(self):
        view = common.ProcView()
        path = self.base / 'held.lock'
        path.write_text('')
        with open(path, 'rb') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            dev, inode = view.stat_dev_inode(path)
            mine = [lock for lock in view.locks() if lock['pid'] == os.getpid() and lock['inode'] == inode]
            self.assertEqual(mine, [{'pid': os.getpid(), 'kind': 'FLOCK', 'mode': 'WRITE', 'dev': dev, 'inode': inode}])
            self.assertIn(str(path), view.fd_targets(os.getpid()))
            self.assertIn({'fd': handle.fileno(), 'target': str(path)}, view.fdinfo_locks(os.getpid()))

    def test_home_fails_closed_and_children_tree_is_watch_only(self):
        view = common.ProcView()
        self.assertEqual(view.home(str(os.getuid())), Path(pwd.getpwuid(os.getuid()).pw_dir))
        with self.assertRaises(ValueError):
            view.home('4294967294')
        with self.assertRaises(ValueError):
            view.home('no-such-account-for-tern-todo')
        with self.assertRaises(NotImplementedError):
            view.children_tree(os.getpid())
        self.assertEqual(view.fd_targets(2 ** 22 + 12345), [])


if __name__ == '__main__':
    unittest.main()
