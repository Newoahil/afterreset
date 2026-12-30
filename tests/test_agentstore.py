"""Synthetic JSONL only. Never inspect profiles on the machine running the tests."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from afterreset import agentstore


def write(path, content):
    block = {
        "type": "tool_use",
        "name": "Write",
        "input": {"file_path": str(path), "content": content},
    }
    return {"type": "assistant", "message": {"content": [block]}}


def checkpoint(path, key):
    return {
        "type": "file-history-snapshot",
        "snapshot": {
            "timestamp": "2026-01-01T00:00:00Z",
            "trackedFileBackups": {
                str(path): {"backupFileName": key, "backupTime": "2025-01-01T08:00:00+08:00"}
            },
        },
    }


def append(log, *records):
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record) + "\n")


def call(raw):
    return {
        "type": "response_item",
        "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": raw},
    }


class AgentStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "missing project"
        self.claude = self.base / "claude"
        self.codex = self.base / "codex"
        self.chat = self.claude / "projects" / "example" / "session.jsonl"
        self.history = self.claude / "file-history" / "session"
        self.rollout = self.codex / "sessions" / "2025" / "01" / "01" / "rollout-1.jsonl"
        self.warnings = []

    def scan(self, limit=100, max_bytes=256):
        results = list(
            agentstore.scan(
                self.root,
                max_bytes=max_bytes,
                limit=limit,
                warn=self.warnings.append,
                claude=self.claude,
                codex=self.codex,
            )
        )
        self.assertFalse(self.root.exists(), "the scan recreated a lost project")
        return results

    def test_claude_history_deduplicates_and_preserves_bytes(self):
        self.history.mkdir(parents=True)
        data = b"\xff\x00\r\n"
        (self.history / "cafebabe@v1").write_bytes(data)
        path = self.root / "src" / "app.py"
        row = checkpoint(path, "cafebabe@v1")
        append(self.chat, row, row, checkpoint(path, None), checkpoint(path, "lost@v3"))
        before = self.chat.read_bytes()
        (saved,) = self.scan()
        self.assertEqual(saved.path, "src/app.py")
        self.assertEqual(saved.data, data)
        self.assertEqual(saved.when, 1735689600)
        self.assertEqual((saved.kind, saved.source, saved.ref), ("copy", "claude", "session:1"))
        self.assertEqual(self.chat.read_bytes(), before)
        self.assertTrue(any("missing" in warning for warning in self.warnings))

    def test_claude_intent_requires_write_and_project_path(self):
        edit = write("ignored", "part")
        edit["message"]["content"][0]["name"] = "Edit"
        append(
            self.chat,
            write("no-cwd", "unknown"),
            {"type": "user", "cwd": str(self.root)},
            edit,
            write("a/../b", "traversal"),
            write("../other.py", "outside"),
            write(self.base / "missing project sibling" / "app.py", "sibling"),
            write(".env", "sensitive"),
            write(".git/config", "metadata"),
            write("untrusted\nfile", "unsafe"),
            write("src/名字.py", "✓\r\n"),
        )
        append(self.chat.with_name("other.jsonl"), write("unknown", "no cwd in a new session"))
        (saved,) = self.scan()
        self.assertEqual((saved.kind, saved.source), ("recorded", "claude"))
        self.assertEqual((saved.path, saved.data), ("src/名字.py", "✓\r\n".encode()))

    def test_claude_result_can_preserve_pre_edit_text(self):
        path = str(self.root / "overwritten.md")
        append(
            self.chat,
            {"type": "user", "toolUseResult": {"filePath": path, "originalFile": "before"}},
            {"type": "user", "toolUseResult": {"filePath": path, "originalFile": None}},
            {"type": "user", "toolUseResult": "Edit failed"},
        )
        (saved,) = self.scan()
        self.assertEqual(
            (saved.path, saved.data, saved.kind), ("overwritten.md", b"before", "recorded")
        )

    def test_codex_only_complete_additions(self):
        text = (
            "*** Begin Patch\n*** Update File: x\n@@\n-a\n+b\n"
            "*** Add File: src/item.py\n+one\n+\n++two\n"
            "*** Delete File: old\n*** Add File: two.py\n+done\n*** End Patch\n"
        )
        append(
            self.rollout,
            {"type": "session_meta", "payload": {"cwd": str(self.root)}},
            call(text),
            call(text[: text.index("*** Delete")]),
            call("*** Begin Patch\n*** Add File: nope\n+ok\nbad data\n*** End Patch"),
            {"type": "turn_context", "payload": {"cwd": str(self.base)}},
            call(text),
        )
        files = self.scan()
        self.assertEqual(
            [(f.path, f.data) for f in files],
            [("src/item.py", b"one\n\n+two\n"), ("two.py", b"done\n")],
        )
        self.assertTrue(all(f.source == "codex" and f.kind == "recorded" for f in files))

    def test_codex_archive_content_and_arguments(self):
        log = self.codex / "archived_sessions" / "a.jsonl"
        event = {
            "type": "event_msg",
            "timestamp": "2025-01-01T00:00:00.000Z",
            "payload": {
                "type": "patch_apply_end",
                "changes": {
                    str(self.root / "new"): {"type": "add", "content": "added"},
                    str(self.root / "old"): {"type": "delete", "content": "deleted"},
                    str(self.root / "edited"): {"type": "update", "content": "fragment"},
                    str(self.root / "deleted"): {"type": "delete"},
                },
            },
        }
        text = f"*** Begin Patch\n*** Add File: {self.root / 'extra'}\n+more\n*** End Patch"
        function = {
            "type": "response_item",
            "payload": {
                "name": "apply_patch",
                "type": "function_call",
                "arguments": json.dumps({"patch": text}),
            },
        }
        append(log, event, function)
        a, b, c = self.scan()
        self.assertEqual(a.when, 1735689600)
        self.assertEqual((a.data, b.data, c.data), (b"added", b"deleted", b"more\n"))
        self.assertEqual((a.path, b.path, c.path), ("new", "old", "extra"))

    def test_malformed_and_oversized_records_do_not_lose_later_results(self):
        append(
            self.chat, write("x", "!" * 2048), {}, None, [], {"type": "assistant", "message": []}
        )
        with self.chat.open("ab") as stream:
            stream.write(b"\xff\n{not json}\n")
        append(self.chat, write(self.root / "bad", "\ud800"), write(self.root / "ok", "ok"))
        with patch.object(agentstore, "_MAX_LINE", 512):
            (saved,) = self.scan()
        self.assertEqual(saved.data, b"ok")
        self.assertTrue(self.warnings)

    def test_limits_apply_to_both_backups_and_writes(self):
        self.history.mkdir(parents=True)
        (self.history / "abcd@v1").write_bytes(b"large")
        append(
            self.chat,
            checkpoint(self.root / "large", "abcd@v1"),
            write(self.root / "a", "大"),
            write(self.root / "b", "2"),
            write(self.root / "c", "3"),
        )
        self.assertEqual(self.scan(limit=0), [])
        (saved,) = self.scan(max_bytes=2, limit=1)
        self.assertEqual(saved.data, b"2")
        with patch.object(agentstore, "_MAX_LOG_BYTES", 16):
            self.assertEqual(self.scan(), [])
        self.assertTrue(any("budget" in warning for warning in self.warnings))

    def test_bad_backup_names_cannot_escape_session(self):
        self.history.mkdir(parents=True)
        outside = self.history.parent / "outside@v3"
        outside.write_bytes(b"unrelated")
        for name in ("../outside@v3", "..\\outside@v3", str(outside), "bad@v1:stream", None):
            append(self.chat, checkpoint(self.root / "app", name))
        self.assertEqual(self.scan(), [])

    def test_skip_linked_backups_and_transcripts(self):
        self.history.parent.mkdir(parents=True)
        outside = self.base / "external"
        append(outside / "outside.jsonl", write(self.root / "ignored", "linked"))
        (outside / "safe@v3").write_bytes(b"unrelated")
        append(self.chat, checkpoint(self.root / "app", "safe@v3"))
        self.chat.with_name("linked.jsonl").hardlink_to(outside / "outside.jsonl")
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(self.history))
        else:
            self.history.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.scan(), [])
