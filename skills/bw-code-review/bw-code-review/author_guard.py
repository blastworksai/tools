#!/usr/bin/env python3
"""author_guard.py: the optional guard that decides who may be reviewed.

Usage: author_guard.py <OUT> [--signer NAME] [--pr N] [--config PATH]

OUT is the stage folder that stage.sh printed. The guard reads config.json next to this
script (or --config PATH). With no "author_guard_command" it prints
"author guard: none configured" and exits 0.

"author_guard_command" is an argv list, never a shell string. Each element has these
placeholders replaced: {out} {meta} {mirror} {repo} {head} {signer} {pr}.
  {out}     the OUT folder
  {meta}    OUT/meta.txt
  {mirror}, {repo}, {head}   the keys mirror, repo and head_sha of OUT/meta.txt
  {signer}  the --signer value (empty when not given)
  {pr}      the --pr value (empty when not given)
"author_guard_timeout_s" is a positive number of seconds (default 60).

The command runs once: no shell, stdin closed, the whole process group killed on a
timeout, no retry. Its stdout is passed through unchanged.

Exit codes:
  0  the command exited 0: the change may be reviewed
  3  the command exited 3: the review is refused
  2  anything else: the guard could not observe. This covers a command exit code of 2
     or any other code, a command that failed to start, a timeout, and a missing or
     unreadable OUT/meta.txt.
  1  a setting in the config has the wrong type (the message names the key), or the
     arguments are wrong.

Stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("check_review", _HERE / "check_review.py")
assert _spec is not None and _spec.loader is not None
check_review = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_review)

PROG = "author_guard"
DEFAULT_TIMEOUT = 60.0
PLACEHOLDERS = ("out", "meta", "mirror", "repo", "head", "signer", "pr")
_PLACEHOLDER = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(f"{PROG}: {message}", file=sys.stderr)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog=PROG, description="Run the configured author guard once.")
    parser.add_argument("out", help="the stage folder stage.sh printed")
    parser.add_argument("--signer", default="", help="who signs the review")
    parser.add_argument("--pr", default="", help="the pull request number")
    parser.add_argument("--config", default=None, help="a config file other than config.json")
    return parser


def read_meta(path: Path) -> dict[str, str] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    meta: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta.setdefault(key.strip(), value.strip())
    return meta


def substitute(element: str, values: dict[str, str]) -> str:
    """Replace each known {placeholder} in one pass; a value is never substituted again."""
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], element)


def run(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    config_path = Path(args.config) if args.config else _HERE / "config.json"
    try:
        config = check_review.load_config(config_path)
        command = config.get("author_guard_command")
        timeout = config.get("author_guard_timeout_s", DEFAULT_TIMEOUT)
        if command is not None and (
            not isinstance(command, list)
            or not command
            or not all(isinstance(item, str) for item in command)
        ):
            raise check_review.ConfigError(
                "author_guard_command must be a non-empty list of strings"
            )
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise check_review.ConfigError("author_guard_timeout_s must be a positive number")
    except check_review.ConfigError as exc:
        print(f"{PROG}: refused: {exc}", file=sys.stderr)
        return 1
    if command is None:
        print("author guard: none configured")
        return 0
    out_dir = Path(args.out)
    meta = read_meta(out_dir / "meta.txt")
    if meta is None:
        print(f"{PROG}: could not observe: {out_dir / 'meta.txt'} is missing or unreadable",
              file=sys.stderr)
        return 2
    values = {
        "out": str(out_dir),
        "meta": str(out_dir / "meta.txt"),
        "mirror": meta.get("mirror", ""),
        "repo": meta.get("repo", ""),
        "head": meta.get("head_sha", ""),
        "signer": args.signer,
        "pr": str(args.pr),
    }
    argv_out = [substitute(item, values) for item in command]
    try:
        proc = subprocess.Popen(
            argv_out,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        print(f"{PROG}: could not observe: guard failed to start: {exc.strerror or exc}",
              file=sys.stderr)
        return 2
    try:
        out, _ = proc.communicate(timeout=float(timeout))
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.communicate()
        print(f"{PROG}: could not observe: guard timed out after {float(timeout):g} seconds",
              file=sys.stderr)
        return 2
    sys.stdout.write(out)
    sys.stdout.flush()
    if proc.returncode == 0:
        return 0
    if proc.returncode == 3:
        return 3
    return 2


def main(argv: list[str]) -> int:
    return run(argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
