"""Fresh-directory, fresh-process installation lifecycle and failure checks."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import installation_manager as manager
import suite_manager as suite

SCRIPT = Path(manager.__file__)


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="xb-install-receiver-")
        # macOS exposes its temporary directory through /var -> /private/var.
        # Fixtures use physical paths, matching the production path contract.
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "source with spaces"
        self.host = self.root / "host" / "skills"
        self.host.parent.mkdir()
        self.record = self.root / "configuration" / "installation.json"
        self.make_source(self.source)

    def tearDown(self):
        self.temp.cleanup()

    def make_source(self, root, version="1.0.0"):
        for name in ("xbskill", "xb-update"):
            folder = root / name
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Fixture\n---\n", encoding="utf-8")
        (root / "xbskill/VERSION").write_text(version, encoding="utf-8")
        suite.write_manifest(root)

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--registry", str(self.record), *map(str, args)], cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def register(self):
        return self.cli("register", "--source", self.source, "--host-root", f"Test={self.host}", "--yes")

    def test_first_install_refresh_and_idempotence(self):
        self.register()
        self.cli("status", ok=False)
        self.cli("sync", "--yes")
        self.cli("status")
        before = self.record.read_bytes()
        self.cli("sync", "--yes")
        self.assertEqual(before, self.record.read_bytes())
        (self.source / "xb-update/SKILL.md").write_text("new instruction", encoding="utf-8")
        self.cli("status", ok=False)
        suite.write_manifest(self.source)
        self.cli("status", ok=False)
        self.cli("sync", "--yes")
        self.assertEqual((self.host / "xb-update/SKILL.md").read_text(), "new instruction")

    def test_real_and_foreign_conflicts_preserved(self):
        self.host.mkdir()
        shutil.copytree(self.source / "xbskill", self.host / "xbskill")
        self.register()
        self.cli("sync", "--yes", ok=False)
        self.assertFalse((self.host / "xb-update").exists())
        self.assertTrue((self.host / "xbskill/SKILL.md").is_file())

    def test_foreign_link_and_parent_escape(self):
        other = self.root / "foreign"
        other.mkdir()
        self.host.mkdir()
        manager.make_link(other, self.host / "xb-update")
        self.register()
        self.cli("sync", "--yes", ok=False)
        self.assertEqual((self.host / "xb-update").resolve(), other)
        redirected = self.root / "redirected"
        manager.make_link(other, redirected)
        self.cli("register", "--source", self.source, "--host-root", f"Bad={redirected / 'skills'}", "--yes", ok=False)

    def test_retirement_only_removes_owned_links(self):
        self.register()
        self.cli("sync", "--yes")
        shutil.rmtree(self.source / "xb-update")
        suite.write_manifest(self.source)
        self.cli("sync", "--yes")
        self.assertFalse(os.path.lexists(self.host / "xb-update"))
        self.assertTrue((self.source / "xbskill").exists())
        self.assertTrue(list(self.record.parent.glob("installation-backups/*/*xb-update")))

    def test_replaced_retired_entry_is_preserved(self):
        self.register()
        self.cli("sync", "--yes")
        entry = self.host / "xb-update"
        entry.unlink() if entry.is_symlink() else os.rmdir(entry)
        entry.mkdir()
        (entry / "LOCAL-note.md").write_text("keep", encoding="utf-8")
        shutil.rmtree(self.source / "xb-update")
        suite.write_manifest(self.source)
        self.cli("sync", "--yes", ok=False)
        self.assertEqual((entry / "LOCAL-note.md").read_text(), "keep")

    def test_shared_root_does_not_modify_source(self):
        manager.make_link(self.source, self.host)
        before = suite.current_manifest(self.source)
        self.register()
        self.cli("sync", "--yes")
        self.assertEqual(before, suite.current_manifest(self.source))

    def test_missing_record_and_retargeting_rejected(self):
        self.cli("status", ok=False)
        self.register()
        old = self.record.read_bytes()
        other = self.root / "other"
        self.make_source(other)
        self.cli("register", "--source", other, "--host-root", f"Test={self.host}", "--yes", ok=False)
        self.assertEqual(old, self.record.read_bytes())
        data = json.loads(old)
        data["roots"][0]["owned"] = ["../escape"]
        self.record.write_text(json.dumps(data), encoding="utf-8")
        self.cli("sync", "--yes", ok=False)

    def test_mid_sync_failure_rolls_back_links_and_record(self):
        self.register()
        before = self.record.read_bytes()
        original_link = manager.make_link
        calls = []
        def failing(target, entry):
            calls.append(entry)
            if len(calls) == 2:
                raise OSError("injected link failure")
            original_link(target, entry)
        with patch.object(manager, "make_link", failing):
            with self.assertRaises(OSError):
                manager.sync(self.record, manager.load(self.record))
        self.assertEqual(before, self.record.read_bytes())
        self.assertFalse(os.path.lexists(self.host / "xb-update"))
        self.assertFalse(os.path.lexists(self.host / "xbskill"))
        self.assertTrue(list(self.record.parent.glob("installation-backups/*/failure.json")))

    def test_update_calls_real_updater_and_preserves_local_patch(self):
        # Use the complete shipped suite for an actual update + suite validation.
        shutil.rmtree(self.source)
        shutil.copytree(SCRIPT.parents[2], self.source)
        suite.write_manifest(self.source)
        self.register()
        self.cli("sync", "--yes")
        (self.source / "xb-update/LOCAL-note.md").write_text("keep", encoding="utf-8")
        incoming = self.root / "official candidate"
        shutil.copytree(self.source, incoming)
        (incoming / "xbskill/VERSION").write_text("1.28.0", encoding="utf-8")
        suite.write_manifest(incoming)
        self.cli("update", "--source", incoming, "--backup", self.root / "backup", "--yes")
        self.assertEqual((self.host / "xbskill/VERSION").read_text(), "1.28.0")
        self.assertEqual((self.source / "xb-update/LOCAL-note.md").read_text(), "keep")
        self.cli("status")

    def test_update_sync_failure_restores_source(self):
        self.register()
        self.cli("sync", "--yes")
        incoming = self.root / "incoming"
        self.make_source(incoming, "2.0.0")
        old = suite.current_manifest(self.source)
        with patch.object(suite, "validate", return_value=0), patch.object(manager, "sync", side_effect=OSError("injected final verification failure")):
            with self.assertRaises(OSError):
                manager.update(self.record, incoming, self.root / "rollback", [])
        self.assertEqual(old, suite.current_manifest(self.source))
        self.cli("status")

    def test_existing_backup_cannot_remove_local_patch(self):
        self.register()
        self.cli("sync", "--yes")
        backup = self.root / "old backup"
        shutil.copytree(self.source, backup)
        note = self.source / "xb-update/LOCAL-note.md"
        note.write_text("must survive", encoding="utf-8")
        incoming = self.root / "candidate"
        self.make_source(incoming, "2.0.0")
        self.cli("update", "--source", incoming, "--backup", backup, "--yes", ok=False)
        self.assertEqual(note.read_text(), "must survive")
        self.cli("status")

    def test_incomplete_backup_cannot_replace_source(self):
        self.register()
        self.cli("sync", "--yes")
        note = self.source / "xb-update/LOCAL-note.md"
        note.write_text("must survive", encoding="utf-8")
        incoming = self.root / "candidate"
        self.make_source(incoming, "2.0.0")
        backup = self.root / "partial backup"
        def partial_copy(*args):
            shutil.copytree(self.source, backup, ignore=shutil.ignore_patterns("LOCAL-*"))
            raise OSError("injected backup copy failure")
        with patch.object(suite, "copy_suite", partial_copy):
            with self.assertRaisesRegex(ValueError, "Backup incomplete"):
                manager.update(self.record, incoming, backup, [])
        self.assertEqual(note.read_text(), "must survive")
        self.cli("status")

    def test_explicit_missing_file_repair_reaches_updater(self):
        self.register()
        self.cli("sync", "--yes")
        incoming = self.root / "candidate"
        self.make_source(incoming, "2.0.0")
        (self.source / "xb-update/SKILL.md").unlink()
        with patch.object(suite, "validate", return_value=0):
            manager.update(self.record, incoming, self.root / "repair backup", ["xb-update/SKILL.md"])
        self.assertTrue((self.host / "xb-update/SKILL.md").is_file())
        self.cli("status")

    def test_discovery_and_absent_host_are_read_only(self):
        before = set(self.root.rglob("*"))
        self.cli("discover", "--home", self.root)
        self.assertEqual(before, set(self.root.rglob("*")))
        self.cli("register", "--source", self.source, "--host-root", f"Missing={self.root / 'absent/skills'}", "--yes", ok=False)
        self.assertFalse((self.root / "absent").exists())

    def test_codex_first_install_initializes_common_root(self):
        (self.root / ".codex").mkdir()
        result = json.loads(self.cli("discover", "--home", self.root).stdout)
        common = self.root / ".agents/skills"
        self.assertIn(str(common), [item["path"] for item in result["candidates"]])
        self.assertFalse(common.exists())
        self.cli("register", "--source", self.source, "--host-root", f"Agents={common}", "--yes")
        self.cli("sync", "--yes")
        self.assertEqual((common / "xbskill").resolve(), self.source / "xbskill")


if __name__ == "__main__":
    unittest.main(verbosity=2)
