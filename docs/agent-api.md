# Using AfterReset from an agent

Run in a trusted local environment. Each command rescans its inputs. Repeat `--agents`, `--history`, source exclusions and limits on later calls. Use an absolute project path. The sample below assumes `afterreset` is on PATH.

```python
import json
import subprocess


def query(action, project, *args):
    result = subprocess.run(
        ["afterreset", action, project, "--json", *args], check=True, capture_output=True
    )
    reply = json.loads(result.stdout)
    assert reply["schema"] == 1
    return reply


report = query("scan", "/work/app")
for warning in report["warnings"]:
    print(warning)
for item in report["candidates"]:
    print(item["id"], item["path"], item["status"], item["hint"])
```

## Schema 1

The top level has `schema`, `action`, and `warnings`. `demo` and `scan` return `candidates`. An optional `report` gives the local path of the HTML output. `diff` returns `candidate` and a `diff` array of source lines, potentially truncated. `export` returns `exported`, mapping IDs to output paths relative to the new directory.

| Candidate field | Meaning |
| --- | --- |
| `id` | First 16 hex characters of SHA-256 over UTF-8 relative path (empty if unknown), one NUL byte and the raw copy. Use the full ID. |
| `sha256`, `bytes` | Hash and length of the raw copy. Use these for export verification. |
| `path` | Relative path from a surviving source, or null. A path from a recorded tool call may have been proposed only. |
| `status` | `missing`, `changed`, `unplaced`, `unreadable`, or `same`. By default scans hide identical named versions. |
| `hint` | Null or an object with `path`, `shared_lines` and integer `similarity` (0–100). This is line overlap, never a probability. |
| `latest_observation` | ISO 8601 UTC time or null. A more recent observation does not guarantee a newer edit. |
| `evidence` | Observations with `source`, `ref`, UTC `when` or null, and `kind` (`copy` or `recorded`). |
| `export_path` | Relative path within a new export. Unnamed blobs always go under `_unplaced/`. |

Exit 0 means the command finished. An empty result or a partial scan with warnings can succeed. Exit 2 means invalid arguments or an operational error. Runtime errors include an `error` field with `--json`. Argument parsing errors go to stderr. A failed write can leave a partly populated new directory. Inspect it before retrying with a different output name.

Results can change between calls. If an ID disappears, scan again. Never silently substitute a similar result. The [agent skill](../skills/afterreset/SKILL.md) describes the recovery workflow.
