import json
import tempfile
import unittest
from pathlib import Path

from stock_pick_lab.setup import AGENTS, RULE, setup, setup_skill


class SetupTests(unittest.TestCase):
    def test_previous_project_instructions_can_upgrade_without_altering_other_text(self):
        from stock_pick_lab.setup import _LEGACY_RULE

        original = b"Project rules\r\n"
        self.path.write_bytes(original)
        setup(self.root, "codex", apply=True)
        old = self.path.read_bytes().replace(RULE.encode(), _LEGACY_RULE.encode())
        self.path.write_bytes(old)
        self.assertEqual(setup(self.root, "codex")["action"], "update")
        self.assertEqual(self.path.read_bytes(), old)
        self.assertTrue(setup(self.root, "codex", apply=True)["verified"])
        self.assertIn("pick_stocks", self.path.read_text())
        self.assertTrue(setup(self.root, "codex", apply=True, undo=True)["verified"])
        self.assertEqual(self.path.read_bytes(), original)
    def test_packaged_skill_preview_verify_and_undo(self):
        for agent, parent in (("codex", ".agents"), ("claude", ".claude")):
            dest = self.root / parent / "skills" / "stock-pick-lab" / "SKILL.md"
            self.assertFalse(setup_skill(self.root, agent)["verified"])
            self.assertFalse(dest.exists())
            self.assertTrue(setup_skill(self.root, agent, apply=True)["verified"])
            self.assertTrue(dest.is_file())
            self.assertEqual(setup_skill(self.root, agent)["action"], "unchanged")
            self.assertTrue(setup_skill(self.root, agent, apply=True, undo=True)["verified"])
            self.assertFalse(dest.exists())
            dest.write_text("User changes")
            for undo in (True, False):
                with self.assertRaises(ValueError):
                    setup_skill(self.root, agent, apply=True, undo=undo)
                self.assertEqual(dest.read_text(), "User changes")

    def test_non_regular_file_rejected_without_symlink_privileges(self):
        from stat import FILE_ATTRIBUTE_REPARSE_POINT
        from types import SimpleNamespace
        from unittest.mock import patch

        from stock_pick_lab.setup import _read
        info = SimpleNamespace(st_mode=0o100600, st_file_attributes=FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, "lstat", return_value=info), self.assertRaises(ValueError):
            _read(self.path)

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        self.path = self.root / "AGENTS.md"

    def test_preview_apply_and_undo(self):
        for agent, filename in AGENTS.items():
            with self.subTest(agent=agent):
                path = self.root / filename
                preview = setup(self.root, agent)
                self.assertIn("market_overview", json.dumps(preview))
                self.assertFalse(preview["applied"])
                self.assertFalse(path.exists())
                if agent == "copilot":
                    self.assertFalse(path.parent.exists())
                self.assertTrue(setup(self.root, agent, apply=True)["applied"])
                self.assertIn(RULE, path.read_text())
                self.assertFalse(setup(self.root, agent, apply=True)["applied"])
                self.assertEqual(setup(self.root, agent, undo=True)["action"], "remove")
                self.assertTrue(path.exists())
                setup(self.root, agent, undo=True, apply=True)
                self.assertFalse(path.exists())
                self.assertFalse(setup(self.root, agent, undo=True, apply=True)["applied"])

    def test_original_bytes_including_crlf_and_empty_file(self):
        for original in (b"", b"x", b"x\n", b"a\r\nb", b"x\r\n", "मराठी".encode()):
            with self.subTest(original=original):
                self.path.write_bytes(original)
                setup(self.root, "codex", apply=True)
                setup(self.root, "cursor", apply=True)
                added = self.path.read_bytes()
                self.assertTrue(added.startswith(original))
                self.assertEqual(added.count(RULE.encode()), 1)
                if b"\r\n" in original:
                    self.assertNotIn(b"\n", added.replace(b"\r\n", b""))
                setup(self.root, "codex", apply=True, undo=True)
                self.assertEqual(self.path.read_bytes(), original)

    def test_keep_other_edits(self):
        self.path.write_text("Keep")
        setup(self.root, "codex", apply=True)
        self.path.write_text(self.path.read_text() + "New rule\n")
        setup(self.root, "codex", apply=True, undo=True)
        self.assertEqual(self.path.read_text(), "Keep\nNew rule\n")

    def test_edited_and_duplicate_markers_fail_closed(self):
        setup(self.root, "codex", apply=True)
        content = self.path.read_text()
        for bad in (content.replace(RULE, "Keep this"), content * 2, content.splitlines()[0]):
            self.path.write_text(bad)
            for undo in (True, False):
                with self.assertRaises(ValueError):
                    setup(self.root, "codex", apply=True, undo=undo)
                self.assertEqual(self.path.read_text(), bad)

    def test_unknown_agent_missing_project_and_directory_target(self):
        self.path.mkdir()
        with self.assertRaises(ValueError):
            setup(self.root, "../../elsewhere", apply=True)
        with self.assertRaises(ValueError):
            setup(self.root / "missing", "codex", apply=True)
        with self.assertRaises(ValueError):
            setup(self.root, "codex", apply=True)

    def test_refuse_linked_file_or_parent(self):
        outside = self.root / "outside"
        outside.mkdir()
        sentinel = outside / "keep"
        sentinel.write_text("Keep")
        try:
            self.path.symlink_to(sentinel)
            (self.root / ".github").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                self.skipTest(f"Cannot create symlinks on this system: {exc}")
            # Windows without Developer Mode still supports directory junctions.
            # Exercise actual reparse points both at the destination and in a parent.
            import _winapi
            if not self.path.is_symlink():
                _winapi.CreateJunction(str(outside), str(self.path))
            _winapi.CreateJunction(str(outside), str(self.root / ".github"))
        for agent in ("codex", "copilot"):
            with self.assertRaisesRegex(ValueError, "linked path"):
                setup(self.root, agent, apply=True)
        self.assertEqual(sentinel.read_text(), "Keep")
        self.assertEqual(list(outside.iterdir()), [sentinel])
