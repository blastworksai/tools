"""Tests for language_skills.py. Each test drives the real script by subprocess with
--config pointing at a temp file and a temp OUT folder. No network."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "language_skills.py"


def run(tmp_path: Path, files: str | None, config: object = None, raw_config: str | None = None):
    out = tmp_path / "out"
    out.mkdir()
    if files is not None:
        (out / "files.txt").write_text(files, encoding="utf-8")
    cmd = [sys.executable, "-I", str(SCRIPT), str(out)]
    if config is not None or raw_config is not None:
        cfg = tmp_path / "cfg.json"
        cfg.write_text(raw_config if raw_config is not None else json.dumps(config), encoding="utf-8")
        cmd += ["--config", str(cfg)]
    else:
        cmd += ["--config", str(tmp_path / "absent.json")]
    return subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)


def lines(proc) -> list[str]:
    return proc.stdout.splitlines()


MAP = {"language_skills": {"*.py": ["py/a.md", "py/b.md"], "*.sql": ["sql/s.md"]}}


def test_no_config_prints_nothing(tmp_path):
    proc = run(tmp_path, "M\tapp.py\n")
    assert proc.returncode == 0 and proc.stdout == ""


def test_config_without_map_prints_nothing(tmp_path):
    proc = run(tmp_path, "M\tapp.py\n", {"other": 1})
    assert proc.returncode == 0 and proc.stdout == ""


def test_empty_files_prints_nothing(tmp_path):
    proc = run(tmp_path, "", MAP)
    assert proc.returncode == 0 and proc.stdout == ""


def test_missing_files_txt_exits_1(tmp_path):
    proc = run(tmp_path, None, MAP)
    assert proc.returncode == 1 and "files.txt" in proc.stderr


def test_no_match_prints_nothing(tmp_path):
    proc = run(tmp_path, "M\tREADME.md\n", MAP)
    assert proc.returncode == 0 and proc.stdout == ""


def test_basename_match(tmp_path):
    proc = run(tmp_path, "M\tdeep/dir/app.py\n", MAP)
    assert proc.returncode == 0 and lines(proc) == ["py/a.md", "py/b.md"]


def test_path_match(tmp_path):
    cfg = {"language_skills": {"migrations/*.sql": ["sql/m.md"]}}
    hit = run(tmp_path, "A\tmigrations/001.sql\n", cfg)
    assert lines(hit) == ["sql/m.md"]
    other = tmp_path / "two"
    other.mkdir()
    miss = run(other, "A\tqueries/001.sql\n", cfg)
    assert miss.returncode == 0 and miss.stdout == ""


def test_deleted_file_skipped(tmp_path):
    proc = run(tmp_path, "D\told.py\nM\tq.sql\n", MAP)
    assert lines(proc) == ["sql/s.md"]


def test_deleted_only_prints_nothing(tmp_path):
    proc = run(tmp_path, "D\told.py\n", MAP)
    assert proc.returncode == 0 and proc.stdout == ""


def test_rename_uses_new_path(tmp_path):
    proc = run(tmp_path, "R100\told.py\tnew.sql\n", MAP)
    assert lines(proc) == ["sql/s.md"]


def test_copy_uses_new_path(tmp_path):
    proc = run(tmp_path, "C75\told.py\tcopy.sql\n", MAP)
    assert lines(proc) == ["sql/s.md"]


def test_dedup_across_patterns(tmp_path):
    cfg = {"language_skills": {"*.py": ["x.md", "y.md"], "*.pyi": ["y.md", "z.md"]}}
    proc = run(tmp_path, "M\ta.py\nM\tb.pyi\nM\tc.py\n", cfg)
    assert lines(proc) == ["x.md", "y.md", "z.md"]


def test_order_follows_map_not_files(tmp_path):
    proc = run(tmp_path, "M\tq.sql\nM\tapp.py\n", MAP)
    assert lines(proc) == ["py/a.md", "py/b.md", "sql/s.md"]


def test_blank_lines_ignored(tmp_path):
    proc = run(tmp_path, "\nM\tapp.py\n\n", MAP)
    assert lines(proc) == ["py/a.md", "py/b.md"]


def test_non_list_value_refused(tmp_path):
    proc = run(tmp_path, "M\tapp.py\n", {"language_skills": {"*.py": "py/a.md"}})
    assert proc.returncode == 1 and "language_skills" in proc.stderr and proc.stdout == ""


def test_non_object_map_refused(tmp_path):
    proc = run(tmp_path, "M\tapp.py\n", {"language_skills": ["*.py"]})
    assert proc.returncode == 1 and "language_skills" in proc.stderr


def test_non_string_item_refused(tmp_path):
    proc = run(tmp_path, "M\tapp.py\n", {"language_skills": {"*.py": [1]}})
    assert proc.returncode == 1 and "language_skills" in proc.stderr


def test_bad_json_refused(tmp_path):
    proc = run(tmp_path, "M\tapp.py\n", raw_config="{not json")
    assert proc.returncode == 1


def test_config_not_object_refused(tmp_path):
    proc = run(tmp_path, "M\tapp.py\n", raw_config="[]")
    assert proc.returncode == 1
