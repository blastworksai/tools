"""Shared adapter harness and redaction-gate tests for TODO watch (SKILLS-360, CP2).

Every adapter in bin/adapters/<name>.py (except common.py) must pass the contract
cases in tests/adapters/<name>/cases.json (and any tests/adapters/acp/<bridge>/cases.json
whose cases name it). Binding contract: bin/adapters/CONTRACT.md.

cases.json is a JSON array of cases. Its JSON schema (machine-read by this file;
`{home}` in any string of procs, fds, fdinfo_locks and expect is replaced by the
case's private temp home):

SCHEMA-BEGIN
{
  "type": "array",
  "minItems": 1,
  "items": {
    "type": "object",
    "additionalProperties": false,
    "required": ["name", "kind", "runs"],
    "properties": {
      "name": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_.-]*$", "maxLength": 80},
      "kind": {"enum": ["positive", "drift", "cold_start", "after_clear", "two_plans",
                        "stale_pid_dead", "stale_pid_reused", "two_panes_same_cwd"]},
      "adapter": {"type": "string", "pattern": "^[a-z]+$"},
      "note": {"type": "string"},
      "files": {
        "type": "array",
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": ["src", "dst"],
          "properties": {
            "src": {"type": "string", "minLength": 1},
            "dst": {"type": "string", "minLength": 1},
            "mtime": {"type": "number"}
          }
        }
      },
      "procs": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": ["pid", "comm", "argv", "start_ticks"],
          "properties": {
            "pid": {"type": "integer", "minimum": 1},
            "ppid": {"type": "integer", "minimum": 0},
            "owner": {"type": "string", "pattern": "^[0-9]+$"},
            "birth": {"type": "string"},
            "comm": {"type": "string", "maxLength": 15},
            "argv": {"type": "array", "items": {"type": "string"}},
            "start_ticks": {"type": "integer", "minimum": 0},
            "pgrp": {"type": "integer"},
            "tpgid": {"type": "integer"},
            "tty_nr": {"type": "integer"}
          }
        }
      },
      "locks": {
        "type": "array",
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": ["pid", "kind", "mode"],
          "properties": {
            "pid": {"type": "integer"},
            "kind": {"enum": ["FLOCK", "POSIX", "OFDLCK"]},
            "mode": {"enum": ["READ", "WRITE"]},
            "path": {"type": "string", "minLength": 1},
            "dev": {"type": "string", "pattern": "^[0-9a-f]{2,}:[0-9a-f]{2,}$"},
            "inode": {"type": "integer"}
          }
        }
      },
      "fds": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"}}},
      "fdinfo_locks": {
        "type": "object",
        "additionalProperties": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["fd", "target"],
            "properties": {"fd": {"type": "integer"}, "target": {"type": "string"}}
          }
        }
      },
      "runs": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": ["pid", "expect"],
          "properties": {
            "pid": {"type": "integer"},
            "hint": {"type": ["string", "null"]},
            "expect": {
              "type": "object",
              "additionalProperties": false,
              "required": ["locate"],
              "properties": {
                "identify": {"type": "boolean"},
                "locate": {
                  "type": "object",
                  "additionalProperties": false,
                  "required": ["status"],
                  "properties": {
                    "status": {"enum": ["ok", "session_unknown", "ambiguous", "no_session_yet"]},
                    "proof": {"enum": ["exact", "last_seen", null]},
                    "ref": {"type": ["string", "null"]},
                    "cwd": {"type": ["string", "null"]}
                  }
                },
                "read": {
                  "type": "object",
                  "additionalProperties": false,
                  "required": ["todo_status"],
                  "properties": {
                    "todo_status": {"enum": ["ok", "ok_empty", "none", "format_changed"]},
                    "todos": {
                      "type": "array",
                      "items": {
                        "type": "object",
                        "additionalProperties": false,
                        "required": ["text", "state"],
                        "properties": {
                          "text": {"type": "string", "maxLength": 240},
                          "state": {"enum": ["pending", "active", "done", "blocked", "cancelled"]}
                        }
                      }
                    },
                    "invocations": {"type": "array", "items": {"type": "string", "maxLength": 1024}},
                    "boundary_seen": {"type": "boolean"}
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
SCHEMA-END

Cross-field rules (checked beside the schema):
- `files[].src` is relative to the fixture folder and stays inside it; `dst` is
  relative to the temp home and stays inside it. `locks[].path` is home-relative
  and needs a placed file; otherwise give `dev` + `inode`.
- `fds` / `fdinfo_locks` keys are pid strings. Proc defaults: ppid 1, owner "1000",
  birth "<start_ticks>", pgrp = tpgid = pid, tty_nr 34816.
- Every run pid is in `procs`. Case names are unique per folder.
- A case under tests/adapters/acp/<bridge>/ must name its `adapter`.
- `drift` cases expect read.todo_status `format_changed`.
- `stale_pid_dead` / `stale_pid_reused` runs expect locate status other than `ok`.
- `two_panes_same_cwd` has at least two runs; two `ok` runs never share a ref.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
ADAPTERS_DIR = ROOT / 'bin' / 'adapters'
FIXTURES = TESTS / 'adapters'
sys.path.insert(0, str(TESTS))
import redact_gate  # noqa: E402

# ---------------------------------------------------------------- vocabularies (CONTRACT.md)
LOCATE_KEYS = frozenset({'status', 'ref', 'proof', 'cwd', 'files'})
LOCATE_STATUSES = frozenset({'ok', 'session_unknown', 'ambiguous', 'no_session_yet'})
PROOFS = frozenset({'exact', 'last_seen', None})
READ_KEYS = frozenset({'todo_status', 'todos', 'invocations', 'boundary_seen', 'plan_touch'})
TODO_STATUSES = frozenset({'ok', 'ok_empty', 'none', 'format_changed'})
TODO_STATES = frozenset({'pending', 'active', 'done', 'blocked', 'cancelled'})
INVOCATION_SOURCES = frozenset({'user_command', 'skill_load', 'user_text', 'skill_read'})
OUTPUT_KEYS = frozenset({'status', 'adapter', 'session_ref', 'proof', 'todos', 'plan', 'observed_at'})
WATCH_EXTRA_KEYS = frozenset({'candidates', 'error_code', 'agent', 'board'})
WATCH_KEYS = frozenset({'agent', 'board'})  # watch.py prints both, always; the reader never
STATUSES = frozenset({'ok', 'ok_empty', 'no_agent', 'ambiguous', 'session_unknown', 'format_changed',
                      'sudo_refused', 'sudo_not_enabled', 'reader_missing', 'not_supported_os', 'error'})
PLAN_STATUSES = frozenset({'ok', 'none', 'unresolved', 'unreadable', 'unconfirmed'})
PLAN_LABELS = frozenset({'Last requested plan', 'Executing', 'Requested in the prompt', None})
VIEW_KINDS = frozenset({'checkpoints', 'outline'})
ADAPTER_NAMES = frozenset({'claude', 'codex', 'kimi', 'grok', 'agy', 'muse', 'omp', 'opencode'})
STALE_KINDS = frozenset({'stale_pid_dead', 'stale_pid_reused'})
MAX_TODOS, MAX_TEXT, MAX_ARG, MAX_REF = 100, 240, 1024, 200
CANARY_MARK = 'TODO' + '-CANARY-'  # built from parts: this file must pass the gate itself


# ---------------------------------------------------------------- schema
def load_schema() -> dict:
    text = __doc__.split('SCHEMA-BEGIN', 1)[1].split('SCHEMA-END', 1)[0]
    return json.loads(text)


SCHEMA = load_schema()
_TYPES = {'string': str, 'integer': int, 'number': (int, float), 'boolean': bool,
          'object': dict, 'array': list, 'null': type(None)}


def _type_ok(value, name: str) -> bool:
    if name in ('integer', 'number') and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[name])


def schema_errors(value, schema: dict, where: str = '$') -> list[str]:
    """Validate the JSON-schema subset used by SCHEMA. Returns error strings."""
    errors: list[str] = []
    if 'enum' in schema and value not in schema['enum']:
        return [f'{where}: not one of {schema["enum"]}']
    if 'type' in schema:
        names = schema['type'] if isinstance(schema['type'], list) else [schema['type']]
        if not any(_type_ok(value, n) for n in names):
            return [f'{where}: expected {"|".join(names)}']
    if isinstance(value, str):
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            errors.append(f'{where}: longer than {schema["maxLength"]}')
        if 'minLength' in schema and len(value) < schema['minLength']:
            errors.append(f'{where}: shorter than {schema["minLength"]}')
        if 'pattern' in schema and not re.search(schema['pattern'], value):
            errors.append(f'{where}: does not match {schema["pattern"]}')
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 'minimum' in schema:
        if value < schema['minimum']:
            errors.append(f'{where}: below {schema["minimum"]}')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0):
            errors.append(f'{where}: fewer than {schema["minItems"]} items')
        if 'items' in schema:
            for i, item in enumerate(value):
                errors += schema_errors(item, schema['items'], f'{where}[{i}]')
    if isinstance(value, dict):
        props = schema.get('properties', {})
        for key in schema.get('required', []):
            if key not in value:
                errors.append(f'{where}: missing {key}')
        extra = schema.get('additionalProperties', True)
        for key, item in value.items():
            if key in props:
                errors += schema_errors(item, props[key], f'{where}.{key}')
            elif extra is False:
                errors.append(f'{where}: unknown key {key}')
            elif isinstance(extra, dict):
                errors += schema_errors(item, extra, f'{where}.{key}')
    return errors


def _inside(base: Path, relative: str) -> bool:
    if not relative or os.path.isabs(relative) or '\\' in relative:
        return False
    parts = Path(relative).parts
    return '..' not in parts and (base / relative).resolve().is_relative_to(base.resolve())


def manifest_errors(cases, fixture_dir: Path, acp: bool = False) -> list[str]:
    """Schema plus cross-field rules for one cases.json."""
    errors = schema_errors(cases, SCHEMA)
    if errors:
        return errors
    names: set[str] = set()
    for i, case in enumerate(cases):
        at = f'$[{i}]({case["name"]})'
        if case['name'] in names:
            errors.append(f'{at}: duplicate name')
        names.add(case['name'])
        if acp and 'adapter' not in case:
            errors.append(f'{at}: an acp case must name its adapter')
        for f in case.get('files', []):
            if not _inside(fixture_dir, f['src']):
                errors.append(f'{at}: src escapes the fixture folder: {f["src"]}')
            elif not (fixture_dir / f['src']).exists():
                errors.append(f'{at}: src missing: {f["src"]}')
            if not _inside(Path('/nonexistent-home'), f['dst']):
                errors.append(f'{at}: dst escapes the home: {f["dst"]}')
        dsts = {f['dst'] for f in case.get('files', [])}
        for lock in case.get('locks', []):
            if 'path' in lock:
                if not _inside(Path('/nonexistent-home'), lock['path']):
                    errors.append(f'{at}: lock path escapes the home')
                elif not any(lock['path'] == d or lock['path'].startswith(d.rstrip('/') + '/') for d in dsts):
                    errors.append(f'{at}: lock path names no placed file: {lock["path"]}')
            elif not ('dev' in lock and 'inode' in lock):
                errors.append(f'{at}: lock needs path or dev+inode')
        for field in ('fds', 'fdinfo_locks'):
            for key in case.get(field, {}):
                if not key.isdigit():
                    errors.append(f'{at}: {field} key must be a pid string')
        pids = {p['pid'] for p in case.get('procs', [])}
        for run in case['runs']:
            if run['pid'] not in pids:
                errors.append(f'{at}: run pid {run["pid"]} not in procs')
            exp = run['expect']
            if case['kind'] == 'drift' and exp.get('read', {}).get('todo_status') != 'format_changed':
                errors.append(f'{at}: a drift case must expect format_changed')
            if case['kind'] in STALE_KINDS and exp['locate']['status'] == 'ok':
                errors.append(f'{at}: a stale-pid case must expect a rejection')
        if case['kind'] == 'two_panes_same_cwd' and len(case['runs']) < 2:
            errors.append(f'{at}: two_panes_same_cwd needs two runs')
    return errors


# ---------------------------------------------------------------- fixture home + fake ProcView
def sub_home(value, home: Path):
    if isinstance(value, str):
        return value.replace('{home}', str(home))
    if isinstance(value, list):
        return [sub_home(v, home) for v in value]
    if isinstance(value, dict):
        return {k: sub_home(v, home) for k, v in value.items()}
    return value


def build_home(fixture_dir: Path, files: list[dict], parent: Path) -> Path:
    """Copy fixture files into a private home (0700 dirs, 0600 files) under parent."""
    home = parent / 'home'
    home.mkdir(mode=0o700)
    os.chmod(home, 0o700)
    for item in files:
        if not _inside(fixture_dir, item['src']):
            raise ValueError(f'src escapes the fixture folder: {item["src"]}')
        if not _inside(home, item['dst']):
            raise ValueError(f'dst escapes the home: {item["dst"]}')
        src, dst = fixture_dir / item['src'], home / item['dst']
        if src.is_symlink():
            raise ValueError(f'src is a symlink: {item["src"]}')
        for d in reversed(dst.parents):
            if d.is_relative_to(home) and not d.exists():
                d.mkdir(mode=0o700)
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=False)
            for p in [dst, *dst.rglob('*')]:
                os.chmod(p, 0o700 if p.is_dir() else 0o600)
        else:
            shutil.copyfile(src, dst)
            os.chmod(dst, 0o600)
        if 'mtime' in item:
            os.utime(dst, (item['mtime'], item['mtime']))
    return home


def dev_string(st_dev: int) -> str:
    return f'{os.major(st_dev):02x}:{os.minor(st_dev):02x}'


class FakeProcView:
    """In-memory ProcView (CONTRACT.md) over one case and its temp home."""

    def __init__(self, case: dict, home: Path):
        self.home_dir = home
        self.procs: dict[int, dict] = {}
        for raw in sub_home(case.get('procs', []), home):
            proc = {'ppid': 1, 'owner': '1000', 'birth': str(raw['start_ticks']), 'pgrp': raw['pid'],
                    'tpgid': raw['pid'], 'tty_nr': 34816, **raw}
            self.procs[proc['pid']] = proc
        self.owners = {p['owner'] for p in self.procs.values()} or {'1000'}
        self._fds = {int(k): v for k, v in sub_home(case.get('fds', {}), home).items()}
        self._fdinfo = {int(k): v for k, v in sub_home(case.get('fdinfo_locks', {}), home).items()}
        self._locks = []
        for lock in case.get('locks', []):
            entry = {'pid': lock['pid'], 'kind': lock['kind'], 'mode': lock['mode']}
            if 'path' in lock:
                entry['dev'], entry['inode'] = self.stat_dev_inode(home / lock['path'])
            else:
                entry['dev'], entry['inode'] = lock['dev'], lock['inode']
            self._locks.append(entry)

    def proc(self, pid: int) -> dict:
        return dict(self.procs[pid])

    def locks(self) -> list[dict]:
        return [dict(x) for x in self._locks]

    def fd_targets(self, pid: int) -> list[str]:
        return list(self._fds.get(pid, []))

    def fdinfo_locks(self, pid: int) -> list[dict]:
        return [dict(x) for x in self._fdinfo.get(pid, [])]

    def children_tree(self, pid: int) -> list[dict]:
        out, frontier = [], [pid]
        while frontier:
            parent = frontier.pop(0)
            kids = sorted((p for p in self.procs.values() if p['ppid'] == parent and p['pid'] != parent),
                          key=lambda p: p['pid'])
            out += [dict(k) for k in kids]
            frontier += [k['pid'] for k in kids]
        return out

    def home(self, owner: str) -> Path:
        if owner not in self.owners:
            raise KeyError(owner)  # fail closed, like pwd.getpwuid
        return self.home_dir

    def stat_dev_inode(self, path) -> tuple[str, int]:
        st = os.stat(path, follow_symlinks=False)
        return dev_string(st.st_dev), st.st_ino


# ---------------------------------------------------------------- adapter discovery and loading
def adapter_modules() -> list[str]:
    if not ADAPTERS_DIR.is_dir():
        return []
    return sorted(p.stem for p in ADAPTERS_DIR.glob('*.py') if p.stem not in ('common', '__init__'))


def fixture_folders() -> list[tuple[str, Path]]:
    """(display name, path): tests/adapters/<cli>/ and tests/adapters/acp/<bridge>/."""
    out = []
    for d in sorted(p for p in FIXTURES.iterdir() if p.is_dir()):
        if d.name == 'acp':
            out += [(f'acp/{b.name}', b) for b in sorted(p for p in d.iterdir() if p.is_dir())]
        else:
            out.append((d.name, d))
    return out


def load_cases(folder: Path) -> list[dict] | None:
    path = folder / 'cases.json'
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding='utf-8'))


def case_adapter(display: str, case: dict) -> str:
    return case.get('adapter') or display


def load_adapter(name: str, directory: Path = ADAPTERS_DIR) -> types.ModuleType:
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location(f'tern_todo_adapter_{name}', directory / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def contract_limits(directory: Path = ADAPTERS_DIR):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location('common', directory / 'common.py')
    if spec is None or not (directory / 'common.py').exists():
        raise AssertionError(f'{directory}/common.py is missing; adapters cannot run')
    module = sys.modules.get('common')
    if module is None or getattr(module, '__file__', None) != str(directory / 'common.py'):
        module = importlib.util.module_from_spec(spec)
        sys.modules['common'] = module
        spec.loader.exec_module(module)
    return module.Limits()


# ---------------------------------------------------------------- the contract
def check_locate_shape(tc: unittest.TestCase, loc, home: Path) -> None:
    tc.assertIsInstance(loc, dict)
    tc.assertEqual(set(loc), LOCATE_KEYS, 'locate keys')
    tc.assertIn(loc['status'], LOCATE_STATUSES)
    tc.assertIn(loc['proof'], PROOFS)
    if loc['ref'] is not None:
        tc.assertIsInstance(loc['ref'], str)
        tc.assertLessEqual(len(loc['ref']), MAX_REF)
    tc.assertTrue(loc['cwd'] is None or isinstance(loc['cwd'], str))
    tc.assertIsInstance(loc['files'], dict)
    for key, path in loc['files'].items():
        tc.assertIsInstance(path, str, key)
        tc.assertTrue(os.path.isabs(path), f'files[{key}] not absolute')
        tc.assertTrue(Path(path).is_relative_to(home), f'files[{key}] outside the CLI home')
    if loc['status'] == 'ok':
        tc.assertIsNotNone(loc['ref'], 'ok without a ref')
        tc.assertIn(loc['proof'], ('exact', 'last_seen'), 'ok without proof')
    else:
        tc.assertNotEqual(loc['proof'], 'exact', 'exact proof on a non-ok locate')


def check_read_shape(tc: unittest.TestCase, res) -> None:
    tc.assertIsInstance(res, dict)
    tc.assertEqual(set(res), READ_KEYS, 'read keys')
    tc.assertIn(res['todo_status'], TODO_STATUSES)
    tc.assertIsInstance(res['todos'], list)
    tc.assertLessEqual(len(res['todos']), MAX_TODOS)
    for item in res['todos']:
        tc.assertEqual(set(item), {'text', 'state'})
        tc.assertIsInstance(item['text'], str)
        tc.assertLessEqual(len(item['text']), MAX_TEXT)
        tc.assertIn(item['state'], TODO_STATES)
    if res['todo_status'] == 'ok_empty':
        tc.assertEqual(res['todos'], [])
    if res['todo_status'] in ('none', 'format_changed'):
        tc.assertEqual(res['todos'], [], f'{res["todo_status"]} must carry no items')
    tc.assertIsInstance(res['boundary_seen'], bool)
    tc.assertIsInstance(res['invocations'], list)
    seqs = []
    for inv in res['invocations']:
        tc.assertEqual(set(inv), {'arg', 'source', 'seq'})
        tc.assertIsInstance(inv['arg'], str)
        tc.assertLessEqual(len(inv['arg']), MAX_ARG)
        tc.assertIn(inv['source'], INVOCATION_SOURCES)
        tc.assertIsInstance(inv['seq'], int)
        seqs.append(inv['seq'])
    tc.assertEqual(seqs, sorted(seqs), 'invocations not oldest first')
    tc.assertIsInstance(res['plan_touch'], list)
    for touch in res['plan_touch']:
        tc.assertEqual(set(touch), {'path', 'seq'})
        tc.assertIsInstance(touch['path'], str)
        tc.assertIsInstance(touch['seq'], int)


def run_case(tc: unittest.TestCase, module, fixture_dir: Path, case: dict, limits) -> None:
    """identify -> locate -> read for every run of one case, asserting the contract."""
    tc.assertIsInstance(getattr(module, 'NAME', None), str, 'adapter NAME')
    for fn in ('identify', 'locate', 'read'):
        tc.assertTrue(callable(getattr(module, fn, None)), f'adapter lacks {fn}()')
    with tempfile.TemporaryDirectory(prefix='tern-todo-watch-') as tmp:
        home = build_home(fixture_dir, case.get('files', []), Path(tmp))
        view = FakeProcView(case, home)
        ok_refs = []
        for run in case['runs']:
            exp = sub_home(run['expect'], home)
            proc = view.proc(run['pid'])
            ident = module.identify(dict(proc))
            tc.assertIsInstance(ident, bool, 'identify must return a bool')
            tc.assertEqual(ident, exp.get('identify', True), f'identify pid {run["pid"]}')
            if not ident:
                continue
            loc = module.locate(dict(proc), view, run.get('hint'))
            check_locate_shape(tc, loc, home)
            want = exp['locate']
            tc.assertEqual(loc['status'], want['status'], f'locate.status pid {run["pid"]}')
            for key in ('proof', 'ref', 'cwd'):
                if key in want:
                    tc.assertEqual(loc[key], want[key], f'locate.{key} pid {run["pid"]}')
            if case['kind'] in STALE_KINDS:
                tc.assertNotEqual(loc['status'], 'ok', 'stale pid evidence accepted')
                tc.assertNotEqual(loc['proof'], 'exact', 'stale pid evidence called exact')
            if loc['status'] == 'ok':
                ok_refs.append(loc['ref'])
            if 'read' not in exp:
                continue
            res = module.read(dict(loc), view, limits)
            check_read_shape(tc, res)
            want = exp['read']
            if case['kind'] == 'drift':
                tc.assertEqual(res['todo_status'], 'format_changed', 'drift must be format_changed, never ok_empty')
            tc.assertEqual(res['todo_status'], want['todo_status'], 'read.todo_status')
            if 'todos' in want:
                tc.assertEqual(res['todos'], want['todos'], 'read.todos')
            if 'invocations' in want:
                tc.assertEqual([i['arg'] for i in res['invocations']], want['invocations'], 'invocation args')
            if 'boundary_seen' in want:
                tc.assertEqual(res['boundary_seen'], want['boundary_seen'], 'boundary_seen')
        if case['kind'] == 'two_panes_same_cwd':
            tc.assertEqual(len(ok_refs), len(set(ok_refs)), 'two panes were given the same session')


# ---------------------------------------------------------------- closed reader output invariant
_REF = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$')
_BIRTH = re.compile(r'^linux:[0-9a-f-]{1,64}:[0-9]{1,20}$')
_ACCOUNT = re.compile(r'^[A-Za-z_][A-Za-z0-9_.-]{0,31}$')
_ISO = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$')
SESSION_STATUSES = frozenset({'ok', 'ok_empty', 'format_changed'})  # the only statuses with a read session
EMPTY_TODOS = {'status': 'none', 'items': []}
EMPTY_PLAN = {'status': 'none', 'path': None, 'label': None, 'view': None}


def error_codes() -> frozenset:
    """The fixed error_code vocabulary, read from the real bin/adapters/common.py."""
    contract_limits()
    return frozenset(sys.modules['common'].ERROR_CODES)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def assert_closed_reader_output(stdout_text: str, allowed_texts) -> dict:
    """The whole stdout is one JSON object with only CONTRACT keys, and every string in it
    is an allowed todo text, the plan path, plan view text, a label or a vocabulary word.
    Returns the parsed object. Raises AssertionError otherwise."""
    allowed_texts = set(allowed_texts)
    try:
        obj = json.loads(stdout_text)
    except (TypeError, ValueError) as exc:
        raise AssertionError(f'stdout is not exactly one JSON value ({type(exc).__name__})') from None
    if not isinstance(obj, dict):
        raise AssertionError('stdout is not a JSON object')
    keys = set(obj)
    if not OUTPUT_KEYS <= keys or keys - OUTPUT_KEYS - WATCH_EXTRA_KEYS:
        raise AssertionError(f'keys {sorted(keys)} differ from the closed set')
    if keys & WATCH_KEYS and not WATCH_KEYS <= keys:
        raise AssertionError('watch output carries both agent and board, or neither (reader)')
    status = obj['status']
    if status not in STATUSES:
        raise AssertionError('status outside the vocabulary')
    if 'candidates' in obj and status != 'ambiguous':
        raise AssertionError('candidates only with ambiguous')
    if 'error_code' in obj and status != 'error':
        raise AssertionError('error_code only with error')
    if obj['adapter'] not in ADAPTER_NAMES | {None}:
        raise AssertionError('adapter outside the vocabulary')
    if obj['proof'] not in PROOFS:
        raise AssertionError('proof outside the vocabulary')
    ref = obj['session_ref']
    if ref is not None and (not isinstance(ref, str) or not _REF.match(ref)):
        raise AssertionError('session_ref is not an opaque id')
    at = obj['observed_at']
    if not (isinstance(at, (int, float)) and not isinstance(at, bool)) and not (isinstance(at, str) and _ISO.match(at)):
        raise AssertionError('observed_at is not a timestamp')
    allowed = set(STATUSES | TODO_STATUSES | TODO_STATES | PLAN_STATUSES | VIEW_KINDS | ADAPTER_NAMES)
    allowed |= {p for p in PROOFS if p}
    allowed |= {s for s in PLAN_LABELS if s}
    allowed |= OUTPUT_KEYS | WATCH_EXTRA_KEYS | {'items', 'text', 'state', 'path', 'label', 'view', 'kind', 'pid'}
    if ref is not None:
        allowed.add(ref)
    if isinstance(at, str):
        allowed.add(at)
    todos = obj['todos']
    if not isinstance(todos, dict) or set(todos) != {'status', 'items'}:
        raise AssertionError('todos must be {status, items}')
    if todos['status'] not in TODO_STATUSES:
        raise AssertionError('todos.status outside the vocabulary')
    if not isinstance(todos['items'], list) or len(todos['items']) > MAX_TODOS:
        raise AssertionError('todos.items not a bounded list')
    for item in todos['items']:
        if not isinstance(item, dict) or set(item) != {'text', 'state'}:
            raise AssertionError('todo item must be {text, state}')
        if item['state'] not in TODO_STATES:
            raise AssertionError('todo state outside the vocabulary')
        if not isinstance(item['text'], str) or len(item['text']) > MAX_TEXT or item['text'] not in allowed_texts:
            raise AssertionError('todo text not in the allowed texts')
        allowed.add(item['text'])
    plan = obj['plan']
    if not isinstance(plan, dict) or set(plan) != {'status', 'path', 'label', 'view'}:
        raise AssertionError('plan must be {status, path, label, view}')
    if plan['status'] not in PLAN_STATUSES:
        raise AssertionError('plan.status outside the vocabulary')
    if plan['label'] not in PLAN_LABELS:
        raise AssertionError('plan.label outside the vocabulary')
    if plan['status'] == 'unconfirmed':
        if plan['label'] != 'Requested in the prompt' or plan['view'] is not None or plan['path'] is None:
            raise AssertionError('an unconfirmed plan needs path and its own label, no view')
    elif plan['label'] == 'Requested in the prompt':
        raise AssertionError('that label belongs to an unconfirmed plan only')
    elif plan['status'] != 'ok' and (plan['label'] is not None or plan['view'] is not None):
        raise AssertionError('only an ok plan carries a label and view')
    if plan['status'] == 'ok' and (plan['label'] is None or plan['view'] is None or plan['path'] is None):
        raise AssertionError('an ok plan needs path, label and view')
    if plan['path'] is not None:
        if not isinstance(plan['path'], str):
            raise AssertionError('plan.path not a string')
        allowed.add(plan['path'])
    view = plan['view']
    if view is not None:
        if not isinstance(view, dict) or view.get('kind') not in VIEW_KINDS:
            raise AssertionError('plan.view kind outside the vocabulary')
        allowed |= set(_strings(view))  # plan view text
    if 'candidates' in obj:
        for c in obj['candidates']:
            if not isinstance(c, dict) or set(c) != {'pid', 'adapter'} or c['adapter'] not in ADAPTER_NAMES:
                raise AssertionError('candidate must be {pid, adapter}')
            if not isinstance(c['pid'], int) or isinstance(c['pid'], bool):
                raise AssertionError('candidate pid not an int')
    if status not in SESSION_STATUSES and (todos != EMPTY_TODOS or plan != EMPTY_PLAN):
        raise AssertionError('a status without a read session carries todos none and plan none only')
    if status == 'error' and obj.get('error_code') not in error_codes():
        raise AssertionError('error_code is not a fixed code')
    if 'error_code' in obj:
        allowed.add(obj['error_code'])
    agent = obj.get('agent')
    if agent is not None:
        if not isinstance(agent, dict) or set(agent) != {'pid', 'birth', 'owner'}:
            raise AssertionError('agent must be {pid, birth, owner}')
        if not isinstance(agent['pid'], int) or isinstance(agent['pid'], bool) or agent['pid'] <= 0:
            raise AssertionError('agent.pid not a positive int')
        if not isinstance(agent['birth'], str) or not _BIRTH.match(agent['birth']):
            raise AssertionError('agent.birth not a process birth')
        if agent['owner'] is not None and (not isinstance(agent['owner'], str) or not _ACCOUNT.match(agent['owner'])):
            raise AssertionError('agent.owner not an account name')
        allowed |= {'birth', 'owner', agent['birth'], agent['owner']} - {None}  # an account name and a birth are allowed
    if status in ('ambiguous', 'not_supported_os') and agent is not None:
        raise AssertionError('no agent for ambiguous or not_supported_os')
    board = obj.get('board')
    if board is not None:
        if not isinstance(board, dict) or set(board) != {'path', 'lanes', 'partial'}:
            raise AssertionError('board must be {path, lanes, partial}')
        if not isinstance(board['path'], str) or not board['path'].endswith('/TODO.md') \
                or not isinstance(board['partial'], bool) or not isinstance(board['lanes'], list) \
                or len(board['lanes']) > 50:
            raise AssertionError('board shape')
        allowed |= {board['path'], 'lanes', 'partial', 'title', 'count'}
        for lane in board['lanes']:
            if not isinstance(lane, dict) or set(lane) != {'title', 'count'} or not isinstance(lane['count'], int) \
                    or lane['count'] < 0 or (lane['title'] is not None and not isinstance(lane['title'], str)):
                raise AssertionError('board lane shape')
            if lane['title'] is not None:
                allowed.add(lane['title'])  # lane titles are the board's own headings
    for s in _strings(obj):
        if CANARY_MARK in s:
            raise AssertionError('a canary reached the output')
        if s not in allowed:
            raise AssertionError('a string outside the allowed set reached the output')
    if redact_gate.scan_text(stdout_text):
        raise AssertionError('the redaction gate trips on the output')
    return obj


# ---------------------------------------------------------------- generated per-folder / per-module tests
class AdapterRegistrationTest(unittest.TestCase):
    def test_every_adapter_name_the_watcher_lists_imports(self):
        sys.path.insert(0, str(ADAPTERS_DIR.parent))
        import watch
        self.assertEqual(frozenset(watch.ADAPTER_NAMES), ADAPTER_NAMES)
        for name in watch.ADAPTER_NAMES:
            with self.subTest(adapter=name):
                self.assertIn(name, adapter_modules(), f'adapter module {name}.py is absent')
                self.assertEqual(load_adapter(name).NAME, name)


class AdapterContractTest(unittest.TestCase):
    """One test per fixture folder and one nonzero gate per adapter module (generated)."""


def _cases_by_adapter() -> dict[str, list[tuple[str, Path, dict]]]:
    out: dict[str, list] = {}
    for display, folder in fixture_folders():
        for case in load_cases(folder) or []:
            out.setdefault(case_adapter(display, case), []).append((display, folder, case))
    return out


def _slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')


def _make_folder_test(display: str, folder: Path):
    def test(self):
        cases = load_cases(folder)
        modules = set(adapter_modules())
        names = {case_adapter(display, c) for c in cases or []} or {display}
        present = sorted(names & modules)
        if cases is None:
            if display in modules:
                self.fail(f'{display}: adapter module exists but its fixture folder has no cases.json')
            self.skipTest(f'{display}: no adapter module and no cases.json yet (CP3)')
        errors = manifest_errors(cases, folder, acp=display.startswith('acp/'))
        self.assertEqual(errors, [], f'{display}/cases.json')
        if not present:
            self.skipTest(f'{display}: no adapter module yet for {sorted(names)} (CP3)')
        limits = contract_limits()
        for case in cases:
            name = case_adapter(display, case)
            if name not in modules:
                continue
            module = load_adapter(name)
            with self.subTest(fixture=display, case=case['name'], kind=case['kind']):
                run_case(self, module, folder, case, limits)
    test.__doc__ = f'contract cases in tests/adapters/{display}/'
    return test


def _make_module_gate(name: str):
    def test(self):
        found = _cases_by_adapter().get(name, [])
        self.assertGreater(len(found), 0, f'adapter {name}.py has zero contract cases (nonzero gate)')
        kinds = {c['kind'] for _, _, c in found}
        self.assertIn('positive', kinds, f'adapter {name}.py has no positive case')
    test.__doc__ = f'nonzero gate for bin/adapters/{name}.py'
    return test


for _display, _folder in fixture_folders():
    setattr(AdapterContractTest, f'test_fixture_{_slug(_display)}', _make_folder_test(_display, _folder))
for _name in adapter_modules():
    setattr(AdapterContractTest, f'test_nonzero_gate_{_name}', _make_module_gate(_name))


# ---------------------------------------------------------------- harness self-tests (negative controls)
SYNTHETIC_ADAPTER = '''
import json, os
NAME = 'fakecli'
BAD = {bad!r}

def identify(proc):
    return proc['comm'] == 'fakecli'

def locate(proc, view, hint):
    home = view.home(proc['owner'])
    rec_path = os.path.join(str(home), '.fake', 'sessions', '%d.json' % proc['pid'])
    try:
        with open(rec_path) as fh:
            rec = json.load(fh)
    except FileNotFoundError:
        return {{'status': 'session_unknown', 'ref': None, 'proof': None, 'cwd': None, 'files': {{}}}}
    if rec['procStart'] != proc['start_ticks'] and BAD != 'accept_stale':
        return {{'status': 'session_unknown', 'ref': None, 'proof': None, 'cwd': None, 'files': {{}}}}
    todo = os.path.join(str(home), '.fake', 'todos', rec['sessionId'] + '.json')
    return {{'status': 'ok', 'ref': rec['sessionId'], 'proof': 'exact', 'cwd': rec['cwd'], 'files': {{'todo': todo}}}}

def read(session, view, limits):
    out = {{'todo_status': 'ok', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}}
    with open(session['files']['todo']) as fh:
        data = json.load(fh)
    if 'items' not in data:
        if BAD == 'drift_empty':
            out['todo_status'] = 'ok_empty'
            return out
        out['todo_status'] = 'format_changed'
        return out
    states = {{'todo': 'pending', 'doing': 'active', 'done': 'done'}}
    for item in data['items']:
        state = 'wip' if BAD == 'bad_state' else states[item['s']]
        out['todos'].append({{'text': item['t'], 'state': state}})
    if not out['todos']:
        out['todo_status'] = 'ok_empty'
    for i, arg in enumerate(data.get('invoked', [])):
        out['invocations'].append({{'arg': arg, 'source': 'user_command', 'seq': i}})
    return out
'''

SYNTHETIC_FILES = {
    'sess-100.json': {'sessionId': 'sess-a', 'cwd': '/work', 'procStart': 500},
    'sess-200.json': {'sessionId': 'sess-b', 'cwd': '/work', 'procStart': 700},
    'todos-a.json': {'items': [{'t': 'write tests', 's': 'doing'}, {'t': 'ship', 's': 'todo'}],
                     'invoked': ['plans/x.md', 'plans/y.md']},
    'todos-b.json': {'items': []},
    'todos-drift.json': {'entries': [{'t': 'renamed field', 's': 'todo'}]},
}


def _proc(pid, start):
    return {'pid': pid, 'comm': 'fakecli', 'argv': ['fakecli'], 'start_ticks': start}


def synthetic_cases() -> list[dict]:
    positive_read = {'todo_status': 'ok', 'todos': [{'text': 'write tests', 'state': 'active'},
                                                    {'text': 'ship', 'state': 'pending'}],
                     'invocations': ['plans/x.md', 'plans/y.md'], 'boundary_seen': False}
    return [
        {'name': 'positive', 'kind': 'positive',
         'files': [{'src': 'sess-100.json', 'dst': '.fake/sessions/100.json'},
                   {'src': 'todos-a.json', 'dst': '.fake/todos/sess-a.json'}],
         'procs': [_proc(100, 500)],
         'runs': [{'pid': 100, 'expect': {'locate': {'status': 'ok', 'proof': 'exact', 'ref': 'sess-a', 'cwd': '/work'},
                                          'read': positive_read}}]},
        {'name': 'drift', 'kind': 'drift',
         'files': [{'src': 'sess-100.json', 'dst': '.fake/sessions/100.json'},
                   {'src': 'todos-drift.json', 'dst': '.fake/todos/sess-a.json'}],
         'procs': [_proc(100, 500)],
         'runs': [{'pid': 100, 'expect': {'locate': {'status': 'ok'}, 'read': {'todo_status': 'format_changed'}}}]},
        {'name': 'cold', 'kind': 'cold_start',
         'files': [{'src': 'sess-200.json', 'dst': '.fake/sessions/200.json'},
                   {'src': 'todos-b.json', 'dst': '.fake/todos/sess-b.json'}],
         'procs': [_proc(200, 700)],
         'runs': [{'pid': 200, 'expect': {'locate': {'status': 'ok'}, 'read': {'todo_status': 'ok_empty', 'todos': []}}}]},
        {'name': 'dead', 'kind': 'stale_pid_dead',
         'files': [{'src': 'sess-100.json', 'dst': '.fake/sessions/100.json'}],
         'procs': [_proc(300, 900)],
         'runs': [{'pid': 300, 'expect': {'locate': {'status': 'session_unknown', 'proof': None}}}]},
        {'name': 'reused', 'kind': 'stale_pid_reused',
         'files': [{'src': 'sess-100.json', 'dst': '.fake/sessions/100.json'},
                   {'src': 'todos-a.json', 'dst': '.fake/todos/sess-a.json'}],
         'procs': [_proc(100, 501)],
         'runs': [{'pid': 100, 'expect': {'locate': {'status': 'session_unknown'}}}]},
        {'name': 'two-panes', 'kind': 'two_panes_same_cwd',
         'files': [{'src': 'sess-100.json', 'dst': '.fake/sessions/100.json'},
                   {'src': 'sess-200.json', 'dst': '.fake/sessions/200.json'},
                   {'src': 'todos-a.json', 'dst': '.fake/todos/sess-a.json'},
                   {'src': 'todos-b.json', 'dst': '.fake/todos/sess-b.json'}],
         'procs': [_proc(100, 500), _proc(200, 700), {'pid': 50, 'comm': 'bash', 'argv': ['bash'], 'start_ticks': 1}],
         'runs': [{'pid': 100, 'expect': {'locate': {'status': 'ok', 'ref': 'sess-a'}}},
                  {'pid': 200, 'expect': {'locate': {'status': 'ok', 'ref': 'sess-b'}}},
                  {'pid': 50, 'expect': {'identify': False, 'locate': {'status': 'session_unknown'}}}]},
    ]


class HarnessSelfTest(unittest.TestCase):
    """The harness must have teeth: it passes a correct adapter and fails broken ones."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='tern-todo-harness-')
        self.tmp = Path(self._tmp.name)
        self.fixture = self.tmp / 'fixture'
        self.fixture.mkdir()
        for name, data in SYNTHETIC_FILES.items():
            (self.fixture / name).write_text(json.dumps(data))
        self.limits = types.SimpleNamespace(tail_bytes=2 * 1024 * 1024, max_bytes=32 * 1024 * 1024,
                                            max_todos=100, max_text=240)

    def tearDown(self):
        self._tmp.cleanup()

    def adapter(self, bad=None):
        d = self.tmp / f'mod_{bad or "good"}'
        d.mkdir()
        (d / 'fakecli.py').write_text(SYNTHETIC_ADAPTER.format(bad=bad))
        return load_adapter('fakecli', d)

    def test_schema_is_parsed_from_the_docstring(self):
        self.assertEqual(SCHEMA['type'], 'array')
        kinds = SCHEMA['items']['properties']['kind']['enum']
        self.assertEqual(len(kinds), 8)

    def test_synthetic_manifest_is_valid(self):
        self.assertEqual(manifest_errors(synthetic_cases(), self.fixture), [])

    def test_manifest_rejections(self):
        base = synthetic_cases()
        bad = {
            'unknown key': lambda c: c[0].update(extra=1),
            'bad kind': lambda c: c[0].update(kind='happy'),
            'src escapes': lambda c: c[0]['files'].append({'src': '../x', 'dst': 'a'}),
            'absolute dst': lambda c: c[0]['files'].append({'src': 'todos-a.json', 'dst': '/etc/x'}),
            'missing src': lambda c: c[0]['files'].append({'src': 'nope.json', 'dst': 'a'}),
            'drift not format_changed': lambda c: c[1]['runs'][0]['expect']['read'].update(todo_status='ok_empty'),
            'stale expects ok': lambda c: c[3]['runs'][0]['expect']['locate'].update(status='ok'),
            'two panes one run': lambda c: c[5]['runs'].__delitem__(slice(1, None)),
            'run pid not in procs': lambda c: c[0]['runs'][0].update(pid=999),
            'duplicate name': lambda c: c[1].update(name='positive'),
            'bad todo state': lambda c: c[0]['runs'][0]['expect']['read']['todos'][0].update(state='wip'),
            'empty manifest': lambda c: c.clear(),
            'lock without target': lambda c: c[0].update(locks=[{'pid': 100, 'kind': 'FLOCK', 'mode': 'WRITE'}]),
        }
        for label, mutate in bad.items():
            with self.subTest(label):
                cases = json.loads(json.dumps(base))
                mutate(cases)
                self.assertNotEqual(manifest_errors(cases, self.fixture), [], label)
        acp = json.loads(json.dumps(base))
        self.assertTrue(any('adapter' in e for e in manifest_errors(acp, self.fixture, acp=True)))

    def test_good_adapter_passes_every_kind(self):
        module = self.adapter()
        for case in synthetic_cases():
            with self.subTest(case['name']):
                run_case(self, module, self.fixture, case, self.limits)

    def _expect_failure(self, bad, case_name):
        module = self.adapter(bad)
        case = next(c for c in synthetic_cases() if c['name'] == case_name)
        with self.assertRaises(AssertionError):
            run_case(self, module, self.fixture, case, self.limits)

    def test_drift_reported_as_ok_empty_fails(self):
        self._expect_failure('drift_empty', 'drift')

    def test_stale_pid_accepted_fails(self):
        self._expect_failure('accept_stale', 'reused')

    def test_state_outside_vocabulary_fails(self):
        self._expect_failure('bad_state', 'positive')

    def test_wrong_expected_todos_fail(self):
        module = self.adapter()
        case = synthetic_cases()[0]
        case['runs'][0]['expect']['read']['todos'][0]['text'] = 'something else'
        with self.assertRaises(AssertionError):
            run_case(self, module, self.fixture, case, self.limits)

    def test_build_home_is_private_and_contained(self):
        files = [{'src': 'todos-a.json', 'dst': '.fake/todos/a.json', 'mtime': 1000000000}]
        home = build_home(self.fixture, files, self.tmp)
        self.assertEqual(stat.S_IMODE(home.stat().st_mode), 0o700)
        placed = home / '.fake/todos/a.json'
        self.assertEqual(stat.S_IMODE(placed.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((home / '.fake').stat().st_mode), 0o700)
        self.assertEqual(int(placed.stat().st_mtime), 1000000000)
        for item in ({'src': '../etc', 'dst': 'x'}, {'src': 'todos-a.json', 'dst': '../x'},
                     {'src': '/etc/hostname', 'dst': 'x'}):
            other = self.tmp / f'h{len(list(self.tmp.iterdir()))}'
            other.mkdir()
            with self.assertRaises(ValueError):
                build_home(self.fixture, [item], other)

    def test_fake_proc_view(self):
        case = {
            'files': [{'src': 'sess-100.json', 'dst': '.fake/presence/a.lock'}],
            'procs': [{'pid': 10, 'comm': 'bash', 'argv': ['bash'], 'start_ticks': 1, 'ppid': 1},
                      {'pid': 11, 'comm': 'sudo', 'argv': ['sudo'], 'start_ticks': 2, 'ppid': 10},
                      {'pid': 12, 'comm': 'fakecli', 'argv': ['fakecli', '{home}/x'], 'start_ticks': 3,
                       'ppid': 11, 'owner': '1001'},
                      {'pid': 13, 'comm': 'fakecli', 'argv': ['fakecli'], 'start_ticks': 4, 'ppid': 12}],
            'locks': [{'pid': 12, 'kind': 'FLOCK', 'mode': 'WRITE', 'path': '.fake/presence/a.lock'},
                      {'pid': 99, 'kind': 'POSIX', 'mode': 'READ', 'dev': 'fc:00', 'inode': 5}],
            'fds': {'12': ['{home}/.fake/presence/a.lock', 'pipe:[1]']},
            'fdinfo_locks': {'12': [{'fd': 3, 'target': '{home}/.fake/presence/a.lock'}]},
        }
        home = build_home(self.fixture, case['files'], self.tmp)
        view = FakeProcView(case, home)
        self.assertEqual([p['pid'] for p in view.children_tree(10)], [11, 12, 13])
        self.assertEqual(view.children_tree(13), [])
        self.assertEqual(view.proc(12)['argv'][1], f'{home}/x')
        self.assertEqual(view.proc(11)['owner'], '1000')
        self.assertEqual(view.proc(11)['tpgid'], 11)
        dev, ino = view.stat_dev_inode(home / '.fake/presence/a.lock')
        self.assertRegex(dev, r'^[0-9a-f]{2,}:[0-9a-f]{2,}$')
        self.assertEqual(view.locks()[0], {'pid': 12, 'kind': 'FLOCK', 'mode': 'WRITE', 'dev': dev, 'inode': ino})
        self.assertEqual(view.locks()[1]['inode'], 5)
        self.assertEqual(view.fd_targets(12)[0], f'{home}/.fake/presence/a.lock')
        self.assertEqual(view.fd_targets(13), [])
        self.assertEqual(view.fdinfo_locks(12), [{'fd': 3, 'target': f'{home}/.fake/presence/a.lock'}])
        self.assertEqual(view.home('1001'), home)
        with self.assertRaises(KeyError):
            view.home('0')

    def test_all_fixture_manifests_valid(self):
        checked = 0
        for display, folder in fixture_folders():
            cases = load_cases(folder)
            if cases is None:
                continue
            with self.subTest(display):
                self.assertEqual(manifest_errors(cases, folder, acp=display.startswith('acp/')), [])
                checked += 1
        print(f'\n  cases.json manifests validated: {checked}', file=sys.stderr)

    def _run_generated(self, test_fn) -> unittest.TestResult:
        holder = type('Generated', (unittest.TestCase,), {'test_it': test_fn})
        result = unittest.TestResult()
        holder('test_it').run(result)
        return result

    def test_nonzero_gate_fails_an_adapter_with_zero_cases(self):
        result = self._run_generated(_make_module_gate('nosuchcli'))
        self.assertEqual(len(result.failures), 1)
        self.assertIn('zero contract cases', result.failures[0][1])

    def test_folder_without_cases_fails_once_its_module_exists(self):
        folder = dict(fixture_folders())['claude']
        if load_cases(folder) is not None:
            self.skipTest('claude has cases.json now')
        with unittest.mock.patch(f'{__name__}.adapter_modules', return_value=['claude']):
            result = self._run_generated(_make_folder_test('claude', folder))
        self.assertEqual(len(result.failures), 1)
        self.assertIn('no cases.json', result.failures[0][1])
        result = self._run_generated(_make_folder_test('claude', folder))
        self.assertEqual((len(result.failures), len(result.skipped)), (0, 1)) if 'claude' not in adapter_modules() else None

    def test_fixture_folders_found(self):
        names = [d for d, _ in fixture_folders()]
        for cli in ('claude', 'codex', 'kimi', 'grok', 'agy', 'muse', 'omp', 'opencode'):
            self.assertIn(cli, names)
        self.assertTrue(any(n.startswith('acp/') for n in names))

    def test_common_vocabulary_matches_contract(self):
        if not (ADAPTERS_DIR / 'common.py').exists():
            self.skipTest('bin/adapters/common.py not built yet (CP2 sibling)')
        contract_limits()
        common = sys.modules['common']
        self.assertEqual(set(common.OUTPUT_KEYS), OUTPUT_KEYS)
        self.assertEqual(set(common.STATUSES), STATUSES)
        limits = common.Limits()
        self.assertEqual((limits.tail_bytes, limits.max_bytes, limits.max_todos, limits.max_text),
                         (2 * 1024 * 1024, 32 * 1024 * 1024, 100, 240))


def good_output(**over) -> dict:
    obj = {'status': 'ok', 'adapter': 'claude', 'session_ref': '0d9a8b38-ec03-4165-babc-af4d74e60760',
           'proof': 'exact', 'todos': {'status': 'ok', 'items': [{'text': 'write tests', 'state': 'active'}]},
           'plan': {'status': 'ok', 'path': '/opt/glitch/plans/x.md', 'label': 'Executing',
                    'view': {'kind': 'outline', 'title': 'Feature: X', 'checkpoints': ['CP1 one']}},
           'observed_at': '2026-12-04T10:00:00Z'}
    obj.update(over)
    return obj


class ClosedOutputTest(unittest.TestCase):

    def check(self, obj, allowed=('write tests',)):
        return assert_closed_reader_output(json.dumps(obj), allowed)

    def test_valid_output_passes(self):
        self.check(good_output())
        self.check(good_output(status='ambiguous', candidates=[{'pid': 5, 'adapter': 'kimi'}, {'pid': 6, 'adapter': 'claude'}],
                               todos=dict(EMPTY_TODOS), plan=dict(EMPTY_PLAN), adapter=None, session_ref=None, proof=None))
        for code in error_codes():
            self.check(good_output(status='error', error_code=code, todos=dict(EMPTY_TODOS), plan=dict(EMPTY_PLAN)))

    def test_rejections(self):
        canary = CANARY_MARK + 'argv1'
        cases = {
            'extra key': good_output(stderr='x'),
            'missing key': {k: v for k, v in good_output().items() if k != 'observed_at'},
            'bad status': good_output(status='fine'),
            'transcript text as todo': good_output(todos={'status': 'ok', 'items': [{'text': 'user said hi', 'state': 'done'}]}),
            'bad state': good_output(todos={'status': 'ok', 'items': [{'text': 'write tests', 'state': 'wip'}]}),
            'canary in ref': good_output(session_ref=canary),
            'canary in label': good_output(plan={'status': 'ok', 'path': None, 'label': canary, 'view': None}),
            'candidates without ambiguous': good_output(candidates=[]),
            'error_code with text': good_output(status='error', error_code='Traceback: boom',
                                                todos=dict(EMPTY_TODOS), plan=dict(EMPTY_PLAN)),
            'error_code outside the list': good_output(status='error', error_code='boom',
                                                       todos=dict(EMPTY_TODOS), plan=dict(EMPTY_PLAN)),
            'error without error_code': good_output(status='error', todos=dict(EMPTY_TODOS), plan=dict(EMPTY_PLAN)),
            'null todos': good_output(status='no_agent', todos=None, plan=dict(EMPTY_PLAN)),
            'null plan': good_output(status='no_agent', todos=dict(EMPTY_TODOS), plan=None),
            'no session yet a plan': good_output(status='session_unknown', todos=dict(EMPTY_TODOS)),
            'non-ok plan with view': good_output(plan={'status': 'unresolved', 'path': None, 'label': None,
                                                       'view': {'kind': 'outline'}}),
            'free text in todos': good_output(todos={'status': 'ok', 'items': [], 'note': 'x'}),
            'bad view kind': good_output(plan={'status': 'ok', 'path': 'p', 'label': None, 'view': {'kind': 'raw'}}),
        }
        for label, obj in cases.items():
            with self.subTest(label):
                with self.assertRaises(AssertionError):
                    self.check(obj)

    def test_an_unconfirmed_plan_is_valid_only_in_its_own_shape(self):
        good = {'status': 'unconfirmed', 'path': 'plans/x.md', 'label': 'Requested in the prompt', 'view': None}
        self.check(good_output(plan=good))
        for label, plan in {'no path': {**good, 'path': None}, 'wrong label': {**good, 'label': 'Executing'},
                            'a view': {**good, 'view': {'kind': 'outline'}}}.items():
            with self.subTest(label), self.assertRaises(AssertionError):
                self.check(good_output(plan=plan))
        sys.path.insert(0, str(ADAPTERS_DIR))
        import common
        obj = good_output(plan=good)
        self.assertEqual(common.validate_output(json.loads(json.dumps(obj)))['plan'], good)
        for plan in ({**good, 'path': None}, {**good, 'label': 'Executing'}, {**good, 'view': {'kind': 'outline'}}):
            with self.assertRaises(ValueError):
                common.validate_output(good_output(plan=plan))

    def test_not_one_json_object(self):
        for text in ('', 'hello', json.dumps(good_output()) + '\nmore', '[1]', json.dumps(good_output()) + '{}'):
            with self.subTest(text[:20]):
                with self.assertRaises(AssertionError):
                    assert_closed_reader_output(text, ['write tests'])


class RedactGateTest(unittest.TestCase):
    """Token-shaped fakes are built from parts at runtime."""

    def rules(self, text):
        return {h.rule for h in redact_gate.scan_text(text)}

    def test_canary_caught(self):
        self.assertEqual(self.rules('argv: ' + CANARY_MARK + '7f3a'), {'canary'})
        self.assertIn('canary', self.rules('{"text":"' + CANARY_MARK + '"}'))

    def test_each_secret_shape_caught(self):
        alnum = 'Ab3' * 10
        shapes = {
            'email': 'pro' + 'be' + '@' + 'example' + '.org',
            'google_auth_url': 'https://' + 'accounts.' + 'google.com/o/oauth2/auth',
            'openai_style_key': 's' + 'k-' + 'proj-' + alnum,
            'github_token': 'gh' + 'p_' + alnum,
            'github_pat': 'github' + '_pat_' + alnum,
            'slack_token': 'xo' + 'xb-' + '1234-' + alnum,
            'aws_key_id': 'AK' + 'IA' + 'ABCDEFGHIJKLMNOP',
            'bearer': 'Authorization: ' + 'Bea' + 'rer ' + alnum,
            'jwt': 'ey' + 'J' + alnum + '.ey' + 'J' + alnum + '.' + alnum,
            'private_key': '-' * 5 + 'BEGIN ' + 'OPENSSH ' + 'PRIVATE' + ' KEY' + '-' * 5,
            'home_path': '/home/' + 'someone' + '/.claude',
            'secret_field': '{"access' + '_token":"' + alnum + '"}',
        }
        for rule, text in shapes.items():
            with self.subTest(rule):
                self.assertIn(rule, self.rules(text))

    def test_allowed_shapes_pass(self):
        clean = [
            '{"input_tokens":1200,"output_tokens":30,"cached_input_tokens":0,"reasoning_output_tokens":5}',
            '{"usage":{"cache_read_input_tokens":"12","total_tokens":"40"}}',
            '{"version":1,"tok' + 'en":"1633055:4c45bdb6-d862-4f18-b3ae-65f98ce2a00b","pid":1633055,'
            '"clientIdentity":"kimi_code_cli"}',
            '/home/probeuser/.kimi-code/sessions', '/home/claudekk/.claude/sessions/1.json',
            '%2Fhome%2Fagykk%2Fwork', 'task-list and ask-me are words', '{"workflow_authoring_profile":"x"}',
            '@types/node', 'pkg@1.2.3',
        ]
        for text in clean:
            with self.subTest(text[:30]):
                self.assertEqual(redact_gate.scan_text(text), [])

    def test_kimi_token_rule_is_narrow(self):
        alnum = 'Ab3' * 10
        self.assertIn('secret_field', self.rules('{"tok' + 'en":"' + alnum + '","clientIdentity":"kimi_code_cli"}'))
        self.assertIn('secret_field', self.rules('{"tok' + 'en":"1:4c45bdb6-d862-4f18-b3ae-65f98ce2a00b"}'))

    def test_encoded_home_and_escaped_json(self):
        self.assertIn('home_path', self.rules('%2Fhome%2F' + 'someone' + '%2Fx'))
        self.assertIn('secret_field', self.rules('{"record_json":"{\\"api' + '_key\\":\\"' + 'Ab3' * 8 + '\\"}"}'))

    def test_cli_prints_location_never_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret = CANARY_MARK + 'hidden-value'
            dirty = Path(tmp) / 'dirty.jsonl'
            dirty.write_text('clean line\n{"text":"' + secret + '"}\n')
            clean = Path(tmp) / 'clean.txt'
            clean.write_text('nothing here\n')
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                rc = redact_gate.main([str(dirty)])
            self.assertEqual(rc, 1)
            self.assertIn('dirty.jsonl:2:canary', out.getvalue())
            self.assertNotIn('hidden-value', out.getvalue())
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(redact_gate.main([str(clean)]), 0)
                self.assertEqual(redact_gate.main([str(Path(tmp) / 'missing')]), 2)

    def test_gate_and_harness_sources_pass_their_own_gate(self):
        for path in (TESTS / 'redact_gate.py', Path(__file__)):
            with self.subTest(path.name):
                self.assertEqual(redact_gate.scan_text(path.read_text(encoding='utf-8')), [])

    def test_fixture_tree_passes_gate(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            rc = redact_gate.main([str(FIXTURES)])
        self.assertEqual(rc, 0, 'redaction gate hits in tests/adapters:\n' + out.getvalue())


class WatchKeysTest(unittest.TestCase):
    """common.validate_output: watch.py's agent and board keys (CP4c) and the reader's output without them."""

    def setUp(self):
        if str(ADAPTERS_DIR) not in sys.path:
            sys.path.insert(0, str(ADAPTERS_DIR))
        import common
        self.common = common
        self.base = {'status': 'ok', 'adapter': 'claude', 'session_ref': 'S1', 'proof': 'exact',
                     'todos': {'status': 'none', 'items': []},
                     'plan': {'status': 'none', 'path': None, 'label': None, 'view': None},
                     'observed_at': '2026-12-04T00:00:00Z'}

    def watch_out(self, **extra):
        obj = dict(self.base, agent={'pid': 5, 'birth': 'linux:0abc-1:42', 'owner': 'claudekk'},
                   board={'path': '/w/TODO.md', 'lanes': [{'title': 'Doing', 'count': 2}, {'title': None, 'count': 0}],
                          'partial': False})
        obj.update(extra)
        return obj

    def test_reader_output_never_carries_watch_keys(self):
        self.common.validate_output(dict(self.base))
        with self.assertRaises(ValueError):
            self.common.validate_output(self.watch_out())
        with self.assertRaises(ValueError):
            self.common.validate_output(dict(self.base), watch=True)  # watch output needs both keys

    def test_watch_output_shapes(self):
        ok = self.watch_out()
        self.assertIs(self.common.validate_output(ok, watch=True), ok)
        assert_closed_reader_output(json.dumps(ok), [])
        self.common.validate_output(self.watch_out(agent=None, board=None), watch=True)
        self.common.validate_output(self.watch_out(agent={'pid': 5, 'birth': 'linux:0abc-1:42', 'owner': None}), watch=True)
        bad = [{'agent': {'pid': 5, 'birth': 'linux:0abc-1:42'}},
               {'agent': {'pid': 0, 'birth': 'linux:0abc-1:42', 'owner': 'a'}},
               {'agent': {'pid': 5, 'birth': '42', 'owner': 'a'}},
               {'agent': {'pid': 5, 'birth': 'linux:0abc-1:42', 'owner': 'a b'}},
               {'agent': {'pid': 5, 'birth': 'linux:0abc-1:42', 'owner': 1000}},
               {'board': {'path': 'TODO.md', 'lanes': [], 'partial': False}},
               {'board': {'path': '/w/TODO.md', 'lanes': [], 'partial': 'no'}},
               {'board': {'path': '/w/TODO.md', 'lanes': [{'title': 'x', 'count': -1}], 'partial': False}},
               {'board': {'path': '/w/TODO.md', 'lanes': [{'title': 'x' * 121, 'count': 1}], 'partial': False}},
               {'board': {'path': '/w/TODO.md', 'lanes': [{'title': 'x', 'count': 1}] * 51, 'partial': True}},
               {'board': {'path': '/w/TODO.md', 'lanes': [], 'partial': False, 'text': 'card body'}}]
        for extra in bad:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.common.validate_output(self.watch_out(**extra), watch=True)


if __name__ == '__main__':
    unittest.main()
