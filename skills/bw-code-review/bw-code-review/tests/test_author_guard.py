"""Tests for author_guard.py. Each test copies the scripts into a temp folder so that
config.json (read next to the script) can be written freely. No network."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
SHA = "0123456789abcdef0123456789abcdef01234567"


class Rig:
    def __init__(self, tmp: Path) -> None:
        self.skill = tmp / "skill"
        self.skill.mkdir()
        for name in ("author_guard.py", "check_review.py"):
            shutil.copy(HERE / name, self.skill / name)
        self.out = tmp / "OUT"
        self.out.mkdir()
        self.marks = tmp / "marks"
        self.marks.mkdir()

    def config(self, **cfg: object) -> None:
        (self.skill / "config.json").write_text(json.dumps(cfg))

    def meta(self) -> None:
        (self.out / "meta.txt").write_text(
            f"mirror: /srv/mirror\nrepo: octocat/hello-world\nhead_sha: {SHA}\n"
        )

    def guard(self, code: int = 0, text: str = "guard says hi\n", name: str = "g") -> list[str]:
        """An argv head that records its arguments, prints text and exits with code."""
        script = self.marks / f"{name}.py"
        script.write_text(
            "import json, sys\n"
            f"json.dump(sys.argv[1:], open({str(self.marks / (name + '.json'))!r}, 'w'))\n"
            f"sys.stdout.write({text!r})\n"
            f"sys.exit({code})\n"
        )
        return [sys.executable, str(script)]

    def recorded(self, name: str = "g") -> list[str] | None:
        path = self.marks / f"{name}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def run(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(self.skill / "author_guard.py"), str(self.out), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )


@pytest.fixture()
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def test_no_config_prints_none_configured(rig: Rig) -> None:
    proc = rig.run()
    assert proc.returncode == 0 and "author guard: none configured" in proc.stdout


def test_config_without_the_key_prints_none_configured(rig: Rig) -> None:
    rig.config(github_posting=False)
    proc = rig.run()
    assert proc.returncode == 0 and "author guard: none configured" in proc.stdout


def test_none_configured_does_not_need_meta(rig: Rig) -> None:
    rig.config(author_guard_timeout_s=5)
    assert rig.run().returncode == 0


@pytest.mark.parametrize("child,expected", [(0, 0), (3, 3), (2, 2), (7, 2), (1, 2)])
def test_child_exit_maps_to_0_3_2(rig: Rig, child: int, expected: int) -> None:
    rig.meta()
    rig.config(author_guard_command=rig.guard(code=child))
    proc = rig.run()
    assert proc.returncode == expected, proc.stderr
    assert proc.stdout == "guard says hi\n"


def test_placeholders_are_substituted(rig: Rig) -> None:
    rig.meta()
    rig.config(
        author_guard_command=[
            *rig.guard(),
            "{out}", "{meta}", "{mirror}", "{repo}", "{head}", "{signer}", "{pr}",
            "x-{repo}-{pr}", "{unknown}",
        ]
    )
    proc = rig.run("--signer", "bot", "--pr", "12")
    assert proc.returncode == 0, proc.stderr
    assert rig.recorded() == [
        str(rig.out), str(rig.out / "meta.txt"), "/srv/mirror", "octocat/hello-world", SHA,
        "bot", "12", "x-octocat/hello-world-12", "{unknown}",
    ]


def test_signer_and_pr_default_to_empty(rig: Rig) -> None:
    rig.meta()
    rig.config(author_guard_command=[*rig.guard(), "{signer}", "{pr}"])
    assert rig.run().returncode == 0
    assert rig.recorded() == ["", ""]


def test_missing_binary_is_could_not_observe(rig: Rig) -> None:
    rig.meta()
    rig.config(author_guard_command=[str(rig.marks / "no-such-binary")])
    proc = rig.run()
    assert proc.returncode == 2 and "failed to start" in proc.stderr


def test_timeout_kills_the_group_and_exits_2(rig: Rig) -> None:
    rig.meta()
    marker = rig.marks / "grandchild-survived"
    script = rig.marks / "slow.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', "
        f"\"import time; time.sleep(2); open({str(marker)!r}, 'w').write('x')\"])\n"
        "time.sleep(30)\n"
    )
    rig.config(author_guard_command=[sys.executable, str(script)], author_guard_timeout_s=0.5)
    proc = rig.run()
    assert proc.returncode == 2 and "timed out" in proc.stderr
    time.sleep(3)
    assert not marker.exists()


def test_missing_meta_is_could_not_observe(rig: Rig) -> None:
    rig.config(author_guard_command=rig.guard())
    proc = rig.run()
    assert proc.returncode == 2 and "meta.txt" in proc.stderr
    assert rig.recorded() is None


@pytest.mark.parametrize(
    "cfg,key",
    [
        ({"author_guard_command": "echo hi"}, "author_guard_command"),
        ({"author_guard_command": []}, "author_guard_command"),
        ({"author_guard_command": ["a", 3]}, "author_guard_command"),
        ({"author_guard_command": ["a"], "author_guard_timeout_s": 0}, "author_guard_timeout_s"),
        ({"author_guard_command": ["a"], "author_guard_timeout_s": "5"}, "author_guard_timeout_s"),
        ({"author_guard_command": ["a"], "author_guard_timeout_s": True}, "author_guard_timeout_s"),
    ],
)
def test_wrong_types_refuse_with_exit_1(rig: Rig, cfg: dict, key: str) -> None:
    rig.meta()
    rig.config(**cfg)
    proc = rig.run()
    assert proc.returncode == 1 and key in proc.stderr


def test_bad_json_config_refuses(rig: Rig) -> None:
    (rig.skill / "config.json").write_text("{nope")
    assert rig.run().returncode == 1


def test_config_flag_points_at_another_file(rig: Rig) -> None:
    rig.meta()
    other = rig.marks / "other.json"
    other.write_text(json.dumps({"author_guard_command": rig.guard(code=3)}))
    proc = rig.run("--config", str(other))
    assert proc.returncode == 3
