#!/usr/bin/env python3
"""check_review.py: deterministic linter for a bw-code-review output.

Usage: check_review.py [--config PATH] [<review-file>]   (or the review on stdin)
Exit 0 when the review is postable, 1 with every fault named on stderr.
A malformed setting or an unreadable config file is a refusal: exit 1, the key named.

Settings (config.json beside this script, or --config PATH; every key is optional and
absent means today's behaviour):
  * verdict_pass / verdict_rework: the two verdict words (defaults PASSED, REWORK NEEDED);
  * extra_machine_lines: names N that make a column-0 line "N:" a machine line (allowed
    after the verdict, counted for "prose first", refused inside the summary); the value
    is not checked here;
  * extra_check_command: argv list run after the built-in lint passes, "{review}" replaced
    by the review file path; no shell, stdin closed, killed after extra_check_timeout_s
    (default 60). A non-zero exit, a failure to start or a timeout is a fault; each
    stderr line (stdout when stderr is empty) is one fault, prefixed "extra check: ".
Other scripts call load_config(), settings(), check(), check_brief() and lint().

Machine fields (bare lines, last in the file, nothing after them):
  * verdict: PASSED | REWORK NEEDED   (exactly one, lowercase "verdict:")
  * reason: <one line, 1-500 characters>   (exactly one on REWORK NEEDED, none on PASSED)
  * a reason that starts "could not observe:" must say what could not be observed.
A line that starts with verdict: or reason: in any case counts as a field wherever it sits,
so a prose line such as "Verdict: fine" breaks the one-verdict rule, and any prose after the
first field is refused.

Finding lines (documented in SKILL.md):
  * a line starting with F<n>. or F<n>: is a finding, and must read
        F<n>. <path>:<line>[-<line>] — <failure scenario> — <HIGH|MEDIUM|LOW> — <confidence 0-1>
    ("--" is accepted in place of the em dash);
  * under a "## Findings" heading, every non-blank line up to the next
    heading is either a finding line or exactly "None.";
  * finding numbers are unique.

Summary rule (check_brief, run by the command line after check()):
  * a "## What this change does" heading appears exactly once, before the
    "## Findings" heading, followed by 3 to 5 non-blank lines before the next heading;
  * none of those lines starts like a finding (F<n>. or F<n>:) or a machine field
    (verdict:, reason:).

Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

_HERE = Path(__file__).resolve().parent
CONFIG_NAME = "config.json"
DEFAULT_EXTRA_TIMEOUT = 60.0
MACHINE_NAME = re.compile(r"[a-z][a-z0-9_]*")

VERDICTS = ("PASSED", "REWORK NEEDED")
PASS = "PASSED"
REWORK = "REWORK NEEDED"
# A review that could not observe something is REWORK NEEDED with this reason prefix.
COULD_NOT_OBSERVE = "could not observe:"
REASON_MAX = 500

# How a verdict or reason line is found: any indentation or case counts, so a prose line
# such as "Verdict: fine" counts against the one-verdict rule.
REVIEW_FIELD = re.compile(r"^\s*(verdict|reason)\s*:\s*(.*?)\s*$", re.IGNORECASE)
# A machine field anywhere (for the "fields come last" rule).
MACHINE_LINE = re.compile(r"^\s*(verdict|reason)\s*:", re.IGNORECASE)

FINDING_START = re.compile(r"^F(\d+)[.:]\s")
SEP = r"\s+(?:—|--)\s+"
FINDING = re.compile(
    r"^F(?P<n>\d+)[.:]\s+"
    r"(?P<path>[^\s:]+):(?P<line>[1-9]\d*)(?:-[1-9]\d*)?"
    + SEP
    + r"(?P<scenario>\S.*?)"
    + SEP
    + r"(?P<severity>HIGH|MEDIUM|LOW)"
    + SEP
    + r"(?P<confidence>0(?:\.\d+)?|1(?:\.0+)?)\s*$"
)
HEADING = re.compile(r"^#{1,6}\s")
FINDINGS_HEADING = re.compile(r"^#{1,6}\s+Findings\s*$", re.IGNORECASE)
SUMMARY_HEADING = re.compile(r"^#{1,6}\s+What this change does\s*$", re.IGNORECASE)
SUMMARY_MIN = 3
SUMMARY_MAX = 5


class ConfigError(Exception):
    """A config file or key that cannot be used; the message names it."""


class Settings(NamedTuple):
    """Immutable settings. A NamedTuple, not a dataclass: scripts load this module by file
    path without registering it in sys.modules, which a dataclass cannot survive."""

    verdict_pass: str = PASS
    verdict_rework: str = REWORK
    extra_machine_lines: tuple[str, ...] = ()
    extra_check_command: tuple[str, ...] | None = None
    extra_check_timeout_s: float = DEFAULT_EXTRA_TIMEOUT

    @property
    def verdicts(self) -> tuple[str, str]:
        return (self.verdict_pass, self.verdict_rework)


DEFAULTS = Settings()


def load_config(path: Path | None = None) -> dict:
    """Read the config object; an absent file is {}; unreadable or bad JSON raises."""
    target = Path(path) if path is not None else _HERE / CONFIG_NAME
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {target}: {getattr(exc, 'strerror', None) or exc}")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ConfigError(f"{target} is not valid JSON: {exc}")
    if not isinstance(data, dict):
        raise ConfigError(f"{target} must hold a JSON object")
    return data


def _word(config: dict, key: str, default: str) -> str:
    if key not in config:
        return default
    value = config[key]
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} must be a non-empty string")
    if "\n" in value or "\r" in value or value != value.strip():
        raise ConfigError(f"{key} must be one line with no leading or trailing space")
    return value


def settings(config: dict) -> Settings:
    """Validate the keys this module owns; raise ConfigError naming the key."""
    pass_word = _word(config, "verdict_pass", PASS)
    rework_word = _word(config, "verdict_rework", REWORK)
    if pass_word == rework_word:
        raise ConfigError("verdict_pass and verdict_rework must differ")

    names = config.get("extra_machine_lines", [])
    if not isinstance(names, list) or not all(
        isinstance(n, str) and MACHINE_NAME.fullmatch(n) for n in names
    ):
        raise ConfigError(
            "extra_machine_lines must be a list of names matching [a-z][a-z0-9_]*"
        )

    command: tuple[str, ...] | None = None
    if "extra_check_command" in config:
        raw = config["extra_check_command"]
        if not isinstance(raw, list) or not raw or not all(isinstance(a, str) for a in raw):
            raise ConfigError("extra_check_command must be a non-empty list of strings")
        command = tuple(raw)

    timeout = config.get("extra_check_timeout_s", DEFAULT_EXTRA_TIMEOUT)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not 0 < timeout < float("inf")
    ):
        raise ConfigError("extra_check_timeout_s must be a positive number")

    return Settings(pass_word, rework_word, tuple(names), command, float(timeout))


def machine_line_re(s: Settings | None = None) -> re.Pattern[str]:
    """The machine-line pattern: verdict/reason in any case, plus the extra names as written."""
    if s is None or not s.extra_machine_lines:
        return MACHINE_LINE
    names = "|".join(re.escape(n) for n in s.extra_machine_lines)
    return re.compile(rf"(?i:{MACHINE_LINE.pattern})|^(?:{names}):")


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def run_extra_check(s: Settings, review_path: str) -> list[str]:
    """Run the extra check once; return its faults (empty when it exits 0)."""
    assert s.extra_check_command is not None
    argv = [a.replace("{review}", review_path) for a in s.extra_check_command]
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or str(exc)
        return [f"extra check: cannot run {argv[0]}: {reason}"]
    try:
        out, err = proc.communicate(timeout=s.extra_check_timeout_s)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        proc.communicate()
        return [f"extra check: timed out after {s.extra_check_timeout_s:g} seconds"]
    _kill_group(proc)
    if proc.returncode == 0:
        return []
    lines = [ln.strip() for ln in (err or "").splitlines() if ln.strip()] or [
        ln.strip() for ln in (out or "").splitlines() if ln.strip()
    ]
    if not lines:
        lines = [f"exited {proc.returncode} with no output"]
    return [f"extra check: {ln}" for ln in lines]


def lint(text: str, s: Settings | None = None, review_path: str | None = None) -> list[str]:
    """check + check_brief; the extra check runs only when both are clean."""
    s = s or DEFAULTS
    faults = check(text, s) + check_brief(text, s)
    if faults or s.extra_check_command is None:
        return faults
    if review_path is not None:
        return run_extra_check(s, review_path)
    fd, tmp = tempfile.mkstemp(prefix="check_review_", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        return run_extra_check(s, tmp)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _check_findings(lines: list[str]) -> list[str]:
    faults: list[str] = []
    seen: set[str] = set()
    in_findings = False
    for number, line in enumerate(lines, 1):
        if HEADING.match(line):
            in_findings = bool(FINDINGS_HEADING.match(line))
            continue
        stripped = line.strip()
        if FINDING_START.match(line):
            match = FINDING.match(line)
            if match is None:
                faults.append(
                    f"line {number}: finding is not "
                    "'F<n>. <path>:<line> — <scenario> — <HIGH|MEDIUM|LOW> — <0-1>': "
                    f"{stripped[:120]}"
                )
                continue
            if match["n"] in seen:
                faults.append(f"line {number}: finding number F{match['n']} is repeated")
            seen.add(match["n"])
            continue
        if in_findings and stripped and stripped != "None.":
            faults.append(
                f"line {number}: under '## Findings' every line must be a finding "
                f"(F<n>. <path>:<line> — ...) or 'None.': {stripped[:120]}"
            )
    return faults


def check(text: str, s: Settings | None = None) -> list[str]:
    """Return every fault in ``text``; an empty list means postable."""
    s = s or DEFAULTS
    machine = machine_line_re(s)
    faults: list[str] = []
    lines = text.splitlines()

    fields: dict[str, list[tuple[int, str, str]]] = {}
    for number, line in enumerate(lines, 1):
        match = REVIEW_FIELD.match(line)
        if match:
            fields.setdefault(match.group(1).lower(), []).append(
                (number, line, match.group(2).strip())
            )

    verdicts = fields.get("verdict", [])
    verdict: str | None = None
    if len(verdicts) != 1:
        where = ", ".join(str(n) for n, _, _ in verdicts) or "none found"
        faults.append(f"exactly one verdict: line is required (lines: {where})")
    else:
        number, line, value = verdicts[0]
        if not line.startswith("verdict:"):
            faults.append(f"line {number}: the verdict line must be bare, lowercase 'verdict:'")
        if value not in s.verdicts:
            faults.append(
                f"line {number}: verdict must be exactly one of "
                f"{' | '.join(s.verdicts)} (got {value!r})"
            )
        else:
            verdict = value

    for name in ("reason",):
        found = fields.get(name, [])
        if len(found) > 1:
            faults.append(f"duplicate {name}: lines ({', '.join(str(n) for n, _, _ in found)})")
        for number, line, value in found:
            if not line.startswith(f"{name}:"):
                faults.append(f"line {number}: the {name} line must be bare, lowercase '{name}:'")
            if not value:
                faults.append(f"line {number}: {name}: is empty")

    reasons = fields.get("reason", [])
    if verdict == s.verdict_rework and not reasons:
        faults.append(f"{s.verdict_rework} requires a reason: line (one line, 1-500 characters)")
    if verdict == s.verdict_pass and reasons:
        faults.append(
            f"reason: belongs only on a {s.verdict_rework} (verdict is {s.verdict_pass})"
        )
    for number, _line, value in reasons:
        if not value:
            continue  # already reported as empty
        if len(value) > REASON_MAX:
            faults.append(
                f"line {number}: reason is {len(value)} characters; the limit is {REASON_MAX}"
            )
        if value.lower().startswith(COULD_NOT_OBSERVE) and not value[len(COULD_NOT_OBSERVE):].strip():
            faults.append(
                f"line {number}: 'could not observe:' must be followed by what could not "
                "be observed"
            )

    # Prose first, machine fields last: once the first field appears, only
    # fields or blank lines may follow.
    first_field = next((i for i, line in enumerate(lines) if machine.match(line)), None)
    if first_field is not None:
        for number, line in enumerate(lines[first_field:], first_field + 1):
            if line.strip() and not machine.match(line):
                faults.append(
                    f"line {number}: prose after the machine fields; put all prose "
                    "before the first verdict/reason line"
                )
                break

    prose = lines[:first_field] if first_field is not None else lines
    faults.extend(_check_findings(prose))
    return faults


def check_brief(text: str, s: Settings | None = None) -> list[str]:
    """Return the faults in the summary section; an empty list means it is well formed."""
    machine = machine_line_re(s)
    lines = text.splitlines()
    headings = [n for n, line in enumerate(lines, 1) if SUMMARY_HEADING.match(line)]
    if not headings:
        return ["summary: a '## What this change does' heading is required (none found)"]
    if len(headings) > 1:
        where = ", ".join(str(n) for n in headings)
        return [f"summary: '## What this change does' must appear exactly once (lines: {where})"]
    start = headings[0]
    faults: list[str] = []
    findings = next((n for n, line in enumerate(lines, 1) if FINDINGS_HEADING.match(line)), None)
    if findings is not None and findings < start:
        faults.append(
            f"line {start}: summary: '## What this change does' must come before "
            f"'## Findings' (line {findings})"
        )
    body: list[tuple[int, str]] = []
    for number, line in enumerate(lines[start:], start + 1):
        if HEADING.match(line):
            break
        if line.strip():
            body.append((number, line))
    if not SUMMARY_MIN <= len(body) <= SUMMARY_MAX:
        faults.append(
            f"line {start}: summary: '## What this change does' needs {SUMMARY_MIN} to "
            f"{SUMMARY_MAX} non-blank lines (found {len(body)})"
        )
    for number, line in body:
        if FINDING_START.match(line) or machine.match(line):
            faults.append(
                f"line {number}: summary: a summary line must not start like a finding "
                f"(F<n>.) or a machine field (verdict:, reason:, ...): {line.strip()[:120]}"
            )
    return faults


def main(argv: list[str]) -> int:
    args = argv[1:]
    config_path: Path | None = None
    if args[:1] == ["--config"]:
        if len(args) < 2:
            print("usage: check_review.py [--config PATH] [<review-file>]", file=sys.stderr)
            return 1
        config_path, args = Path(args[1]), args[2:]
    if len(args) > 1:
        print(
            "usage: check_review.py [--config PATH] [<review-file>]  (reads stdin without one)",
            file=sys.stderr,
        )
        return 1
    try:
        cfg = load_config(config_path)
        s = settings(cfg)
    except ConfigError as exc:
        print(f"check_review: config: {exc}", file=sys.stderr)
        return 1
    review_path: str | None = None
    if args and args[0] != "-":
        try:
            text = Path(args[0]).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"check_review: cannot read {args[0]}: {exc.strerror}", file=sys.stderr)
            return 1
        review_path = str(Path(args[0]).resolve())
    else:
        text = sys.stdin.read()
    faults = lint(text, s, review_path)
    for fault in faults:
        print(f"check_review: {fault}", file=sys.stderr)
    if faults:
        print(f"check_review: FAIL ({len(faults)} fault(s)); do not post", file=sys.stderr)
        return 1
    print("check_review: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
