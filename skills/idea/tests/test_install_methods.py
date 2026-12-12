"""The installer publishes the three method skills beside idea, and idea last."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


INSTALLER = Path(__file__).resolve().parents[1] / "install.py"
METHODS = ("idea-bmad", "idea-fixed-budget", "idea-experiment")


def load_installer(name):
    spec = importlib.util.spec_from_file_location(name, INSTALLER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MethodsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.local = self.root / "local"
        self.source = self.local / "idea"
        (self.source / "scripts").mkdir(parents=True)
        (self.source / "SKILL.md").write_text(
            "---\nname: idea\ndescription: Shape new ideas.\n---\nCapture first.\n")
        (self.source / "scripts" / "idea.py").write_text("print('fixture')\n")
        self.store = self.local / "ideas"
        self.store.mkdir()
        (self.local / "config.json").write_text(json.dumps({"store_path": "ideas"}))
        self.methods = self.local / "methods"
        for name in METHODS:
            skill = self.methods / name
            (skill / "agents").mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: Fixture method skill.\n---\nBody.\n")
            (skill / "agents" / "openai.yaml").write_text("interface:\n  display_name: Fixture\n")
        self.skills = self.root / "personal" / "skills"

    def run_install(self, *args, success=True):
        result = subprocess.run([
            sys.executable, str(INSTALLER), "--source", str(self.source),
            "--skills-root", str(self.skills), *args,
        ], capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["ok"], success)
        return payload

    def snapshot(self):
        return {str(p.relative_to(self.skills)): p.read_bytes()
                for p in self.skills.rglob("*") if p.is_file()} if self.skills.exists() else None


class MethodPublishTests(MethodsBase):
    def test_fresh_install_publishes_all_four_with_idea_last(self):
        result = self.run_install()
        self.assertEqual(result["action"], "installed")
        self.assertEqual(result["destinations"],
                         [str(self.skills / name) for name in (*METHODS, "idea")])
        self.assertEqual(set(result["skills"]), {*METHODS, "idea"})
        for name in (*METHODS, "idea"):
            self.assertEqual(result["skills"][name]["action"], "installed")
            self.assertEqual(result["skills"][name]["destination"], str(self.skills / name))
        for name in METHODS:
            destination = self.skills / name
            self.assertEqual((destination / "SKILL.md").read_bytes(),
                             (self.methods / name / "SKILL.md").read_bytes())
            self.assertEqual((destination / "agents" / "openai.yaml").read_bytes(),
                             (self.methods / name / "agents" / "openai.yaml").read_bytes())
            marker = json.loads((destination / ".glitch-idea-install.json").read_text())
            self.assertEqual(marker["product"], "glitch-idea-personal")
            self.assertEqual(marker["format_version"], 1)
            self.assertNotIn("config.json", [p.name for p in destination.iterdir()])
        self.assertTrue((self.skills / "idea" / "config.json").is_file())

    def test_repeat_install_leaves_all_four_unchanged(self):
        self.run_install()
        result = self.run_install()
        self.assertEqual(result["action"], "unchanged")
        for name in (*METHODS, "idea"):
            self.assertEqual(result["skills"][name]["action"], "unchanged")
        self.assertFalse((self.skills / ".glitch-idea-backups").exists())

    def test_dry_run_lists_all_four_and_writes_nothing(self):
        result = self.run_install("--dry-run")
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["destinations"],
                         [str(self.skills / name) for name in (*METHODS, "idea")])
        self.assertEqual(set(result["skills"]), {*METHODS, "idea"})
        self.assertFalse(self.skills.exists())

    def test_occupied_later_sibling_refuses_with_nothing_published(self):
        self.run_install()
        (self.skills / "idea-experiment" / ".glitch-idea-install.json").unlink()
        before = self.snapshot()
        old_idea = (self.skills / "idea" / "SKILL.md").read_bytes()
        (self.source / "SKILL.md").write_text("---\nname: idea\ndescription: Updated.\n---\nNew.\n")
        error = self.run_install(success=False)["error"]
        self.assertIn("idea-experiment", error["message"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.skills / "idea" / "SKILL.md").read_bytes(), old_idea)
        self.assertFalse((self.skills / ".glitch-idea-backups").exists())

    def test_symlinked_sibling_destination_refuses_with_nothing_published(self):
        self.skills.mkdir(parents=True)
        target = self.root / "elsewhere"
        target.mkdir()
        (self.skills / "idea-bmad").symlink_to(target, target_is_directory=True)
        error = self.run_install(success=False)["error"]
        self.assertIn("symlink", error["message"])
        self.assertTrue((self.skills / "idea-bmad").is_symlink())
        self.assertFalse((self.skills / "idea").exists())
        self.assertFalse((self.skills / "idea-fixed-budget").exists())
        self.assertFalse((self.skills / "idea-experiment").exists())

    def test_sibling_name_mismatch_refuses_before_any_publish(self):
        (self.methods / "idea-fixed-budget" / "SKILL.md").write_text(
            "---\nname: idea\ndescription: Wrong folder.\n---\nBody.\n")
        error = self.run_install(success=False)["error"]
        self.assertIn("idea-fixed-budget", error["message"])
        self.assertFalse(self.skills.exists())

    def test_upgrade_where_sibling_publish_fails_leaves_old_idea(self):
        self.run_install()
        old = (self.skills / "idea" / "SKILL.md").read_bytes()
        (self.source / "SKILL.md").write_text("---\nname: idea\ndescription: Updated.\n---\nNew.\n")
        module = load_installer("installer_methods_patch")
        real = module._install_sibling_files
        calls = []

        def flaky(name, *args, **kwargs):
            calls.append(name)
            if len(calls) == 2:
                raise module.InstallError("simulated sibling publish failure")
            return real(name, *args, **kwargs)

        with mock.patch.object(module, "_install_sibling_files", side_effect=flaky):
            with self.assertRaises(module.InstallError) as caught:
                module.install(self.source, self.skills)
        self.assertIn("simulated sibling publish failure", str(caught.exception))
        self.assertEqual(calls, ["idea-bmad", "idea-fixed-budget"])
        self.assertEqual((self.skills / "idea" / "SKILL.md").read_bytes(), old)

    def test_failed_idea_publish_removes_fresh_siblings_and_names_them(self):
        module = load_installer("installer_methods_idea_fails")
        with mock.patch.object(module, "_publish",
                               side_effect=module.InstallError("simulated idea publish failure")):
            with self.assertRaises(module.InstallError) as caught:
                module.install(self.source, self.skills)
        message = str(caught.exception)
        self.assertIn("simulated idea publish failure", message)
        for name in METHODS:
            self.assertIn(name, message)
            self.assertFalse((self.skills / name).exists(), name)
        self.assertFalse((self.skills / "idea").exists())

    def test_failed_idea_publish_keeps_an_upgraded_sibling_and_says_so(self):
        self.run_install()
        (self.methods / "idea-bmad" / "agents" / "openai.yaml").write_text(
            "interface:\n  display_name: Changed\n")
        module = load_installer("installer_methods_idea_fails_upgraded")
        with mock.patch.object(module, "_publish",
                               side_effect=module.InstallError("simulated idea publish failure")):
            with self.assertRaises(module.InstallError) as caught:
                module.install(self.source, self.skills)
        message = str(caught.exception)
        self.assertIn("simulated idea publish failure", message)
        self.assertIn("idea-bmad", message)
        self.assertIn("kept", message)
        self.assertTrue((self.skills / "idea-bmad" / "SKILL.md").is_file())
        self.assertEqual((self.skills / "idea-bmad" / "agents" / "openai.yaml").read_text(),
                         "interface:\n  display_name: Changed\n")
        self.assertTrue((self.skills / "idea-fixed-budget" / "SKILL.md").is_file())
        self.assertTrue((self.skills / "idea-experiment" / "SKILL.md").is_file())

    @unittest.skipUnless(os.name == "posix", "shared modes are POSIX")
    def test_shared_mode_covers_the_siblings(self):
        registry = self.root / "ports.json"
        registry.write_text(json.dumps({"schema": 1, "host": "testhost",
                                        "seats": {"alice": {"browser_port": 41001,
                                                             "prototype_port": 41002}}}))
        os.chmod(self.store, 0o2770)
        result = self.run_install("--shared", "--account-ports-file", str(registry))
        self.assertEqual(result["action"], "installed")
        group = self.skills.stat().st_gid
        for name in (*METHODS, "idea"):
            destination = self.skills / name
            self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o2750)
            self.assertEqual(destination.stat().st_gid, group)
            files = [p for p in destination.rglob("*") if p.is_file()]
            self.assertTrue(files)
            self.assertEqual({oct(stat.S_IMODE(p.stat().st_mode)) for p in files}, {oct(0o640)})
            marker = json.loads((destination / ".glitch-idea-install.json").read_text())
            self.assertTrue(marker["shared"])
        again = self.run_install("--shared", "--account-ports-file", str(registry))
        self.assertEqual(again["action"], "unchanged")
        for name in (*METHODS, "idea"):
            self.assertEqual(again["skills"][name]["action"], "unchanged")
        target = self.skills / "idea-fixed-budget" / "SKILL.md"
        os.chmod(target, 0o600)
        repaired = self.run_install("--shared", "--account-ports-file", str(registry))
        self.assertEqual(repaired["skills"]["idea-fixed-budget"]["action"], "repaired")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)


if __name__ == "__main__":
    unittest.main()
