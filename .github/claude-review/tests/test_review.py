"""Offline tests for review.py: a fake urlopen and a fake gh/stage/post, no network, no git."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

import review

HEAD = "a" * 40
BASE_SHA = "b" * 40
REPO = "blastworksai/tools"
MERGE_BASE = "c" * 40
FIXTURES = Path(__file__).parent / "fixtures"
REAL_RUN = review._run

SEAT_MAP = {"generated_from": "t", "seats": {
    "claudekk@blastworks.local": {"name": "ClaudeKK", "family": "claude"},
    "codexkk@blastworks.local": {"name": "CodexKK", "family": "openai"},
    "grokbwai@blastworks.local": {"name": "GrokBWAI", "family": "xai"},
    "commander@blastworks.local": {"name": "Commander_Service", "family": None},
}}
CLAUDE = ("ClaudeKK", "claudekk@blastworks.local")
CODEX = ("CodexKK", "codexkk@blastworks.local")
GROK = ("GrokBWAI", "grokbwai@blastworks.local")

PASS_TEXT = """## What this change does
It adds a small helper.
It is used by the queue.
Users see no change.

## Findings
None.

verdict: PASSED
"""

REWORK_TEXT = """## What this change does
It changes the queue sweep.
It drops a guard.
Users may lose rows.

## Findings
F1. a.py:3 — a None owner reaches .lower() and the sweep crashes — HIGH — 0.9

verdict: REWORK NEEDED
reason: the sweep crashes on a None owner
"""

COULD_NOT_OBSERVE_TEXT = """## What this change does
It adds a binary logo.
It changes nothing else.
Users see a new picture.

## Findings
None.

