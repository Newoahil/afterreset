import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from afterreset.matching import Matcher
from afterreset.model import Snapshot
from afterreset.recovery import Candidate, collect, export, iso, select
from afterreset.report import render
from afterreset.safety import current_file, safe_path


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        stage = TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        self.base = Path(stage.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.out = self.base / "rescued"
        self.warnings = []
        self.blob = b"import datetime\ndef main(payload):\n    return payload\n"
        self.orphan = Snapshot(None, self.blob, "git-blob", "sample")
        self.named = Snapshot("a.py", self.blob, "cursor", "1")

    def collect(self, *items, tracked=(), match=True):
        return collect(
            self.root,
            items,
            max_bytes=1024,
            warn=self.warnings.append,
            tracked=tracked,
            match=match,
        )

    def test_identical_content_keeps_independent_evidence(self):
        [candidate] = self.collect(self.named, self.orphan)
        self.assertEqual(candidate.path, "a.py")
        self.assertEqual(candidate.status, "missing")
        self.assertEqual([s.source for s in candidate.evidence], ["cursor", "git-blob"])
        self.assertEqual(candidate.id, self.collect(self.named)[0].id)
        self.assertEqual([candidate], select([candidate], [candidate.id[:6]]))
        with self.assertRaises(ValueError):
            select([candidate], [candidate.id[:5]])

    def test_multiple_possible_names_do_not_absorb_the_blob(self):
        items = self.collect(self.named, Snapshot("b.py", self.blob, "cursor", "2"), self.orphan)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[-1].status, "unplaced")
        self.assertIsNone(items[-1].hint)

    def test_recorded_calls_are_not_disk_evidence(self):
        logged = Snapshot("a.py", self.blob, "claude", "op", kind="recorded")
        named, orphan = self.collect(logged, self.orphan)
        self.assertEqual(named.evidence, [logged])
        self.assertIsNone(orphan.path)
        self.assertEqual(orphan.evidence, [self.orphan])

    def test_hint_is_not_an_export_path(self):
        current = self.blob.replace(b"return payload", b"return 0")
        (self.root / "a.py").write_bytes(current)
        [c] = self.collect(self.orphan, tracked=["a.py"])
        self.assertEqual(c.hint.path, "a.py")
        self.assertEqual(c.hint.similarity, 67)
        self.assertEqual(c.current, current)
        self.assertIsNone(c.path)
        self.assertIsNone(self.collect(self.orphan, tracked=["a.py"], match=False)[0].hint)
        result = export(self.root, [c], self.out)
        self.assertEqual(result[c.id], f"_unplaced/{c.id}.txt")
        self.assertEqual((self.out / result[c.id]).read_bytes(), self.blob)
        self.assertFalse((self.out / "a.py").exists())
        self.assertEqual((self.root / "a.py").read_bytes(), current)

    def test_short_or_ambiguous_overlap_has_no_hint(self):
        model = Matcher([("a.py", self.blob), ("b.py", self.blob)])
        self.assertIsNone(model.suggest(self.blob))
        self.assertIsNone(model.suggest(b"import datetime\n"))
        self.assertIsNone(model.suggest(b"}\n)\n"))

    def test_diffs_keep_line_endings_and_empty_versions_honest(self):
        c = Candidate("x", b"abc\n", [], "changed", b"abc\r\n")
        self.assertEqual(c.diff(), ["Line endings differ."])
        c.data = b"abc"
        self.assertIn("\\ No newline at end of file", c.diff())
        c.current = None
        c.data = b""
        self.assertEqual(c.diff(), ["(empty file)"])
        self.assertTrue(iso(99999999999).endswith("Z"))

    def test_collisions_are_rejected_before_creating_output(self):
        for names in (("a", "a"), ("A", "a"), ("a", "a/b"), ("a/b", "a")):
            candidates = [
                Candidate(name, str(i).encode(), [], "missing", None)
                for i, name in enumerate(names)
            ]
            with self.assertRaises(ValueError):
                export(self.root, candidates, self.out)
            self.assertFalse(self.out.exists())

    def test_refuse_existing_or_internal_output(self):
        [c] = self.collect(self.named)
        for target in (self.root, self.root / "backup", self.base):
            with self.assertRaises(ValueError):
                export(self.root, [c], target)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_private_names_non_text_and_unsafe_components(self):
        for path in (
            "a/../b",
            "../bad",
            "/tmp/foo",
            "a/b.",
            ".GIT/config",
            "con.txt",
            r"c:\a",
            "a//p",
            ".env.local",
            "a\x1b[2J",
            "lpt¹.txt",
            "aux",
            ".",
        ):
            self.assertFalse(safe_path(path), path)
        self.assertEqual(
            self.collect(
                Snapshot("x", b"\x00a", "cursor", "x"), Snapshot("file", b"\xff", "codex", "1")
            ),
            [],
        )
        self.assertTrue(self.warnings)

    def test_links_do_not_disclose_outside_files_or_redirect_output(self):
        self.out.mkdir()
        (self.out / "some").write_bytes(b"outside")
        shortcut = self.root / "link"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.out), str(shortcut))
        else:
            shortcut.symlink_to(self.out, target_is_directory=True)
        self.assertEqual(current_file(self.root, "link/some", 100), ("unreadable", None))
        alias = self.base / "project-alias"
        if os.name == "nt":
            _winapi.CreateJunction(str(self.root), str(alias))
        else:
            alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            export(self.root, self.collect(self.named), alias / "backup")
        self.assertFalse((self.root / "backup").exists())

    def test_report_and_cli_handle_source_as_data(self):
        payload = b"</script><b>\x1b[0m</b>\n"
        [c] = self.collect(Snapshot("x", payload, "cursor", "id"))
        page = render([c], []).decode()
        self.assertNotIn("</script><b>", page)
        self.assertEqual(page.count("</script>"), 1)
        self.assertNotIn("\x1b", "\n".join(c.diff()))
        self.assertNotIn("text", json.dumps(c.info()))
