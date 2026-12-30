import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from afterreset import editors
from afterreset.model import Snapshot


class EditorHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "lost project"
        self.history = self.base / "User" / "History"
        self.uri = (self.root / "src" / "a# 雪.txt").as_uri()
        self.warnings = []

    def index(self, folder, uri, *entries):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "entries.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "resource": uri,
                    "entries": [{"id": ref, "timestamp": ms} for ref, ms in entries],
                }
            ),
            encoding="utf-8",
        )
        return folder

    def scan(self, limit=10, max_bytes=1000, **profiles):
        return list(
            editors.scan(
                self.root,
                max_bytes=max_bytes,
                limit=limit,
                warn=self.warnings.append,
                histories=profiles or {"vscode": self.history},
            )
        )

    def test_recovers_binary_data_for_missing_project(self):
        bucket = self.index(self.history / "-a1", self.uri, ("x9gg.txt", 1700000000123))
        (bucket / "x9gg.txt").write_bytes(b"\xff\x00\r\n")
        self.assertEqual(
            self.scan(),
            [Snapshot("src/a# 雪.txt", b"\xff\x00\r\n", "vscode", "x9gg.txt", 1700000000.123)],
        )
        self.assertFalse(self.root.exists())
        self.assertEqual(self.warnings, [])

    def test_newest_first_across_editors_and_oversize_copy_does_not_hide_smaller_one(self):
        other = self.base / "Cursor" / "User" / "History"
        old = self.index(self.history / "a", self.uri, ("old", 1000), ("big", 4000))
        (old / "old").write_bytes(b"a")
        (old / "big").write_bytes(b"abc")
        new = self.index(other / "b", self.uri, ("new", 2200), ("gone", 3000))
        (new / "new").write_bytes(b"ab")
        self.assertEqual(
            self.scan(1, 2, vscode=self.history, cursor=other),
            [Snapshot("src/a# 雪.txt", b"ab", "cursor", "new", 2.2)],
        )
        self.assertTrue(any("limited" in message for message in self.warnings))
        self.assertTrue(any("oversized" in message for message in self.warnings))
        self.assertEqual(self.scan(0), [])

    def test_foreign_and_malformed_resources_are_never_read(self):
        base = self.root.as_uri()
        resources = [
            base + "-other/test",
            base + "/%2E%2E/plain",
            base + "/a%2fb",
            base + "/a%5Cb",
            base + "/a%00",
            base + "/a%FF",
            base + "/.git/config",
            base + "/x?query",
            base + "/x#frag",
            base + "/x:stream",
            base + "/%%",
            base.replace("file://", "file://remote"),
            base.replace("file:", "vscode-remote:"),
            base + "/.env",
            base + "/.ssh/config",
            base + "/secret.pem",
            base,
            None,
            12,
            "file://[",
        ]
        for i, uri in enumerate(resources):
            bucket = self.index(self.history / str(i), uri, ("body", 1))
            (bucket / "body").write_bytes(b"foreign")
        with patch.object(editors, "_read", wraps=editors._read) as read:
            self.assertEqual(self.scan(), [])
            self.assertTrue(
                all(call.args[0].name == "entries.json" for call in read.call_args_list)
            )

    def test_bad_index_and_entry_names_do_not_block_valid_copies(self):
        bad = self.history / "bad"
        bad.mkdir(parents=True)
        (bad / "entries.json").write_bytes(b"{")
        (self.history / "outside").write_bytes(b"outside")
        refs = ["../outside", r"..\outside", "entries.json", "C:other", "", None]
        bucket = self.index(
            self.history / "ok", self.uri, *((ref, 0) for ref in refs), ("empty", "unknown")
        )
        (bucket / "empty").write_bytes(b"")
        self.assertEqual(self.scan(), [Snapshot("src/a# 雪.txt", b"", "vscode", "empty")])
        self.assertTrue(self.warnings)

    def test_skip_links_in_history_and_original_path(self):
        outside = self.base / "outside"
        outside.mkdir()
        body = outside / "saved"
        body.write_bytes(b"unrelated")
        bucket = self.index(self.history / "entry", self.uri, ("copy", 0))
        (bucket / "copy").hardlink_to(body)

        def link_dir(link):
            if os.name == "nt":
                # Windows directory junctions do not require symlink privileges.
                import _winapi

                _winapi.CreateJunction(str(outside), str(link))
            else:
                link.symlink_to(outside, target_is_directory=True)

        self.index(outside, self.uri, ("saved", 0))
        link_dir(self.history / "linked")
        self.assertEqual(self.scan(), [])
        (bucket / "copy").unlink()
        (bucket / "copy").write_bytes(b"abc")
        self.root.mkdir()
        link_dir(self.root / "src")
        self.assertEqual(self.scan(), [])

    def test_autodetect_uses_only_synthetic_config(self):
        with (
            patch.object(sys, "platform", "linux"),
            patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.base)}),
        ):
            paths = editors._defaults()
            self.assertEqual(paths["vscode-insiders"], self.base / "Code - Insiders/User/History")
            self.assertEqual(paths["vscodium"], self.base / "VSCodium/User/History")
            bucket = self.index(self.base / "Windsurf/User/History/abc", self.uri, ("file", 0))
            (bucket / "file").write_bytes(b"ok")
            actual = list(editors.scan(self.root, max_bytes=3, limit=2, warn=self.warnings.append))
            self.assertEqual(actual[0].source, "windsurf")
        with (
            patch.object(sys, "platform", "win32"),
            patch.dict(os.environ, {"APPDATA": str(self.base)}),
        ):
            self.assertEqual(editors._defaults()["cursor"], self.base / "Cursor/User/History")
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(Path, "home", return_value=self.base),
        ):
            self.assertEqual(
                editors._defaults()["vscode"],
                self.base / "Library/Application Support/Code/User/History",
            )

    @unittest.skipUnless(os.name == "nt", "Windows drive letters")
    def test_windows_drive_letter_is_percent_encoded_by_vscode(self):
        uri = self.uri.replace(self.root.drive, self.root.drive[0].lower() + "%3A")
        bucket = self.index(self.history / "a", uri, ("copy", 0))
        (bucket / "copy").write_bytes(b"ok")
        self.assertEqual(self.scan()[0].path, "src/a# 雪.txt")
