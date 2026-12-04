#!/usr/bin/env python3
"""Redaction gate for TODO probe fixtures, logs and screenshots-as-text (SKILLS-360).

Usage: python3 tests/redact_gate.py [paths...]   (default: tests/adapters)

Scans every file under the given paths (and each file's own relative path).
On any hit it prints `file:line:rule` (never the matched value) and exits 1.
Exit 0 means no hits. Exit 2 means a path could not be read.

Importable: `scan_text(text) -> list[Hit]` with Hit = (line, rule).

The patterns are assembled from parts so this file never contains a
token-shaped string itself and does not trip push scanners.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATHS = [ROOT / 'tests' / 'adapters']

HOME_ALLOWLIST = frozenset({
    'probeuser',
    'claudekk', 'claudebwai', 'codexkk', 'codexbwai', 'kimibwai', 'grokbwai',
    'agybwai', 'agykk', 'musekk', 'ompkk',
})

# Token COUNT field names: numeric usage counters, never credentials.
COUNT_FIELD = re.compile(r'^[A-Za-z_]*(?:_tokens|Tokens|_token_count|TokenCount)$')
COUNT_FIELD_NAMES = frozenset({
    'input_tokens', 'output_tokens', 'total_tokens', 'cached_input_tokens',
    'cache_read_input_tokens', 'cache_creation_input_tokens', 'reasoning_output_tokens',
    'reasoning_tokens', 'max_tokens', 'max_output_tokens', 'prompt_tokens',
    'completion_tokens', 'context_tokens', 'tokens', 'token_count', 'tokenCount',
    'inputTokens', 'outputTokens', 'totalTokens', 'cachedInputTokens', 'maxTokens',
})

_D = '-' * 5
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ('email', re.compile(r'[A-Za-z0-9._%+-]+' + '@' + r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b')),
    ('google_auth_url', re.compile(
        r'(?i)\b(?:https?:)?//(?:accounts|myaccount)\.google\.com\b'
        r'|\boauth2\.googleapis\.com\b|\bwww\.googleapis\.com/auth\b|\bgoogleusercontent\.com\b')),
    ('openai_style_key', re.compile(r'(?<![A-Za-z0-9])' + 's' + 'k-' + r'[A-Za-z0-9_-]{16,}')),
    ('github_token', re.compile(r'(?<![A-Za-z0-9])' + 'gh' + 'p_' + r'[A-Za-z0-9]{20,}')),
    ('github_pat', re.compile(r'(?<![A-Za-z0-9])' + 'github' + '_pat_' + r'[A-Za-z0-9_]{20,}')),
    ('slack_token', re.compile(r'(?<![A-Za-z0-9])' + 'xo' + r'x[bp]-' + r'[A-Za-z0-9-]{10,}')),
    ('aws_key_id', re.compile(r'(?<![A-Z0-9])' + 'AK' + 'IA' + r'[0-9A-Z]{16}(?![0-9A-Z])')),
    ('bearer', re.compile(r'\b' + 'Bea' + 'rer' + r' +[A-Za-z0-9._~+/=-]')),
    ('jwt', re.compile(r'\b' + 'ey' + r'J[A-Za-z0-9_-]{5,}\.' + 'ey' + r'J[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*')),
    ('private_key', re.compile(_D + 'BEGIN' + r' [A-Z0-9 ]*' + 'PRIVATE' + ' KEY' + _D)),
    ('canary', re.compile('TODO' + '-CANARY-' + r'\S*')),
]
_HOME = re.compile(r'(?:/|%2[Ff]|\\/)home(?:/|%2[Ff]|\\/)([A-Za-z0-9_][A-Za-z0-9_.-]*)')
# A JSON string field whose name says secret (judged by name segments).
_STRING_FIELD = re.compile(r'(?="([A-Za-z0-9_.-]+)"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)")')
_SECRET_SEGMENTS = frozenset({
    'token', 'secret', 'password', 'passwd', 'apikey', 'credential', 'credentials',
    'cookie', 'auth', 'authorization', 'bearer', 'privatekey',
})


def _secret_name(name: str) -> bool:
    words = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', name).lower().replace('-', '_').replace('.', '_').split('_')
    joined = {a + b for a, b in zip(words, words[1:])}  # api_key -> apikey, private_key -> privatekey
    return bool(_SECRET_SEGMENTS & (set(words) | joined))


# Kimi's session lock `token` is an ownership nonce `<pid>:<uuid>`, not a credential.
_KIMI_LOCK_TOKEN = re.compile(r'^\d+:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class Hit(NamedTuple):
    line: int
    rule: str


def _secret_field_allowed(name: str, value: str, line: str) -> bool:
    if name in COUNT_FIELD_NAMES or (COUNT_FIELD.match(name) and value.isdigit()):
        return True  # explicit rule: token COUNT fields
    if name == 'token' and _KIMI_LOCK_TOKEN.match(value) and '"kimi_code' in line:
        return True  # explicit rule: Kimi lock ownership nonce
    if value == '' or value.lower() in {'null', 'none', 'redacted', '<redacted>'}:
        return True
    return False


def scan_text(text: str) -> list[Hit]:
    """Return (line, rule) for every hit in text. Never returns matched values."""
    hits: list[Hit] = []
    for number, line in enumerate(text.splitlines() or [text], start=1):
        seen: set[str] = set()
        for rule, pattern in _RULES:
            if pattern.search(line):
                seen.add(rule)
        for match in _HOME.finditer(line):
            if match.group(1) not in HOME_ALLOWLIST:
                seen.add('home_path')
        for match in [*_STRING_FIELD.finditer(line), *_STRING_FIELD.finditer(line.replace('\\"', '"'))]:
            if _secret_name(match.group(1)) and not _secret_field_allowed(match.group(1), match.group(2), line):
                seen.add('secret_field')
        hits.extend(Hit(number, rule) for rule in sorted(seen))
    return hits


def _iter_files(paths: list[Path]):
    for path in paths:
        if path.is_file():
            yield path
        elif path.is_dir():
            for child in sorted(path.rglob('*')):
                if child.is_file() and '__pycache__' not in child.parts:
                    yield child
        else:
            raise FileNotFoundError(str(path))


def _display(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv] or DEFAULT_PATHS
    total = 0
    files = 0
    try:
        for path in _iter_files(paths):
            files += 1
            name = _display(path)
            for hit in scan_text(name):
                print(f'{name}:0:{hit.rule}')  # the file's own path
                total += 1
            try:
                text = path.read_bytes().decode('utf-8', errors='replace')
            except OSError as exc:
                print(f'{name}:0:unreadable ({type(exc).__name__})')
                return 2
            for hit in scan_text(text):
                print(f'{name}:{hit.line}:{hit.rule}')
                total += 1
    except FileNotFoundError as exc:
        print(f'redact_gate: no such path: {exc}', file=sys.stderr)
        return 2
    print(f'redact_gate: {files} files scanned, {total} hits', file=sys.stderr)
    return 1 if total else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
