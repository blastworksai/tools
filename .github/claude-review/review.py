#!/usr/bin/env python3
"""review.py: review one pull request with Claude on the Anthropic API and post one GitHub review.

Usage: python3 .github/claude-review/review.py run

Runs inside the "claude-review" GitHub Actions job (event pull_request_target; the checkout
is the BASE branch). It never checks out, installs or runs PR code. It reads the PR as data:
the event JSON, stage.sh's diff and file list, and file bodies through
`git -C <mirror> show <head>:<path>`.

Login to Anthropic is workload identity federation (a GitHub OIDC token exchanged at
/v1/oauth/token). There is no stored key. Stdlib only, no SDK.

Every outcome that is not a posted review is one plain PR comment that starts "not reviewed:",
and is also printed. Exit codes: 0 for a posted review, a fork skip, a moved head, too large a
change and a used-up credit (that one with a ::notice:: line); 1 for everything else.

Never prints a token, the JWT or a response body.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / "skills/bw-code-review/bw-code-review"
BRIEF_PATH = Path(__file__).resolve().parent / "brief.md"
SEAT_MAP_PATH = Path(__file__).resolve().parent / "seat-families.json"
CLAUDE_FAMILY = "claude"

MODEL = "claude-opus-5-5"
MAX_TOKENS = 16000
INPUT_LIMIT = 200_000
FILE_LIMIT = 400 * 1024
HTTP_TIMEOUT = 600
OIDC_TIMEOUT = 30
API = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
POSTER_LOGIN = "github-actions[bot]"
REVIEW_PREFIX = "Reviewed by Claude Cloud"

LINE_FORK = "not reviewed: PR from a fork; ask a seat to review it"
LINE_MOVED = "not reviewed: the PR head moved"
LINE_TOO_LARGE = "not reviewed: change too large"
LINE_CREDIT = "not reviewed: Claude Cloud credit is used up for this cycle"
LINE_FORMAT = "not reviewed: the review text failed its format check"
LINE_RANGE = "not reviewed: the commit range could not be read"
LINE_MAP = "not reviewed: the seat map could not be read"

# Imported as a path module: the skill folder is data, not a package.
urlopen = urllib.request.urlopen


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SKILL_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- subprocess seam (tests replace _run) -----------------------------------


def _run(
    cmd: list[str], input_bytes: bytes | None = None, env_extra: dict[str, str] | None = None
) -> tuple[int, bytes, bytes]:
    env = dict(os.environ)
    env.update(env_extra or {})
    try:
        done = subprocess.run(
            cmd, input=input_bytes, capture_output=True, env=env, timeout=300, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, b"", type(exc).__name__.encode()
    return done.returncode, done.stdout, done.stderr


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


# --- http ---------------------------------------------------------------------


class Reply(NamedTuple):
    status: int  # 0 = no answer at all
    data: Any  # parsed JSON, or None


def http_json(
    url: str, body: dict | None, headers: dict[str, str], timeout: float, method: str = "POST"
) -> Reply:
    payload = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=payload, method=method)
    req.add_header("content-type", "application/json")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except OSError:
            raw = b""
        status = exc.code
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return Reply(0, None)
    try:
        return Reply(status, json.loads(raw))
    except ValueError:
        return Reply(status, None)


def is_credit_refusal(reply: Reply) -> bool:
    """The four refusals that mean the free credit is used up. Matches on status, error code
    and the stable phrases, never on a whole body."""
    if reply.status not in (400, 402, 429) or not isinstance(reply.data, dict):
        return False
    error = reply.data.get("error")
    if not isinstance(error, dict):
        return False
    message = str(error.get("message", "")).lower()
    details = error.get("details")
    code = str(details.get("error_code", "")) if isinstance(details, dict) else ""
    if "credit balance is too low" in message:
        return True
    if reply.status == 400 and error.get("type") == "invalid_request_error":
        return "usage limit" in message
    if reply.status == 402:
        return "linked_organization_spend_limit_reached" in (code, str(error.get("code", "")))
    if reply.status == 429:
        return code == "enforced_spend_limit_reached"
    return False


# --- the run ------------------------------------------------------------------


class Stop(Exception):
    """End the run with a line and an exit code."""

    def __init__(self, line: str, code: int, notice: bool = False):
        super().__init__(line)
        self.line, self.code, self.notice = line, code, notice


class Env(NamedTuple):
    event_path: str
    repo: str
    run_id: str
    attempt: str
    server: str
    temp: Path
    ids: dict[str, str]
    oidc_url: str
    oidc_token: str


def read_env() -> Env:
    get = os.environ.get
    needed = ["GITHUB_EVENT_PATH", "GITHUB_REPOSITORY", "RUNNER_TEMP"]
    missing = [name for name in needed if not get(name)]
    if missing:
        raise Stop(f"not reviewed: missing environment: {', '.join(missing)}", 1)
    return Env(
        event_path=get("GITHUB_EVENT_PATH", ""),
        repo=get("GITHUB_REPOSITORY", ""),
        run_id=get("GITHUB_RUN_ID", "0"),
        attempt=get("GITHUB_RUN_ATTEMPT", "1"),
        server=get("GITHUB_SERVER_URL", "https://github.com"),
        temp=Path(get("RUNNER_TEMP", "")),
        ids={
            key: get(f"ANTHROPIC_{key}", "")
            for key in ("ORGANIZATION_ID", "FEDERATION_RULE_ID", "WORKSPACE_ID", "SERVICE_ACCOUNT_ID")
        },
        oidc_url=get("ACTIONS_ID_TOKEN_REQUEST_URL", ""),
        oidc_token=get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", ""),
    )


def post_comment(env: Env, pr: int, line: str) -> None:
    """One plain PR comment; the body goes through stdin, never argv."""
    code, _, err = _run(
        ["gh", "api", "--method", "POST", f"repos/{env.repo}/issues/{pr}/comments", "--input", "-"],
        input_bytes=json.dumps({"body": line}).encode(),
    )
    if code != 0:
        print(f"review.py: could not post the outcome comment (gh exit {code})", file=sys.stderr)


def federated_token(env: Env) -> str:
    if not env.oidc_url or not env.oidc_token or not all(env.ids.values()):
        raise Stop("not reviewed: the Anthropic login settings are incomplete", 1)
    got = http_json(
        env.oidc_url + "&audience=https://api.anthropic.com",
        None,
        {"Authorization": "Bearer " + env.oidc_token},
        OIDC_TIMEOUT,
        method="GET",
    )
    jwt = got.data.get("value") if got.status == 200 and isinstance(got.data, dict) else None
    if not jwt:
        raise Stop(f"not reviewed: GitHub did not issue an identity token (HTTP {got.status})", 1)
    ex = http_json(
        f"{API}/v1/oauth/token",
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": jwt,
            "federation_rule_id": env.ids["FEDERATION_RULE_ID"],
            "organization_id": env.ids["ORGANIZATION_ID"],
            "workspace_id": env.ids["WORKSPACE_ID"],
            "service_account_id": env.ids["SERVICE_ACCOUNT_ID"],
        },
        {},
        OIDC_TIMEOUT * 4,
    )
    if is_credit_refusal(ex):
        raise Stop(LINE_CREDIT, 0, notice=True)
    token = ex.data.get("access_token") if ex.status == 200 and isinstance(ex.data, dict) else None
    if not token:
        raise Stop(f"not reviewed: Anthropic login answered HTTP {ex.status}", 1)
    return token


def api_call(token: str, path: str, body: dict, extra: dict[str, str] | None = None) -> Reply:
    headers = {"authorization": "Bearer " + token, "anthropic-version": ANTHROPIC_VERSION}
    headers.update(extra or {})
    reply = http_json(f"{API}{path}", body, headers, HTTP_TIMEOUT)
    if is_credit_refusal(reply):
        raise Stop(LINE_CREDIT, 0, notice=True)
    if reply.status != 200 or not isinstance(reply.data, dict):
        what = f"HTTP {reply.status}" if reply.status else "no answer"
        raise Stop(f"not reviewed: Anthropic API answered {what}", 1)
    return reply


def changed_files(files_txt: str) -> list[str]:
    """Paths present at head, from `git diff --name-status` lines (deleted files drop out)."""
    paths: list[str] = []
    for raw in files_txt.splitlines():
        parts = raw.split("\t")
        if len(parts) < 2 or parts[0].startswith("D"):
            continue
        paths.append(parts[-1])
    return paths


def build_user_message(
    pr: dict, diff: str, mirror: str, head: str, paths: list[str]
) -> str:
    bodies: list[str] = []
    omitted: list[str] = []
    for path in paths:
        code, out, _ = _run(["git", "-C", mirror, "show", f"{head}:{path}"])
        if code != 0:
            omitted.append(f"{path} (could not be read at the head)")
        elif len(out) > FILE_LIMIT:
            omitted.append(f"{path} (over the {FILE_LIMIT // 1024} KB per-file limit)")
        elif b"\0" in out:
            omitted.append(f"{path} (binary)")
        else:
            bodies.append(f"=== FILE {path} (at head {head[:12]}) ===\n{_text(out)}\n=== END FILE ===")
    parts = [
        f"# Pull request #{pr.get('number')}: {pr.get('title', '')}",
        "## Description",
        pr.get("body") or "(none)",
        "## Diff (base...head)",
        diff,
        "## Changed files at the head",
        "\n\n".join(bodies) or "(none)",
    ]
    if omitted:
        parts += [
            "## Changed files whose body is NOT shown",
            "You could not observe these files. If one of them decides the verdict, the verdict is "
            "REWORK NEEDED with a reason that starts 'could not observe:'.",
            "\n".join(f"- {item}" for item in omitted),
        ]
    return "\n\n".join(parts)


def model_text(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    return "".join(
        b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
    ).strip()


def parse_fields(text: str) -> tuple[str, str]:
    verdict = reason = ""
    for line in text.splitlines():
        m = re.match(r"^(verdict|reason):\s*(.*?)\s*$", line)
        if m and m.group(1) == "verdict" and not verdict:
            verdict = m.group(2)
        elif m and m.group(1) == "reason" and not reason:
            reason = m.group(2)
    return verdict, reason


def decode_many(blob: str) -> list:
    decoder, items, i = json.JSONDecoder(), [], 0
    while i < len(blob):
        if blob[i].isspace():
            i += 1
            continue
        value, i = decoder.raw_decode(blob, i)
        items.extend(value if isinstance(value, list) else [value])
    return items


def route_by_identity(mirror: str, merge_base: str, head: str) -> None:
    """Skip PRs a Claude-family seat wrote and refuse unknown identities, before any token.

    Reads every author and committer of merge_base..head from the staged mirror (the same
    revision the review reads) and matches each exact (name, email) pair against the map in
    the base-branch checkout. Order: unknown pair or null family refuses, else a Claude family
    skips, else it returns and the review goes on.

    One SHA end to end: run_review stages the PR's current head and passes the staged head_sha
    here, so this range, the diff, the file reads and the review all use the same head.

    No value from a commit is ever printed: a refusal names the commit by its 7-character SHA and
    the field (author or committer); a skip names the seat by its map name only when that is plain and short."""
    sha = re.compile(r"[0-9a-f]{40}")
    if not (mirror and sha.fullmatch(merge_base) and sha.fullmatch(head)):
        raise Stop(LINE_RANGE, 1)
    code, out, _ = _run(
        ["git", "-C", mirror, "log", "--no-use-mailmap", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce",
         f"{merge_base}..{head}"]
    )
    rows = [row for row in _text(out).split("\n") if row]
    if code != 0 or not rows:
        raise Stop(LINE_RANGE, 1)
    try:
        seats = json.loads(SEAT_MAP_PATH.read_text(encoding="utf-8"))["seats"]
        assert isinstance(seats, dict)
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        raise Stop(LINE_MAP, 1) from None
    pairs: dict[tuple[str, str], tuple[str, str]] = {}  # pair -> (short sha, field) first seen
    for row in rows:
        fields = row.split("\0")
        if len(fields) != 5 or not sha.fullmatch(fields[0]):
            raise Stop(LINE_RANGE, 1)
        where = fields[0][:7]
        pairs.setdefault((fields[1], fields[2]), (where, "author"))
        pairs.setdefault((fields[3], fields[4]), (where, "committer"))
    claude: str | None = None
    for (name, email), (where, field) in pairs.items():
        seat = seats.get(email)
        if not isinstance(seat, dict) or seat.get("name") != name or not seat.get("family"):
            raise Stop(
                f"not reviewed: unknown commit identity on {where} ({field}); "
                "refresh seat-families.json", 1)
        if seat["family"] == CLAUDE_FAMILY and claude is None:
            claude = str(seat["name"])
    if claude is not None:
        shown = f" (`{claude}`)" if re.fullmatch(r"[A-Za-z0-9._-]{1,40}", claude) else ""
        raise Stop(f"not reviewed: a Claude-family seat{shown} wrote this PR", 0)


def run_review(env: Env, event: dict) -> int:
    pr = event.get("pull_request")
    if not isinstance(pr, dict):
        raise Stop("not reviewed: the event has no pull_request", 1)
    number = int(pr["number"])
    head = pr["head"]["sha"]
    base_ref = pr["base"]["ref"]
    head_repo = (pr["head"].get("repo") or {}).get("full_name")
    env_post = lambda line: post_comment(env, number, line)  # noqa: E731

    try:
        if head_repo != env.repo:
            raise Stop(LINE_FORK, 0)
        if base_ref != "main":
            raise Stop("not reviewed: this review runs only for PRs into main", 0)
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            raise Stop("not reviewed: the event head is not a full commit SHA", 1)

        root = env.temp / "bwcr"
        code, out, err = _run(
            ["bash", str(SKILL_DIR / "stage.sh"), env.repo, base_ref, str(number)],
            env_extra={"BW_REVIEW_ROOT": str(root)},
        )
        lines = _text(out).strip().splitlines()
        if code != 0 or not lines:
            raise Stop("not reviewed: the change could not be staged", 1)
        out_dir = Path(lines[-1])
        meta: dict[str, str] = {}
        for raw in (out_dir / "meta.txt").read_text(encoding="utf-8").splitlines():
            key, sep, value = raw.partition(":")
            if sep:
                meta.setdefault(key.strip(), value.strip())
        # The staged head wins: stage.sh fetched the PR's current head, so every later step
        # (routing, diff, file reads, review, publish) uses it, not the event's head.
        head = meta.get("head_sha", "")
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            raise Stop("not reviewed: the staged head is not a full commit SHA", 1)

        base_sha = meta.get("base_sha", "")  # the staged base, not the event's
        if not re.fullmatch(r"[0-9a-f]{40}", base_sha):
            raise Stop("not reviewed: the staged base is not a full commit SHA", 1)

        route_by_identity(meta.get("mirror", ""), meta.get("merge_base", ""), head)

        diff = (out_dir / "diff.patch").read_text(encoding="utf-8", errors="replace")
        paths = changed_files((out_dir / "files.txt").read_text(encoding="utf-8", errors="replace"))
        system = BRIEF_PATH.read_text(encoding="utf-8")
        user = build_user_message(pr, diff, meta.get("mirror", ""), head, paths)
        messages = [{"role": "user", "content": user}]

        token = federated_token(env)

        counted = api_call(token, "/v1/messages/count_tokens",
                           {"model": MODEL, "system": system, "messages": messages})
        tokens = counted.data.get("input_tokens")
        if not isinstance(tokens, int):
            raise Stop("not reviewed: Anthropic API did not return a token count", 1)
        if tokens > INPUT_LIMIT:
            raise Stop(LINE_TOO_LARGE, 0)

        reply = api_call(
            token,
            "/v1/messages",
            {
                "model": MODEL,
                "max_tokens": MAX_TOKENS,
                "thinking": {"type": "adaptive"},
                "output_config": {"effort": "high"},
                "fallbacks": "default",
                "system": system,
                "messages": messages,
            },
            {"anthropic-beta": FALLBACK_BETA},
        )
        msg = reply.data
        stop = msg.get("stop_reason")
        if stop == "refusal":
            raise Stop("not reviewed: the model declined to review this change (refusal)", 1)
        if stop == "max_tokens":
            raise Stop("not reviewed: the review was cut off at the output limit", 1)
        if stop not in ("end_turn", "stop_sequence"):
            raise Stop(f"not reviewed: the model stopped early ({stop})", 1)

        model = str(msg.get("model") or MODEL)
        run_url = f"{env.server}/{env.repo}/actions/runs/{env.run_id}/attempts/{env.attempt}"
        review_text = f"{REVIEW_PREFIX} ({model}), CI run {run_url}\n\n{model_text(msg.get('content'))}\n"
        check_review = _load("check_review")
        faults = check_review.check(review_text) + check_review.check_brief(review_text)
        if faults:
            for fault in faults:
                print(f"review.py: format fault: {fault}", file=sys.stderr)
            raise Stop(LINE_FORMAT, 1)
        (out_dir / "review.md").write_text(review_text, encoding="utf-8")

        code, _, perr = _run(
            [sys.executable, str(SKILL_DIR / "post_review.py"), str(out_dir / "review.md"),
             "--pr", str(number), "--poster-login", POSTER_LOGIN, "--comment-event"]
        )
        if code != 0:
            if "head moved: restage" in _text(perr):  # moved BEFORE posting; nothing on the PR
                raise Stop(LINE_MOVED, 0)
            print(_text(perr)[-2000:], file=sys.stderr)
            raise Stop("not reviewed: the review could not be posted", 1)
        try:
            result = json.loads((out_dir / "github_result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result = {}
        if not (result.get("posted") and result.get("kind") == "review"):
            print("review.py: the review fell back to a plain comment; no verdict recorded",
                  file=sys.stderr)
            return 1

        code, rout, _ = _run(["gh", "api", "--paginate", f"repos/{env.repo}/pulls/{number}/reviews"])
        mine: dict | None = None
        if code == 0:
            try:
                items = decode_many(_text(rout))
            except ValueError:
                items = []
            for item in items:
                if (isinstance(item, dict)
                        and str((item.get("user") or {}).get("login", "")).lower() == POSTER_LOGIN
                        and item.get("commit_id") == head):
                    mine = item  # the last one listed is the newest
        if mine is None:
            raise Stop("not reviewed: the posted review could not be read back", 1)

        verdict, reason = parse_fields(review_text)
        (root / "verdict.json").unlink(missing_ok=True)
        (root / "verdict.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "repository": env.repo,
                    "pr": number,
                    "base_ref": base_ref,
                    "base_sha": base_sha,
                    "head": head,
                    "verdict": verdict,
                    "reason": reason,
                    "model": model,
                    "run_id": int(env.run_id),
                    "run_attempt": int(env.attempt),
                    "review_id": mine.get("id"),
                    "review_body_sha256": hashlib.sha256(
                        str(mine.get("body", "")).encode("utf-8")
                    ).hexdigest(),
                    "usage": msg.get("usage") or {},
                },
                indent=2,
                sort_keys=False,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"review.py: posted a {verdict} review for {env.repo}#{number} at {head[:12]}")
        return 0
    except Stop as stop_exc:
        print(stop_exc.line)
        if stop_exc.notice:
            print(f"::notice::{stop_exc.line}")
        env_post(stop_exc.line)
        return stop_exc.code


def main(argv: list[str]) -> int:
    if argv[1:] != ["run"]:
        print("usage: review.py run", file=sys.stderr)
        return 2
    try:
        env = read_env()
        with open(env.event_path, encoding="utf-8") as fh:
            event = json.load(fh)
        return run_review(env, event)
    except Stop as stop:
        print(stop.line)
        return stop.code
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"not reviewed: review.py failed on its input ({type(exc).__name__})")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
