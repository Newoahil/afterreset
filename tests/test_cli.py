import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from afterreset.cli import main


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.history = self.base / "History"
        folder = self.history / "synthetic"
        folder.mkdir(parents=True)
        self.file = self.root / "lib" / "queue.py"
        self.file.parent.mkdir()
        self.file.write_bytes(b"now\n")
        values = [b"earlier\n", b"newer\n", b"now\n"]
        entries = []
        for i, value in enumerate(values, 1):
            (folder / f"{i}.py").write_bytes(value)
            entries.append({"id": f"{i}.py", "timestamp": i * 1000})
        (folder / "entries.json").write_text(
            json.dumps({"resource": self.file.as_uri(), "entries": entries}), encoding="utf-8"
        )

    def cli(self, action, *options, code=0):
        output = io.StringIO()
        with redirect_stdout(output):
            result = main(
                [
                    action,
                    str(self.root),
                    "--json",
                    "--no-git",
                    "--history",
                    str(self.history),
                    *options,
                ]
            )
        self.assertEqual(result, code, output.getvalue())
        return json.loads(output.getvalue())

    def test_find_inspect_and_export_the_right_version(self):
        report = self.base / "private.html"
        metadata = self.cli("scan", "--html", str(report))
        self.assertEqual(metadata["schema"], 1)
        self.assertNotIn("earlier", json.dumps(metadata))
        newest, older = metadata["candidates"]
        self.assertIn("earlier", report.read_text(encoding="utf-8"))
        self.assertIn("+earlier", self.cli("diff", "--id", older["id"])["diff"])
        out = self.base / "restored"
        exported = self.cli("export", "--id", older["id"], "--to", str(out))
        self.assertEqual(exported["exported"], {older["id"]: "lib/queue.py"})
        self.assertEqual((out / "lib" / "queue.py").read_bytes(), b"earlier\n")
        self.assertEqual(self.file.read_bytes(), b"now\n")
        self.assertIn("error", self.cli("export", "--id", newest["id"], "--to", str(out), code=2))
        self.assertIn("error", self.cli("scan", "--html", str(report), code=2))
        self.assertIn("error", self.cli("scan", "--html", str(self.root / "r.html"), code=2))

    def test_filters_and_missing_file(self):
        result = self.cli("scan", "--before", "1970-01-01T00:00:01Z", "--path", "QueUe")
        [older] = result["candidates"]
        self.assertEqual(self.cli("scan", "--contains", "earlier")["candidates"], [older])
        self.assertEqual(self.cli("scan", "--contains", "absent")["candidates"], [])
        self.assertEqual(len(self.cli("scan", "--include-same")["candidates"]), 3)
        self.file.unlink()
        self.assertTrue(all(c["status"] == "missing" for c in self.cli("scan")["candidates"]))

    def test_demo_never_calls_a_provider(self):
        output = io.StringIO()
        with redirect_stdout(output), patch("afterreset.cli.scan", side_effect=AssertionError):
            self.assertEqual(main(["demo", "--json"]), 0)
        self.assertEqual(len(json.loads(output.getvalue())["candidates"]), 5)
