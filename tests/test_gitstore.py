import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from afterreset import gitstore


@unittest.skipUnless(shutil.which("git"), "requires Git")
class GitStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.warnings = []
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.check_output(
            ["git", "-c", f"core.hooksPath={os.devnull}", *args],
            cwd=self.root,
            env=env,
            stderr=subprocess.PIPE,
        )

    def scan(self, limit=500, max_bytes=1024):
        return list(
            gitstore.scan(self.root, max_bytes=max_bytes, limit=limit, warn=self.warnings.append)
        )

    def commit(self):
        (self.root / "file").write_bytes(b"base")
        self.git("add", "file")
        self.git("commit", "-qm", "base")

    def test_real_hard_reset_and_repository_integrity(self):
        self.commit()
        file = self.root / "file"
        file.write_bytes(b"earlier staging\x00before destructive reset\n")
        self.git("add", "file")
        oid = self.git("rev-parse", ":file").strip().decode()
        self.git("reset", "--hard", "HEAD")

        def state():
            return {
                p: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.root.rglob("*")
                if p.is_file()
            }

        before = state()
        [found] = self.scan()
        self.assertEqual(before, state())
        self.assertEqual(found.source, "git-blob")
        self.assertEqual(found.data, b"earlier staging\x00before destructive reset\n")
        self.assertIsNone(found.path)
        self.assertIsNone(found.when)
        self.assertTrue(oid.startswith(found.ref))
        self.assertFalse((self.root / ".git" / "lost-found").exists())
        self.assertEqual(self.warnings, [])

    def test_unborn_head_and_deleted_working_file(self):
        path = self.root / "deep" / "文件 with space.txt"
        path.parent.mkdir()
        path.write_bytes(b"staged only")
        self.git("add", ".")
        path.unlink()
        [found] = self.scan()
        self.assertEqual(found.path, "deep/文件 with space.txt")
        self.assertEqual(found.source, "git-index")
        self.assertEqual(found.data, b"staged only")
        self.assertIsNone(found.when)
        self.assertEqual(self.warnings, [])

    def test_index_skips_unchanged_and_stays_in_selected_repository(self):
        self.commit()
        (self.root / "new").write_bytes(b"new")
        self.git("add", "new")
        with patch.dict(
            os.environ,
            {"GIT_DIR": str(self.root / "no-such-dir"), "GIT_TRACE": str(self.root / "trace")},
        ):
            [found] = self.scan()
        self.assertFalse((self.root / "trace").exists())
        self.assertEqual((found.path, found.data), ("new", b"new"))
        self.assertEqual(self.warnings, [])
        self.assertEqual(list(gitstore.tracked(self.root, 1)), ["file"])
        self.assertEqual(list(gitstore.tracked(self.root, 10)), ["file", "new"])
        self.assertEqual(list(gitstore.tracked(self.root, 0)), [])

    def test_excluded_names_and_untracked_files_stay_out(self):
        (self.root / ".env").write_bytes(b"synthetic value")
        (self.root / "omitted").write_bytes(b"not staged")
        self.git("add", ".env")
        self.assertEqual(list(gitstore.tracked(self.root, 10)), [])
        self.assertEqual(self.scan(), [])

    def test_reject_repository_executable_and_handle_timeout(self):
        with patch.object(gitstore.shutil, "which", return_value=str(self.root / "git")):
            self.assertEqual(self.scan(), [])
            self.assertIn("outside", self.warnings.pop())
        timeout = subprocess.TimeoutExpired(["git"], 60)
        with patch.object(subprocess, "run", side_effect=timeout):
            self.assertEqual(self.scan(), [])
            self.assertIn("timed out", self.warnings.pop())

    def test_stash_includes_staged_unstaged_and_untracked(self):
        self.commit()
        file = self.root / "file"
        file.write_bytes(b"staged")
        self.git("add", "file")
        file.write_bytes(b"unstaged")
        (self.root / "extra").write_bytes(b"untracked")
        self.git("stash", "push", "-qu")
        file.write_bytes(b"next")
        self.git("add", "file")
        self.git("stash", "push", "-q")
        found = self.scan()
        self.assertEqual(len(found), 4)
        self.assertEqual(found[0].data, b"next")
        self.assertEqual(
            {(s.path, s.data) for s in found},
            {
                ("file", b"staged"),
                ("file", b"unstaged"),
                ("extra", b"untracked"),
                ("file", b"next"),
            },
        )
        self.assertTrue(all(s.source == "git-stash" and s.when for s in found))
        self.assertEqual(self.warnings, [])

    def test_size_check_and_recovery_priority(self):
        self.commit()
        file = self.root / "file"
        file.write_bytes(b"stashed")
        self.git("stash", "push", "-q")
        file.write_bytes(b"orphan")
        self.git("add", "file")
        file.write_bytes(b"staged")
        self.git("add", "file")
        self.assertEqual([s.data for s in self.scan(limit=2)], [b"staged", b"orphan"])
        self.assertTrue(any("limit" in warning for warning in self.warnings))
        self.warnings.clear()
        self.assertEqual([s.data for s in self.scan(max_bytes=6)], [b"staged", b"orphan"])
        self.assertTrue(any("size" in warning for warning in self.warnings))

    def test_git_configured_helpers_do_not_run(self):
        self.commit()
        (self.root / "file").write_bytes(b"edited")
        self.git("add", "file")
        for key in ("core.fsmonitor", "diff.external", "core.pager"):
            self.git("config", key, "echo unexpected > helper-ran")
        [found] = self.scan()
        self.assertEqual(found.data, b"edited")
        self.assertFalse((self.root / "helper-ran").exists())
        self.assertEqual(self.warnings, [])

    def test_no_git_repo_and_missing_executable(self):
        nested = self.root / "nested"
        nested.mkdir()
        with patch.object(gitstore.shutil, "which", return_value=None):
            self.assertEqual(
                list(gitstore.scan(nested, max_bytes=100, limit=10, warn=self.warnings.append)), []
            )
            self.assertEqual(self.warnings, [])
            self.assertEqual(self.scan(), [])
            self.assertEqual(list(gitstore.tracked(self.root, 10)), [])
        self.assertTrue(any("Git" in warning for warning in self.warnings))
