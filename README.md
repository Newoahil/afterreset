# AfterReset

**Find uncommitted code after a hard reset, a bad cleanup, or an AI agent overwrite.** You can install it *after* the accident.

[![Tests](https://github.com/Newoahil/afterreset/actions/workflows/test.yml/badge.svg)](https://github.com/Newoahil/afterreset/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/Newoahil/afterreset?color=4943d5)](https://github.com/Newoahil/afterreset/releases/latest)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3978ab.svg)](https://github.com/Newoahil/afterreset/releases/latest)
[![MIT](https://img.shields.io/badge/license-MIT-17875a.svg)](LICENSE)
[中文说明](README.zh-CN.md) · [Agent skill](skills/afterreset/SKILL.md) · [Download the offline demo](https://github.com/Newoahil/afterreset/releases/latest/download/afterreset-demo.html)

AfterReset looks for surviving copies in Git, editor history and optional coding agent logs. It groups identical versions, suggests filenames for anonymous Git objects and shows what changed against disk. You choose what to save in a separate directory.

![Offline report with a VS Code copy and a Git blob matching the same lost Python edit](docs/report.png)

## Lost work right now?

**Pause the agent and other writers.** Avoid Git cleanup, garbage collection and further resets. Keep any open editor buffers. If possible, preserve a separate copy including `.git`. Work from outside the affected folder.

1. Download [afterreset.pyz](https://github.com/Newoahil/afterreset/releases/latest/download/afterreset.pyz) into a separate folder. It runs on Python 3.10+ with no third-party dependencies. Install Git for Git evidence.
2. From that folder run the following, replacing `../my-project` with the original project root. Even a deleted folder can have editor history.

```sh
python afterreset.pyz scan ../my-project --html recovery.html
```

3. Open `recovery.html` locally. Search for a function you remember. Compare the diff, then **Save copy** to download the selected text with a `.txt` suffix. For original filenames or multiple files, use the CLI below.

**Keep reports private.** They contain recovered source and potentially snippets of current files. Scans run locally. The CLI never restores in place or runs commands from session history. Paths such as `.env` are skipped, but code and unnamed blobs can still contain sensitive data. Use only on trusted local repositories and profiles.

## Try it without an incident

```sh
python afterreset.pyz demo --html demo.html
```

The demo uses five synthetic versions and reads no history. For a real experiment, clone this repository and run [`python examples/reproduce.py`](examples/reproduce.py). It stages an edit, runs a hard reset **in a disposable repository**, then verifies that the recovered bytes exactly match the lost edit.

Prefer a command on your PATH? Run `python -m pip install https://github.com/Newoahil/afterreset/releases/download/v0.1.0/afterreset-0.1.0-py3-none-any.whl` in your normal tools environment. You can also replace `afterreset` below with `python afterreset.pyz`.

## Find the right version

```sh
# Search the original project, including local Claude Code and Codex records
afterreset scan ../my-project --agents --contains "next_attempt"

# Inspect a version using the ID returned by your scan
afterreset diff ../my-project --agents --id YOUR_ID

# Recover it into a new folder outside the project
afterreset export ../my-project --agents --id YOUR_ID --to ./rescued
```

Repeat `--id` for multiple files. Export competing versions of one file into different directories. The output parent must exist. AfterReset refuses to reuse an output path.

| What happened | Where to look |
| --- | --- |
| Staged an edit, then reset hard | Git can retain a [dangling blob](https://git-scm.com/docs/user-manual.html#dangling-objects) containing the text without a filename. Search by contents. |
| Saved in an editor but never staged | [Local History](https://code.visualstudio.com/updates/v1_66#_local-history) in VS Code, Insiders, Cursor, VSCodium or Windsurf may still hold a complete copy. |
| A cleanup removed untracked files | Check editor history, stashes that included those files, and optional agent records. |
| An agent wrote or replaced a file | Add `--agents` to inspect supported Claude Code checkpoints, complete writes and Codex patch records. Logged actions can include operations that never ran. |
| A committed change disappeared | Start with [Git reflog](https://git-scm.com/docs/git-reflog). AfterReset focuses on uncommitted text. |

### How a lost filename comes back

Suppose Git has only an anonymous blob. AfterReset compares it to named snapshots and tracked files. If the bytes match a single known path with a stored copy, both sources appear together. Otherwise it compares distinct, trimmed lines of 8–512 bytes.

A hint needs at least two shared lines, 50% Dice similarity and a lead of at least 10 percentage points over competing matches. A hint is only a clue. **An unnamed blob always exports to `_unplaced/ID.txt`**, even if the suggested path looks right.

### Narrow a scan

| Option | Effect |
| --- | --- |
| `--path retry.py` | Filter recorded or suggested paths, case-insensitive. Unnamed copies without a hint will disappear. |
| `--contains "unique text"` | Find a case-sensitive literal in a copy. Avoid putting secrets in shell history. |
| `--before 2026-06-15T12:00:00Z` | Keep observations up to a time with an explicit offset. Undated blobs are excluded. |
| `--history DIR` | Point at a specific editor `User/History` directory instead of auto-detection. Repeat for multiple profiles. |
| `--no-git`, `--no-editors`, `--no-match` | Skip Git, editor history or similarity matching respectively. |
| `--include-same` | Also show named copies identical to disk. |
| `--limit 500`, `--max-bytes 1048576` | Adjust the candidate cap per provider and maximum bytes per copy. |

## For coding agents

```sh
afterreset scan ../my-project --json
```

A scan returns metadata with IDs, paths, sizes, timestamps, evidence and hashes. File contents are omitted. Use `diff --id ID --json` for a focused preview. Inspect warnings and repeat source options on every command. See the [JSON contract](docs/agent-api.md) and [portable skill](skills/afterreset/SKILL.md).

## Limits worth knowing

- A copy must still exist somewhere. No disk carving, unsaved buffer access or invented missing lines. Results are UTF-8 text without NUL bytes. Git filters and line endings may make staged bytes differ from the old working file.
- Git examines staged changes, dangling blobs, then changed stash entries including the index and untracked snapshots. It needs the repository root. Object checks can take time on large repositories. Git subprocesses time out after 60 seconds each.
- Local editor profiles use indexed `file:` entries. Remote editor histories and nonstandard profile locations may need manual recovery. The optional agent reader supports [specific JSONL records](docs/sources.md). Formats and retention vary.
- Scans stop at 32 MiB of evidence. Path hints use a bounded sample of up to 2,500 file paths and 300,000 informative line entries. Diffs are previews. Export keeps the full selected bytes.
- A changed version may be older than the file on disk. Review the date, evidence and diff. A clean scan only means no matching copy was found within these limits.

[Contributing](CONTRIBUTING.md) · [Source coverage](docs/sources.md) · [MIT license](LICENSE)
