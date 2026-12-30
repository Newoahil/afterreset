"""Lose a staged edit in a disposable repository. Verify the recovered bytes."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def run():
    with tempfile.TemporaryDirectory(prefix="afterreset-example-") as temp:
        work = Path(temp).resolve()
        project = work / "sample"
        project.mkdir()
        env = {key: val for key, val in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-c",
                    f"core.hooksPath={os.devnull}",
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "user.name=Demo",
                    "-c",
                    "user.email=demo@example.invalid",
                    *args,
                ],
                cwd=project,
                env=env,
                check=True,
                stdout=subprocess.PIPE,
            )

        def afterreset(command, *args):
            result = subprocess.check_output(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "afterreset",
                    command,
                    str(project),
                    "--json",
                    "--no-editors",
                    *args,
                ],
                cwd=REPO,
            )
            return json.loads(result)

        original = b"def render(name):\n    title = name.strip()\n    return title\n"
        lost = original.replace(b"return title", b"return title.upper()")
        file = project / "view.py"
        git("init", "-q")
        file.write_bytes(original)
        git("add", "view.py")
        git("commit", "-qm", "Baseline")
        file.write_bytes(lost)
        git("add", "view.py")
        git("reset", "--hard", "HEAD")
        assert file.read_bytes() == original
        print("1. The uncommitted edit is gone from view.py.")

        [candidate] = afterreset("scan")["candidates"]
        assert candidate["path"] is None
        assert candidate["hint"]["path"] == "view.py"
        print(f"2. Anonymous Git blob {candidate['id']}. Possible path: view.py.")
        print("\n".join(afterreset("diff", "--id", candidate["id"])["diff"]))

        out = work / "rescued"
        afterreset("export", "--to", str(out), "--id", candidate["id"])
        assert (out / candidate["export_path"]).read_bytes() == lost
        assert file.read_bytes() == original
        print("3. Recovered bytes match the staged edit. The reset file is unchanged.")


if __name__ == "__main__":
    run()
