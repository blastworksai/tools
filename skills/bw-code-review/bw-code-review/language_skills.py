#!/usr/bin/env python3
"""language_skills.py: print the review skill files to read for the files in a change.

Usage: language_skills.py <OUT> [--config PATH]

OUT is the stage folder. The script reads OUT/files.txt, the git --name-status lines of
the change (M<TAB>path, A<TAB>path, D<TAB>path, R100<TAB>old<TAB>new, C75<TAB>old<TAB>new).
It takes the post-change path, the last column, and skips deleted files (D).

The map is "language_skills" in the config file: an object of glob pattern -> list of
skill file paths. The config file is config.json next to this script, or the file given
with --config. An absent file is the same as {}. Off by default: with no map the script
prints nothing.

A path matches a pattern when fnmatch.fnmatchcase(path, pattern) or
fnmatch.fnmatchcase(basename, pattern) is true. So "*.py" matches any Python file at any
depth, and "migrations/*.sql" matches by path.

Output: the skill strings, one per line, each once. The order follows the map: patterns
in their JSON key order, each value list in its order. Only a pattern that matched at
least one path adds its skills. No map, no match or an empty files.txt prints nothing.

Exit codes:
  0  done (the output may be empty)
  1  refused: files.txt is missing or unreadable, the config is not valid JSON, or
     "language_skills" has the wrong type (the message names the key)

Stdlib only.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import posixpath
import sys
from pathlib import Path

PROG = "language_skills"
KEY = "language_skills"
FILES = "files.txt"
_HERE = Path(__file__).resolve().parent


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # refusals exit 1, like the rest
        print(f"{PROG}: {message}", file=sys.stderr)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog=PROG, description="Print the review skills for a change's file types.")
    parser.add_argument("out", help="the stage folder that holds files.txt")
    parser.add_argument("--config", default=None, help="config file (default: config.json beside the script)")
    return parser


def load_config(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{PROG}: cannot read {path.name}: {exc}")
    if not isinstance(value, dict):
        raise SystemExit(f"{PROG}: {path.name} must be a JSON object")
    return value


def skill_map(config: dict) -> dict[str, list[str]]:
    if KEY not in config:
        return {}
    value = config[KEY]
    if not isinstance(value, dict):
        raise SystemExit(f"{PROG}: {KEY} must be an object of pattern -> list of skill paths")
    for pattern, skills in value.items():
        if not pattern:
            raise SystemExit(f"{PROG}: {KEY} has an empty pattern")
        if not isinstance(skills, list) or not all(isinstance(s, str) and s for s in skills):
            raise SystemExit(f"{PROG}: {KEY}[{pattern!r}] must be a list of non-empty strings")
    return value


def changed_paths(text: str) -> list[str]:
    """Post-change paths from git --name-status lines; deleted files are skipped."""
    paths: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        columns = line.split("\t")
        if len(columns) < 2 or columns[0].startswith("D"):
            continue
        path = columns[-1]
        if path:
            paths.append(path)
    return paths


def select(paths: list[str], mapping: dict[str, list[str]]) -> list[str]:
    out: list[str] = []
    for pattern, skills in mapping.items():
        matched = any(
            fnmatch.fnmatchcase(p, pattern) or fnmatch.fnmatchcase(posixpath.basename(p), pattern)
            for p in paths
        )
        if matched:
            for skill in skills:
                if skill not in out:
                    out.append(skill)
    return out


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config_path = Path(args.config) if args.config else _HERE / "config.json"
    mapping = skill_map(load_config(config_path))
    files = Path(args.out) / FILES
    try:
        text = files.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"{PROG}: cannot read {files}: {exc}", file=sys.stderr)
        return 1
    for skill in select(changed_paths(text), mapping):
        print(skill)
    return 0


if __name__ == "__main__":
    sys.exit(main())
