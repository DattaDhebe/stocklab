import json
import tempfile
import unittest
from pathlib import Path

from stock_pick_lab.setup import AGENTS, RULE, setup


class SetupTests(unittest.TestCase):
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
            self.skipTest(f"Cannot create symlinks on this system: {exc}")
        for agent in ("codex", "copilot"):
            with self.assertRaises(ValueError):
                setup(self.root, agent, apply=True)
        self.assertEqual(sentinel.read_text(), "Keep")
        self.assertEqual(list(outside.iterdir()), [sentinel])
