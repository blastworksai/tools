"""The skill was renamed from glitch-idea to idea: the installer carries an old install across, never merging two folders."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock


INSTALLER = Path(__file__).resolve().parents[1] / "install.py"
OLD = "glitch-idea"
NEW = "idea"
METHODS = ("idea-bmad", "idea-fixed-budget", "idea-experiment")


def tree(root):
    """Every path with its content hash (folders as 'dir'), so any change at all shows."""
    out = {}
    for path in sorted(Path(root).rglob("*")):
        out[path.relative_to(root).as_posix()] = "dir" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class RenameBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "local" / NEW
        (self.source / "scripts").mkdir(parents=True)
        (self.source / "SKILL.md").write_text("---\nname: idea\ndescription: Shape new ideas.\n---\nCapture first.\n")
        (self.source / "scripts" / "idea.py").write_text("print('fixture')\n")
        self.methods = self.root / "local" / "methods"
        for name in METHODS:
            skill = self.methods / name
            (skill / "agents").mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: Fixture method skill.\n---\nBody.\n")
            (skill / "agents" / "openai.yaml").write_text("interface:\n  display_name: Fixture\n")
        self.store = self.root / "durable"
        self.store.mkdir()
        (self.store / "state.json").write_text('{"record":"untouched"}\n')
        self.skills = self.root / "skills"
        self.skills.mkdir()
        self.runtime_root = self.root / "runtime"

    def run_install(self, *args, success=True):
        result = subprocess.run([sys.executable, str(INSTALLER), "--source", str(self.source),
                                 "--skills-root", str(self.skills), "--store", str(self.store), *map(str, args)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["ok"], success)
        return payload

    def make_old_install(self, *args):
        """What the old installer left behind: the same files, manifest and config, in a folder named glitch-idea."""
        self.run_install(*args)
        (self.skills / NEW).rename(self.skills / OLD)
        # The old installer predates the sibling skills: only the old folder remains.
        for name in METHODS:
            shutil.rmtree(self.skills / name, ignore_errors=True)
        self.assertTrue((self.skills / OLD / ".glitch-idea-install.json").is_file())

    def assertSiblingsPublished(self):
        for name in METHODS:
            self.assertTrue((self.skills / name / "SKILL.md").is_file(), name)

    def assertNoSiblings(self):
        for name in METHODS:
            self.assertFalse((self.skills / name).exists(), name)


class RenameInstallTests(RenameBase):
    def test_a_fresh_install_goes_into_the_idea_folder(self):
        result = self.run_install()
        self.assertEqual(result["action"], "installed")
        self.assertEqual(result["destination"], str(self.skills / NEW))
        self.assertTrue((self.skills / NEW / "SKILL.md").is_file())
        self.assertFalse((self.skills / OLD).exists())
        self.assertSiblingsPublished()

    def test_b_an_old_install_is_carried_across_and_removed(self):
        self.make_old_install("--runtime-root", self.runtime_root)
        old_config = (self.skills / OLD / "config.json").read_bytes()
        result = self.run_install()
        self.assertEqual(result["action"], "migrated")
        self.assertEqual(result["removed_older_folder"], str(self.skills / OLD))
        self.assertEqual((self.skills / NEW / "config.json").read_bytes(), old_config)
        self.assertEqual(json.loads(old_config)["runtime_root"], str(self.runtime_root))
        self.assertFalse((self.skills / OLD).exists())
        self.assertTrue((self.skills / NEW / ".glitch-idea-install.json").is_file())
        self.assertSiblingsPublished()
        self.assertEqual((self.store / "state.json").read_text(), '{"record":"untouched"}\n')
        again = self.run_install()
        self.assertEqual(again["action"], "unchanged")

    def test_b_a_dry_run_changes_nothing(self):
        self.make_old_install()
        before = tree(self.skills)
        result = self.run_install("--dry-run")
        self.assertEqual(result["action"], "migrated")
        self.assertEqual(tree(self.skills), before)
        self.assertFalse((self.skills / NEW).exists())
        self.assertNoSiblings()

    def test_c_both_folders_present_is_refused_and_nothing_changes(self):
        self.make_old_install()
        self.run_install()  # ... now `idea` exists as well; the old one is put back beside it
        shutil.copytree(self.skills / NEW, self.skills / OLD)
        before = tree(self.skills)
        refused = self.run_install(success=False)
        self.assertIn("exist", refused["error"]["message"])
        self.assertEqual(tree(self.skills), before)

    def test_c_an_unrelated_old_folder_is_left_alone(self):
        (self.skills / OLD).mkdir()
        (self.skills / OLD / "SKILL.md").write_text("Someone else's skill\n")
        before = tree(self.skills / OLD)
        result = self.run_install()
        self.assertEqual(result["action"], "installed")
        self.assertEqual(tree(self.skills / OLD), before)
        self.assertTrue((self.skills / NEW / "SKILL.md").is_file())
        self.assertSiblingsPublished()

    def test_e_the_idea_folder_holding_the_old_manifest_is_recognised(self):
        self.make_old_install()
        shutil.copytree(self.skills / OLD, self.skills / NEW)  # a plain copy; the manifest inside is the old one
        shutil.rmtree(self.skills / OLD)
        result = self.run_install()
        self.assertIn(result["action"], ("unchanged", "upgraded"))
        self.assertTrue((self.skills / NEW / "config.json").is_file())
        self.assertSiblingsPublished()

    def test_a_config_that_will_not_carry_leaves_the_old_folder_untouched(self):
        self.make_old_install()
        (self.skills / OLD / "config.json").unlink()
        before = tree(self.skills)
        self.run_install(success=False)
        self.assertEqual(tree(self.skills), before)
        self.assertFalse((self.skills / NEW).exists())
        self.assertNoSiblings()

    def test_f_a_successful_migration_keeps_the_old_folder_whole_under_the_backups(self):
        self.make_old_install("--runtime-root", self.runtime_root)
        old_tree = tree(self.skills / OLD)
        result = self.run_install()
        self.assertEqual(result["action"], "migrated")
        self.assertEqual(result["removed_older_folder"], str(self.skills / OLD))
        kept = Path(result["older_folder_backup"])
        self.assertFalse((self.skills / OLD).exists())
        self.assertEqual(kept.parent, self.skills / ".glitch-idea-backups")
        self.assertTrue(kept.name.endswith("-from-glitch-idea"))
        self.assertEqual(tree(kept), old_tree)
        self.assertSiblingsPublished()

    def test_f_a_personal_old_install_migrated_with_shared_is_refused(self):
        self.make_old_install()
        before = tree(self.skills)
        refused = self.run_install("--shared", "--account-ports-file", self.root / "ports.json", success=False)
        self.assertIn("personal", refused["error"]["message"])
        self.assertIn("without --shared", refused["error"]["message"])
        self.assertEqual(tree(self.skills), before)
        self.assertFalse((self.skills / NEW).exists())
        self.assertNoSiblings()

    def test_f_a_failed_retire_removes_the_new_folder_and_keeps_the_old_one(self):
        import importlib.util
        self.make_old_install()
        old_tree = tree(self.skills / OLD)
        before = tree(self.skills)
        spec = importlib.util.spec_from_file_location("install_under_test", INSTALLER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        real_rename = Path.rename
        old_folder = self.skills / OLD

        def failing_rename(path, target):
            if Path(path) == old_folder:
                raise OSError(18, "Invalid cross-device link")
            return real_rename(path, target)

        with unittest.mock.patch.object(Path, "rename", failing_rename):
            with self.assertRaises(module.InstallError) as caught:
                module.install(self.source, self.skills, str(self.store))
        self.assertIn("left in place", str(caught.exception))
        self.assertFalse((self.skills / NEW).exists())
        self.assertEqual(tree(old_folder), old_tree)
        after = tree(self.skills)
        extra = {key for key in after if key not in before}
        self.assertTrue(all(key == ".glitch-idea-backups" or key.startswith(".glitch-idea-backups/") for key in extra),
                        "a failed retire leaves nothing behind except the .glitch-idea-backups folder, which the base installer at e558c75 already creates before moving the old folder aside (install.py _install_files creates the backups home before the retire rename), so only that one top-level key is excluded")
        self.assertEqual({key: value for key, value in after.items()
                          if key != ".glitch-idea-backups" and not key.startswith(".glitch-idea-backups/")}, before,
                         "a failed retire leaves nothing behind except the .glitch-idea-backups folder, which the base installer at e558c75 already creates before moving the old folder aside (install.py _install_files creates the backups home before the retire rename), so only that one top-level key is excluded")
        self.assertNoSiblings()
        for name in METHODS:
            self.assertIn(name, str(caught.exception),
                          "a failed retire names each removed fresh sibling in the error, but the empty .glitch-idea-backups folder from the base installer at e558c75 is still excluded above")


@unittest.skipUnless(os.name == "posix", "shared modes are POSIX")
class RenameSharedTests(RenameBase):
    def setUp(self):
        super().setUp()
        os.chmod(self.store, 0o2770)
        self.registry = self.root / "ports.json"
        self.registry.write_text(json.dumps({"schema": 1, "host": "testhost", "seats": {
            "alice": {"browser_port": 41001, "prototype_port": 41002}}}))

    def test_d_a_shared_old_install_is_carried_across_with_its_registry(self):
        self.make_old_install("--shared", "--account-ports-file", self.registry, "--runtime-python", sys.executable)
        old_config = json.loads((self.skills / OLD / "config.json").read_text())
        result = self.run_install("--shared", "--account-ports-file", self.registry, "--runtime-python", sys.executable)
        self.assertEqual(result["action"], "migrated")
        self.assertEqual(result["shared"]["account_ports_file"], str(self.registry))
        self.assertFalse((self.skills / OLD).exists())
        self.assertEqual(json.loads((self.skills / NEW / "config.json").read_text()), old_config)
        self.assertTrue(json.loads((self.skills / NEW / ".glitch-idea-install.json").read_text())["shared"])
        self.assertEqual((self.skills / NEW).stat().st_mode & 0o7777, 0o2750)
        self.assertSiblingsPublished()

    def test_d_the_shared_store_gate_still_applies_and_keeps_the_old_folder(self):
        self.make_old_install("--shared", "--account-ports-file", self.registry, "--runtime-python", sys.executable)
        os.chmod(self.store, 0o700)
        before = tree(self.skills)
        self.run_install("--shared", "--account-ports-file", self.registry, "--runtime-python", sys.executable, success=False)
        self.assertEqual(tree(self.skills), before)
        self.assertFalse((self.skills / NEW).exists())
        self.assertNoSiblings()

    def test_d_a_shared_migration_takes_its_registry_from_the_old_config(self):
        self.make_old_install("--shared", "--account-ports-file", self.registry, "--runtime-python", sys.executable)
        result = self.run_install("--shared", "--runtime-python", sys.executable)
        self.assertEqual(result["action"], "migrated")
        self.assertEqual(result["shared"]["account_ports_file"], str(self.registry))
        self.assertSiblingsPublished()

    def test_f_a_shared_old_install_migrated_without_shared_is_refused(self):
        self.make_old_install("--shared", "--account-ports-file", self.registry, "--runtime-python", sys.executable)
        before = tree(self.skills)
        refused = self.run_install("--runtime-python", sys.executable, success=False)
        self.assertIn("is shared; rerun with --shared", refused["error"]["message"])
        self.assertEqual(tree(self.skills), before)
        self.assertFalse((self.skills / NEW).exists())
        self.assertNoSiblings()


OLD_INSTALLER_REF = "c18e08f:skills/glitch-idea/install.py"
REPO = Path(__file__).resolve().parents[3]


def old_installer_text():
    """The installer as it shipped before the rename, read from git (read-only); None says why it cannot be had."""
    import shutil as sh
    if sh.which("git") is None:
        return None, "git is not available"
    done = subprocess.run(["git", "-C", str(REPO), "show", OLD_INSTALLER_REF], capture_output=True, text=True)
    if done.returncode != 0:
        return None, "the old installer %s cannot be read from git: %s" % (OLD_INSTALLER_REF, done.stderr.strip()[:200])
    return done.stdout, None


class RealOldInstallerTests(RenameBase):
    """The old install is made by the real OLD install.py, not by the new one plus a rename."""

    def setUp(self):
        super().setUp()
        text, why = old_installer_text()
        if text is None:
            self.skipTest(why)
        self.old_installer = self.root / "old" / "install.py"
        self.old_installer.parent.mkdir()
        self.old_installer.write_text(text)
        # The old installer's default destination is <skills_root>/glitch-idea; its source folder was named glitch-idea.
        self.old_source = self.root / "oldlocal" / OLD
        (self.old_source / "scripts").mkdir(parents=True)
        (self.old_source / "SKILL.md").write_text("---\nname: glitch-idea\ndescription: Shape new ideas.\n---\nCapture first.\n")
        (self.old_source / "scripts" / "idea.py").write_text("print('fixture')\n")

    def real_old_install(self, *args):
        done = subprocess.run([sys.executable, str(self.old_installer), "--source", str(self.old_source),
                               "--skills-root", str(self.skills), "--store", str(self.store), *map(str, args)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout)["destination"], str(self.skills / OLD))
        self.assertFalse((self.skills / NEW).exists())

    def test_real_old_installer_install_is_migrated(self):
        self.real_old_install("--runtime-root", self.runtime_root)
        old_config = (self.skills / OLD / "config.json").read_bytes()
        result = self.run_install("--runtime-root", self.runtime_root)
        self.assertEqual(result["action"], "migrated")
        self.assertEqual((self.skills / NEW / "config.json").read_bytes(), old_config)
        self.assertFalse((self.skills / OLD).exists())
        manifest = json.loads((self.skills / NEW / ".glitch-idea-install.json").read_text())
        self.assertEqual((manifest["product"], manifest["format_version"]), ("glitch-idea-personal", 1))
        self.assertEqual((self.store / "state.json").read_text(), '{"record":"untouched"}\n')
        self.assertSiblingsPublished()
        self.assertEqual(self.run_install("--runtime-root", self.runtime_root)["action"], "unchanged")

    @unittest.skipUnless(os.name == "posix", "shared modes are POSIX")
    def test_real_old_installer_shared_install_is_migrated(self):
        os.chmod(self.store, 0o2770)
        registry = self.root / "ports.json"
        registry.write_text(json.dumps({"schema": 1, "host": "testhost", "seats": {
            "alice": {"browser_port": 41001, "prototype_port": 41002}}}))
        flags = ("--shared", "--account-ports-file", registry, "--runtime-python", sys.executable)
        self.real_old_install(*flags)
        old_config = (self.skills / OLD / "config.json").read_bytes()
        result = self.run_install(*flags)
        self.assertEqual(result["action"], "migrated")
        self.assertEqual((self.skills / NEW / "config.json").read_bytes(), old_config)
        self.assertFalse((self.skills / OLD).exists())
        self.assertTrue(json.loads((self.skills / NEW / ".glitch-idea-install.json").read_text())["shared"])
        self.assertEqual((self.skills / NEW).stat().st_mode & 0o7777, 0o2750)
        self.assertSiblingsPublished()
        self.assertEqual(self.run_install(*flags)["action"], "unchanged")


if __name__ == "__main__":
    unittest.main()