verdict: REWORK NEEDED
reason: could not observe: logo.png body was left out and decides the verdict
"""

CREDIT = [
    (400, {"type": "error", "error": {"type": "invalid_request_error",
           "message": "You have reached your specified API usage limits. You will regain access on 2026-12-31."}}),
    (402, {"type": "error", "error": {"type": "billing_error", "message": "spend limit",
           "details": {"error_code": "linked_organization_spend_limit_reached"}}}),
    (429, {"type": "error", "error": {"type": "rate_limit_error", "message": "monthly cap",
           "details": {"error_code": "enforced_spend_limit_reached"}}}),
    (400, {"type": "error", "error": {"type": "invalid_request_error",
           "message": "Your credit balance is too low to access the Anthropic API."}}),
]


class Resp:
    def __init__(self, status, data):
        self.status = status
        self._raw = json.dumps(data).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class World:
    """Everything outside review.py: the HTTP routes, gh, stage.sh, git and post_review.py."""

    def __init__(self, tmp: Path, monkeypatch):
        self.tmp = tmp
        self.http: list[dict] = []
        self.commands: list[list[str]] = []
        self.log_calls: list[list[str]] = []
        self.comments: list[str] = []
        self.posted_text: str | None = None
        self.model_text = PASS_TEXT
        self.msg_status = 200
        self.msg_body: dict | None = None
        self.count_reply = (200, {"input_tokens": 1234})
        self.token_reply = (200, {"access_token": "SECRET-ACCESS", "expires_in": 3600})
        self.stop_reason = "end_turn"
        self.stage_head = HEAD
        self.files = [("M", "a.py", b"print(1)\n")]
        self.diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1,3 @@\n x\n+y\n+z\n"
        self.post_rc = 0
        self.post_stderr = ""
        self.post_kind = "review"
        self.reviews: list[dict] | None = None
        self.read_back_rc = 0
        self.event_pr = {"number": 7, "title": "Add helper", "body": "Please review",
                         "head": {"sha": HEAD, "repo": {"full_name": REPO}},
                         "base": {"ref": "main", "sha": BASE_SHA}}
        self.out_dir = tmp / "bwcr" / HEAD[:12]
        self.mirror = "/mirror"
        self.merge_base = MERGE_BASE
        self.log_rows = [("a" * 40,) + CODEX + CODEX]  # fake `git log` rows: author, committer
        self.real_git = False  # True: `git log` runs for real against self.mirror
        (tmp / "seat-families.json").write_text(json.dumps(SEAT_MAP))
        monkeypatch.setattr(review, "SEAT_MAP_PATH", tmp / "seat-families.json")
        monkeypatch.setattr(review, "urlopen", self.urlopen)
        monkeypatch.setattr(review, "_run", self.run)
        monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
        monkeypatch.setenv("GITHUB_RUN_ID", "555")
        monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
        monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
        monkeypatch.setenv("RUNNER_TEMP", str(tmp))
        monkeypatch.setenv("GH_TOKEN", "ghs_FAKE")
        for key in ("ORGANIZATION_ID", "FEDERATION_RULE_ID", "WORKSPACE_ID", "SERVICE_ACCOUNT_ID"):
            monkeypatch.setenv(f"ANTHROPIC_{key}", f"id-{key}")
        monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://oidc.example/token?x=1")
        monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "OIDC-REQUEST-SECRET")

    @property
    def verdict_path(self) -> Path:
        return self.tmp / "bwcr" / "verdict.json"

    def write_event(self, monkeypatch):
        path = self.tmp / "event.json"
        path.write_text(json.dumps({"pull_request": self.event_pr}))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))

    # --- HTTP
    def urlopen(self, req, timeout=None):
        body = json.loads(req.data) if req.data else None
        self.http.append({"url": req.full_url, "body": body, "timeout": timeout,
                          "headers": {k.lower(): v for k, v in req.header_items()}})
        url = req.full_url
        if url.startswith("https://oidc.example"):
            return Resp(200, {"value": "JWT-SECRET"})
        if url.endswith("/v1/oauth/token"):
            return self._answer(*self.token_reply)
        if url.endswith("/v1/messages/count_tokens"):
            return self._answer(*self.count_reply)
        if url.endswith("/v1/messages"):
            if self.msg_body is not None:
                return self._answer(self.msg_status, self.msg_body)
            return Resp(200, {"model": "claude-opus-5-5-served", "stop_reason": self.stop_reason,
                              "content": [{"type": "thinking", "thinking": ""},
                                          {"type": "text", "text": self.model_text}],
                              "usage": {"input_tokens": 1234, "output_tokens": 99}})
        raise AssertionError(url)

    def _answer(self, status, data):
        if status == 200:
            return Resp(200, data)
        raise urllib.error.HTTPError("u", status, "err", {}, io.BytesIO(json.dumps(data).encode()))

    def message_calls(self):
        return [h for h in self.http if h["url"].endswith("/v1/messages")]

    # --- subprocess
    def run(self, cmd, input_bytes=None, env_extra=None):
        self.commands.append(list(cmd))
        if cmd[0] == "bash" and cmd[1].endswith("stage.sh"):
            assert env_extra == {"BW_REVIEW_ROOT": str(self.tmp / "bwcr")}
            assert cmd[2:] == [REPO, "main", "7"]  # the PR number: stage.sh fetches its CURRENT head
            self.out_dir.mkdir(parents=True, exist_ok=True)
            (self.out_dir / "meta.txt").write_text(
                f"repo: {REPO}\nmirror: {self.mirror}\nbase: main\nbase_sha: {BASE_SHA}\n"
                f"merge_base: {self.merge_base}\nhead: {HEAD}\nhead_sha: {self.stage_head}\n")
            (self.out_dir / "diff.patch").write_text(self.diff)
            (self.out_dir / "files.txt").write_text(
                "".join(f"{s}\t{p}\n" for s, p, _ in self.files))
            return 0, f"mirror: {self.mirror}\n{self.out_dir}\n".encode(), b""
        if cmd[0] == "git" and cmd[3] == "log":
            self.log_calls.append(list(cmd))
            if self.real_git:
                return REAL_RUN(cmd, input_bytes, env_extra)
            assert cmd[1:3] == ["-C", self.mirror]
            assert cmd[-1] == f"{self.merge_base}..{self.stage_head}"
            text = "".join("\0".join(r) + "\n" for r in self.log_rows)
            return 0, text.encode(), b""
        if cmd[0] == "git":
            assert cmd[1:4] == ["-C", self.mirror, "show"]
            assert cmd[4].startswith(self.stage_head + ":")
            path = cmd[4].split(":", 1)[1]
            for _, p, body in self.files:
                if p == path:
                    return 0, body, b""
            return 128, b"", b"missing"
        if cmd[0] == "gh" and cmd[1:3] == ["api", "--method"]:
            assert cmd[3] == "POST" and cmd[5:] == ["--input", "-"]
            assert cmd[4] == f"repos/{REPO}/issues/7/comments"
            self.comments.append(json.loads(input_bytes)["body"])
            return 0, b"{}", b""
        if cmd[0] == "gh" and cmd[1:3] == ["api", "--paginate"]:
            assert cmd[3] == f"repos/{REPO}/pulls/7/reviews"
            if self.read_back_rc:
                return self.read_back_rc, b"", b"boom"
            items = self.reviews if self.reviews is not None else [
                {"id": 11, "user": {"login": "someone"}, "commit_id": self.stage_head, "body": "x"},
                {"id": 99, "user": {"login": "github-actions[bot]"}, "commit_id": self.stage_head,
                 "body": "Reviewed by Claude Cloud (posted body)"},
            ]
            return 0, json.dumps(items).encode(), b""
        if cmd[1].endswith("post_review.py"):
            assert cmd[2] == str(self.out_dir / "review.md")
            assert cmd[3:] == ["--pr", "7", "--poster-login", "github-actions[bot]", "--comment-event"]
            self.posted_text = (self.out_dir / "review.md").read_text()
            if self.post_rc == 0:
                (self.out_dir / "github_result.json").write_text(
                    json.dumps({"posted": True, "kind": self.post_kind, "head": self.stage_head}))
            return self.post_rc, b"", self.post_stderr.encode()
        raise AssertionError(cmd)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.write_event(monkeypatch)
    return w


def go(capsys):
    code = review.main(["review.py", "run"])
    return code, capsys.readouterr()


def test_pass_posts_review_and_writes_verdict(world, capsys):
    code, _ = go(capsys)
    assert code == 0
    assert world.posted_text.startswith(
        "Reviewed by Claude Cloud (claude-opus-5-5-served), CI run "
        "https://github.com/blastworksai/tools/actions/runs/555/attempts/2\n")
    assert world.comments == []
    v = json.loads(world.verdict_path.read_text())
    fixture = json.loads((FIXTURES / "verdict.json").read_text())
    assert list(v) == list(fixture)
    assert v["schema"] == 1 and v["repository"] == REPO and v["pr"] == 7
    assert v["base_ref"] == "main" and v["base_sha"] == BASE_SHA and v["head"] == HEAD
    assert v["verdict"] == "PASSED" and v["reason"] == ""
    assert v["model"] == "claude-opus-5-5-served"  # the model the response names
    assert v["run_id"] == 555 and v["run_attempt"] == 2 and v["review_id"] == 99
    assert v["review_body_sha256"] == hashlib.sha256(
        b"Reviewed by Claude Cloud (posted body)").hexdigest()
    assert v["usage"] == {"input_tokens": 1234, "output_tokens": 99}


def test_request_bodies_sent(world, capsys):
    go(capsys)
    assert world.http[0]["url"] == (
        "https://oidc.example/token?x=1&audience=https://api.anthropic.com")
    assert world.http[0]["headers"]["authorization"] == "Bearer OIDC-REQUEST-SECRET"
    exch = world.http[1]
    assert exch["url"] == "https://api.anthropic.com/v1/oauth/token"
    assert exch["body"] == {
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": "JWT-SECRET",
        "federation_rule_id": "id-FEDERATION_RULE_ID", "organization_id": "id-ORGANIZATION_ID",
        "workspace_id": "id-WORKSPACE_ID", "service_account_id": "id-SERVICE_ACCOUNT_ID"}
    count, msg = world.http[2], world.http[3]
    assert count["url"].endswith("/v1/messages/count_tokens")
    assert count["body"]["model"] == "claude-opus-5-5"
    assert msg["headers"]["authorization"] == "Bearer SECRET-ACCESS"
    assert msg["headers"]["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert msg["timeout"] == 600
    body = msg["body"]
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 16000
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"] == {"effort": "high"}
    assert body["fallbacks"] == "default"
    assert body["system"] == review.BRIEF_PATH.read_text()
    user = body["messages"][0]["content"]
    assert "Add helper" in user and "Please review" in user
    assert "+y" in user and "=== FILE a.py" in user and "print(1)" in user
    assert "NOT shown" not in user


def test_rework_records_reason(world, capsys):
    world.model_text = REWORK_TEXT
    code, _ = go(capsys)
    assert code == 0
    v = json.loads(world.verdict_path.read_text())
    assert v["verdict"] == "REWORK NEEDED"
    assert v["reason"] == "the sweep crashes on a None owner"


@pytest.mark.parametrize("status,body", CREDIT)
def test_credit_refusal_comments_and_exits_zero(world, capsys, status, body):
    world.count_reply = (status, body)
    code, out = go(capsys)
    line = "not reviewed: Claude Cloud credit is used up for this cycle"
    assert code == 0
    assert world.comments == [line]
    assert line in out.out and f"::notice::{line}" in out.out
    assert not world.verdict_path.exists() and world.posted_text is None


@pytest.mark.parametrize("status,body", CREDIT)
def test_credit_refusal_on_the_messages_call(world, capsys, status, body):
    world.msg_status, world.msg_body = status, body
    code, out = go(capsys)
    assert code == 0 and world.comments == [review.LINE_CREDIT]
    assert "::notice::" in out.out and not world.verdict_path.exists()


def test_other_http_error_exits_one_without_the_body(world, capsys):
    world.msg_status = 500
    world.msg_body = {"type": "error", "error": {"type": "api_error", "message": "LEAKY-BODY"}}
    code, out = go(capsys)
    assert code == 1
    assert world.comments == ["not reviewed: Anthropic API answered HTTP 500"]
    assert "LEAKY-BODY" not in out.out + out.err and not world.verdict_path.exists()


def test_other_400_is_not_a_credit_refusal(world, capsys):
    world.count_reply = (400, {"type": "error", "error": {
        "type": "invalid_request_error", "message": "messages: bad"}})
    code, _ = go(capsys)
    assert code == 1
    assert world.comments == ["not reviewed: Anthropic API answered HTTP 400"]


def test_no_secret_is_printed(world, capsys):
    world.msg_status = 500
    world.msg_body = {"error": {"message": "x"}}
    _, out = go(capsys)
    text = out.out + out.err + "".join(world.comments)
    for secret in ("SECRET-ACCESS", "JWT-SECRET", "OIDC-REQUEST-SECRET", "ghs_FAKE"):
        assert secret not in text


def test_refusal_stop_reason(world, capsys):
    world.stop_reason = "refusal"
    code, _ = go(capsys)
    assert code == 1
    assert world.comments == ["not reviewed: the model declined to review this change (refusal)"]
    assert world.posted_text is None and not world.verdict_path.exists()


def test_max_tokens_stop(world, capsys):
    world.stop_reason = "max_tokens"
    code, _ = go(capsys)
    assert code == 1
    assert world.comments == ["not reviewed: the review was cut off at the output limit"]
    assert world.posted_text is None and not world.verdict_path.exists()


def test_input_over_limit_spends_nothing(world, capsys):
    world.count_reply = (200, {"input_tokens": 200_001})
    code, _ = go(capsys)
    assert code == 0
    assert world.comments == ["not reviewed: change too large"]
    assert [h["url"] for h in world.message_calls() if h["body"].get("max_tokens")] == []
    assert world.posted_text is None and not world.verdict_path.exists()


def test_input_at_limit_is_reviewed(world, capsys):
    world.count_reply = (200, {"input_tokens": 200_000})
    code, _ = go(capsys)
    assert code == 0 and world.verdict_path.exists()


def test_fork_is_skipped_with_no_staging_and_no_artifact(world, capsys, monkeypatch):
    world.event_pr["head"]["repo"] = {"full_name": "stranger/tools"}
    world.write_event(monkeypatch)
    code, _ = go(capsys)
    assert code == 0
    assert world.comments == ["not reviewed: PR from a fork; ask a seat to review it"]
    assert world.http == [] and not world.verdict_path.exists()
    assert not any(c[0] == "bash" for c in world.commands)


def test_deleted_fork_repo_counts_as_fork(world, capsys, monkeypatch):
    world.event_pr["head"]["repo"] = None
    world.write_event(monkeypatch)
    code, _ = go(capsys)
    assert code == 0 and world.comments == [review.LINE_FORK]


def test_omitted_file_bodies_are_named_in_the_request(world, capsys):
    world.files = [("M", "a.py", b"print(1)\n"), ("A", "logo.png", b"\x89PNG\0\0"),
                   ("A", "big.txt", b"x" * (400 * 1024 + 1)), ("D", "gone.py", b"")]
    go(capsys)
    user = world.message_calls()[-1]["body"]["messages"][0]["content"]
    assert "Changed files whose body is NOT shown" in user
    assert "- logo.png (binary)" in user
    assert "- big.txt (over the 400 KB per-file limit)" in user
    assert "could not observe:" in user
    assert "gone.py" not in user.split("NOT shown")[1]
    assert "=== FILE a.py" in user and "=== FILE logo.png" not in user


def test_could_not_observe_review_posts_as_rework(world, capsys):
    world.files = [("A", "logo.png", b"\x89PNG\0\0")]
    world.model_text = COULD_NOT_OBSERVE_TEXT
    code, _ = go(capsys)
    assert code == 0
    v = json.loads(world.verdict_path.read_text())
    assert v["verdict"] == "REWORK NEEDED" and v["reason"].startswith("could not observe:")


def test_format_fault_is_not_posted(world, capsys):
    world.model_text = "Looks fine to me.\n\nverdict: PASSED\n"
    code, _ = go(capsys)
    assert code == 1
    assert world.comments == ["not reviewed: the review text failed its format check"]
    assert world.posted_text is None and not world.verdict_path.exists()


def test_head_moved_at_staging_reviews_the_staged_head(world, capsys):
    world.stage_head = "c" * 40
    code, _ = go(capsys)
    assert code == 0 and world.comments == []
    assert json.loads(world.verdict_path.read_text())["head"] == "c" * 40


def test_head_moved_reported_by_the_poster(world, capsys):
    world.post_rc = 1
    world.post_stderr = "post_review: head moved: restage and review again"
    code, _ = go(capsys)
    assert code == 0
    assert world.comments == ["not reviewed: the PR head moved"]
    assert not world.verdict_path.exists()


def test_poster_failure_writes_no_verdict(world, capsys):
    world.post_rc = 1
    world.post_stderr = "post_review: refused"
    code, _ = go(capsys)
    assert code == 1
    assert world.comments == ["not reviewed: the review could not be posted"]
    assert not world.verdict_path.exists()


def test_fallback_comment_writes_no_verdict(world, capsys):
    world.post_kind = "comment"
    code, _ = go(capsys)
    assert code == 1 and not world.verdict_path.exists()


def test_read_back_failure_writes_no_verdict(world, capsys):
    world.read_back_rc = 1
    code, _ = go(capsys)
    assert code == 1
    assert world.comments == ["not reviewed: the posted review could not be read back"]
    assert not world.verdict_path.exists()


def test_read_back_ignores_other_logins_and_heads(world, capsys):
    world.reviews = [
        {"id": 1, "user": {"login": "github-actions[bot]"}, "commit_id": "d" * 40, "body": "old"},
        {"id": 2, "user": {"login": "mallory"}, "commit_id": HEAD, "body": "not ours"},
    ]
    code, _ = go(capsys)
    assert code == 1 and not world.verdict_path.exists()


def test_stale_verdict_file_is_replaced_only_on_success(world, capsys):
    world.verdict_path.parent.mkdir(parents=True, exist_ok=True)
    world.verdict_path.write_text("stale")
    world.read_back_rc = 1
    go(capsys)
    assert world.verdict_path.read_text() == "stale"
    world.read_back_rc = 0
    go(capsys)
    assert json.loads(world.verdict_path.read_text())["head"] == HEAD


def test_usage_error():
    assert review.main(["review.py"]) == 2


# --- review routing (COMMANDER-1185): real git repos as the staged mirror ---------------


def make_mirror(tmp: Path, commits: list[tuple[tuple[str, str], tuple[str, str]]]):
    """A real repo with one commit per (author, committer); returns (path, merge_base, head)."""
    repo = tmp / "mirror.git"
    repo.mkdir()
    env_base = {"PATH": "/usr/bin:/bin", "HOME": str(tmp), "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_SYSTEM": "/dev/null"}

    def git(*args, env=None):
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              env={**env_base, **(env or {})}, check=True)
        return done.stdout.strip()

    git("init", "-q")
    ident = {"GIT_AUTHOR_NAME": "Base", "GIT_AUTHOR_EMAIL": "base@x", "GIT_COMMITTER_NAME": "Base",
             "GIT_COMMITTER_EMAIL": "base@x"}
    git("commit", "-q", "--allow-empty", "-m", "base", env=ident)
    base = git("rev-parse", "HEAD")
    for i, (author, committer) in enumerate(commits):
        git("commit", "-q", "--allow-empty", "-m", f"c{i}", env={
            "GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
            "GIT_COMMITTER_NAME": committer[0], "GIT_COMMITTER_EMAIL": committer[1]})
    return str(repo), base, git("rev-parse", "HEAD")


def staged(world, monkeypatch, commits):
    """Stage a real mirror; the event head and the staged head are the real head."""
    world.mirror, world.merge_base, head = make_mirror(world.tmp, commits)
    world.real_git = True
    monkeypatch.setattr(sys.modules[__name__], "HEAD", head)
    world.stage_head = head
    world.event_pr["head"]["sha"] = head
    world.out_dir = world.tmp / "bwcr" / head[:12]
    world.write_event(monkeypatch)
    return head


def token_requested(world):
    return any(h["url"].startswith("https://oidc.example") for h in world.http)


def refused_without_token(world, code, want_code, text):
    assert code == want_code
    assert world.comments == [text]
    assert not token_requested(world) and world.posted_text is None


UNKNOWN = "not reviewed: unknown commit identity on {} ({}); refresh seat-families.json"


def unknown(head_sha, field="author"):
    return UNKNOWN.format(head_sha[:7], field)
CLAUDE_SKIP = "not reviewed: a Claude-family seat (`ClaudeKK`) wrote this PR"


def test_claude_author_skips(world, monkeypatch, capsys):
    staged(world, monkeypatch, [(CLAUDE, CODEX)])
    code, _ = go(capsys)
    refused_without_token(world, code, 0, CLAUDE_SKIP)


def test_claude_committer_only_skips(world, monkeypatch, capsys):
    staged(world, monkeypatch, [(CODEX, CODEX), (CODEX, CLAUDE)])
    code, _ = go(capsys)
    refused_without_token(world, code, 0, CLAUDE_SKIP)


def test_unknown_email_refuses_and_names_the_pair(world, monkeypatch, capsys):
    head = staged(world, monkeypatch, [(("Mallory", "m@evil.example"), CODEX)])
    code, _ = go(capsys)
    refused_without_token(world, code, 1, unknown(head))


def test_registered_email_with_wrong_name_refuses(world, monkeypatch, capsys):
    head = staged(world, monkeypatch, [(("Not Codex", CODEX[1]), CODEX)])
    code, _ = go(capsys)
    refused_without_token(world, code, 1, unknown(head))


def test_web_flow_committer_refuses(world, monkeypatch, capsys):
    head = staged(world, monkeypatch, [(CODEX, ("GitHub", "noreply@github.com"))])
    code, _ = go(capsys)
    refused_without_token(world, code, 1, unknown(head, "committer"))


def test_seat_with_null_family_refuses(world, monkeypatch, capsys):
    head = staged(world, monkeypatch, [(("Commander_Service", "commander@blastworks.local"), CODEX)])
    code, _ = go(capsys)
    refused_without_token(world, code, 1, unknown(head))


def test_unknown_pair_next_to_a_claude_pair_refuses(world, monkeypatch, capsys):
    # the Claude commit is the TIP, so git log visits it first; the older unknown pair must still refuse
    staged(world, monkeypatch, [(("Mallory", "m@evil.example"), CODEX), (CLAUDE, CLAUDE)])
    first = subprocess.run(["git", "-C", world.mirror, "rev-list", "--reverse", "HEAD"],
                           capture_output=True, text=True, check=True).stdout.split()[1]
    code, _ = go(capsys)
    refused_without_token(world, code, 1, unknown(first))


def test_non_claude_seat_is_reviewed_as_today(world, monkeypatch, capsys):
    staged(world, monkeypatch, [(CODEX, CODEX), (GROK, CODEX)])
    world.files = []  # the real mirror holds no a.py; the review itself is not under test
    code, _ = go(capsys)
    assert code == 0 and world.comments == []
    assert token_requested(world) and world.posted_text is not None
    assert world.log_calls[0][4:6] == ["--no-use-mailmap", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce"]


def test_range_of_more_than_100_commits(world, monkeypatch, capsys):
    head = staged(world, monkeypatch,
                  [(CODEX, CODEX)] * 130 + [(("Mallory", "m@evil.example"), CODEX)])
    code, _ = go(capsys)
    # the unknown pair is the LAST of 131 commits, so the whole range was read
    refused_without_token(world, code, 1, unknown(head))


def test_claude_commit_deep_in_a_long_range_skips(world, monkeypatch, capsys):
    staged(world, monkeypatch, [(CLAUDE, CLAUDE)] + [(CODEX, CODEX)] * 120)
    code, _ = go(capsys)
    refused_without_token(world, code, 0, CLAUDE_SKIP)


def test_unreadable_range_refuses(world, monkeypatch, capsys):
    staged(world, monkeypatch, [(CODEX, CODEX)])
    world.merge_base = "d" * 40  # not in the mirror
    code, _ = go(capsys)
    refused_without_token(world, code, 1, review.LINE_RANGE)


def test_missing_merge_base_refuses(world, monkeypatch, capsys):
    staged(world, monkeypatch, [(CODEX, CODEX)])
    world.merge_base = ""
    code, _ = go(capsys)
    refused_without_token(world, code, 1, review.LINE_RANGE)


def test_unreadable_seat_map_refuses(world, monkeypatch, capsys):
    staged(world, monkeypatch, [(CODEX, CODEX)])
    (world.tmp / "seat-families.json").write_text("{")
    code, _ = go(capsys)
    refused_without_token(world, code, 1, review.LINE_MAP)


def _commit_as(world, who, msg):
    subprocess.run(["git", "-C", world.mirror, "commit", "-q", "--allow-empty", "-m", msg],
                   check=True, env={"PATH": "/usr/bin:/bin", "HOME": str(world.tmp),
                                    "GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1],
                                    "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1]})
    return subprocess.run(["git", "-C", world.mirror, "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()


def test_staged_head_wins_unknown_identity_beats_an_old_claude_event_head(world, monkeypatch, capsys):
    """Event head A is a Claude commit; the PR moved to B with an unknown identity before staging."""
    staged(world, monkeypatch, [(CLAUDE, CLAUDE)])
    live = _commit_as(world, ("Mallory", "m@evil.example"), "moved")
    world.stage_head = live  # stage.sh fetched the PR's current head, not the event's
    code, _ = go(capsys)
    refused_without_token(world, code, 1, unknown(live))
    assert world.log_calls[0][-1] == f"{world.merge_base}..{live}"


def test_staged_head_wins_for_routing_diff_reads_and_publish(world, monkeypatch, capsys):
    """Event head A, live head B (both known non-Claude): everything runs on B."""
    staged(world, monkeypatch, [(CODEX, CODEX)])
    live = _commit_as(world, GROK, "moved")
    world.stage_head = live
    code, _ = go(capsys)
    assert code == 0 and world.comments == []
    assert world.log_calls[0][-1] == f"{world.merge_base}..{live}"
    shows = [c for c in world.commands if c[0] == "git" and c[3] == "show"]
    assert shows and all(c[4].startswith(live + ":") for c in shows)
    body = world.message_calls()[-1]["body"]["messages"][0]["content"]
    assert f"at head {live[:12]}" in body
    assert json.loads(world.verdict_path.read_text())["head"] == live


def test_routing_reads_the_staged_range_not_the_live_one(world, monkeypatch, capsys):
    """The mirror holds a later Claude commit past the staged head; only the staged head counts."""
    head = staged(world, monkeypatch, [(CODEX, CODEX)])
    repo = world.mirror
    subprocess.run(["git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "later"],
                   check=True, env={"PATH": "/usr/bin:/bin", "HOME": str(world.tmp),
                                    "GIT_AUTHOR_NAME": CLAUDE[0], "GIT_AUTHOR_EMAIL": CLAUDE[1],
                                    "GIT_COMMITTER_NAME": CLAUDE[0], "GIT_COMMITTER_EMAIL": CLAUDE[1]})
    world.files = []
    code, _ = go(capsys)
    assert code == 0 and world.comments == [] and token_requested(world)
    assert world.log_calls[0][-1].endswith(".." + head)


def test_refusal_never_prints_identity_values(world, monkeypatch, capsys):
    token = "sk-" + "ant-" + "x" * 30
    name = f"[x](http://e.example) <img src=a onerror=b> *_~ ! {token} hunter2 correct horse"
    email = f"a|b@{token}.example"
    head = staged(world, monkeypatch, [((name, email), CODEX)])
    code, out = go(capsys)
    assert code == 1 and not token_requested(world)
    assert world.comments == [unknown(head)] and out.out.strip() == unknown(head)
    for text in (world.comments[0], out.out, out.err):
        for bad in (token, "sk-", "hunter2", "correct horse", "evil", "e.example", name, email):
            assert bad not in text


def test_short_passphrase_in_a_committer_never_printed(world, monkeypatch, capsys):
    head = staged(world, monkeypatch, [(CODEX, ("hunter2 correct horse", "pw@x"))])
    code, out = go(capsys)
    assert code == 1
    assert world.comments == [unknown(head, "committer")]
    for text in (world.comments[0], out.out, out.err):
        assert "hunter2" not in text and "horse" not in text and "pw@x" not in text


def test_claude_skip_names_the_seat_from_the_map_not_the_commit(world, monkeypatch, capsys):
    # a fake map entry whose commit name matches exactly; the line uses the map's name
    staged(world, monkeypatch, [(CLAUDE, CLAUDE)])
    world.write_event(monkeypatch)
    code, out = go(capsys)
    refused_without_token(world, code, 0, CLAUDE_SKIP)
    assert out.out.strip() == CLAUDE_SKIP


@pytest.mark.parametrize("name", ["Bad`Name", "ClaudeKK" + "x" * 33])
def test_claude_skip_prints_no_unsafe_or_long_map_name(world, monkeypatch, capsys, name):
    seats = json.loads(review.SEAT_MAP_PATH.read_text())
    seats["seats"]["claudekk@blastworks.local"]["name"] = name
    review.SEAT_MAP_PATH.write_text(json.dumps(seats))
    staged(world, monkeypatch, [((name, CLAUDE[1]), (name, CLAUDE[1]))])
    code, out = go(capsys)
    line = "not reviewed: a Claude-family seat wrote this PR"
    refused_without_token(world, code, 0, line)
    assert name not in out.out and "`" not in out.out


def test_claude_skip_prints_a_plain_name_of_40_characters(world, monkeypatch, capsys):
    name = "A.b_c-" + "x" * 34
    seats = json.loads(review.SEAT_MAP_PATH.read_text())
    seats["seats"]["claudekk@blastworks.local"]["name"] = name
    review.SEAT_MAP_PATH.write_text(json.dumps(seats))
    staged(world, monkeypatch, [((name, CLAUDE[1]), (name, CLAUDE[1]))])
    code, _ = go(capsys)
    refused_without_token(
        world, code, 0, f"not reviewed: a Claude-family seat (`{name}`) wrote this PR")


def test_verdict_reports_the_staged_base_not_the_event_base(world, monkeypatch, capsys):
    world.event_pr["base"]["sha"] = "d" * 40
    world.write_event(monkeypatch)
    code, _ = go(capsys)
    assert code == 0
    assert json.loads(world.verdict_path.read_text())["base_sha"] == BASE_SHA


def test_pr_into_another_branch_is_not_reviewed(world, monkeypatch, capsys):
    world.event_pr["base"]["ref"] = "release"
    world.write_event(monkeypatch)
    code, _ = go(capsys)
    assert code == 0
    assert world.comments == ["not reviewed: this review runs only for PRs into main"]
    assert world.http == [] and not [c for c in world.commands if c[0] == "bash"]


def test_one_sha_end_to_end(world, monkeypatch, capsys):
    """stage.sh is given the event head; routing reads merge_base..that staged head; the review
    reads the file bodies at the same head."""
    head = staged(world, monkeypatch, [(CODEX, CODEX)])
    code, _ = go(capsys)
    assert code == 0 and world.comments == []
    stage = [c for c in world.commands if c[0] == "bash"]
    assert len(stage) == 1 and stage[0][-1] == "7"
    assert world.log_calls[0][-1] == f"{world.merge_base}..{head}"
    shows = [c for c in world.commands if c[0] == "git" and c[3] == "show"]
    assert shows and all(c[4].startswith(head + ":") for c in shows)


def test_committed_seat_map_is_well_formed():
    data = json.loads((Path(review.__file__).parent / "seat-families.json").read_text())
    assert data["seats"]
    for email, seat in data["seats"].items():
        assert "@" in email and seat["name"] and "family" in seat
