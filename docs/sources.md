# What counts as evidence

AfterReset uses surviving text. A path and an observation time describe the source that supplied them. Neither proves which revision a person wanted to keep.

| Provider | Inputs | Limitations |
| --- | --- | --- |
| Git | Staged additions and modifications, [dangling blobs](https://git-scm.com/docs/git-fsck), tracked changes in stash worktrees and indexes, untracked stash entries | Requires a local Git executable and a `.git` entry at the project root. Checks only the selected repository. Index entries and anonymous objects have no reliable timestamp. |
| Editor history | Local `User/History/*/entries.json` and the entries they reference | Supports the [VS Code history format](https://github.com/microsoft/vscode/blob/main/src/vs/workbench/services/workingCopy/common/workingCopyHistoryService.ts). Requires a local file URI. Indexes over 2 MiB are skipped. Checks the newest matching entries first. |
| Claude Code, opt in | `~/.claude/projects/**/*.jsonl` with referenced `file-history` backups, complete Write inputs and supported original-file results | Only physical backup files are labelled `copy`. Logged text is `recorded`. Patch fragments and shell commands are ignored. |
| Codex, opt in | JSONL under `~/.codex/sessions` and `archived_sessions`, including patch completion records with add/delete contents, plus complete Add File sections from supported patch calls | All logged text is `recorded`. Update hunks are ignored. Relative names require a recorded working directory. |

Editor detection uses the current user's standard application data directory on Windows, macOS or Linux. The recognized application directories are Code, Code - Insiders, Cursor, VSCodium and Windsurf. Custom locations can be supplied with `--history`.

Opting into agent sources means scanning local session files, potentially including unrelated projects, to identify entries for the requested root. It checks Claude Code first, then Codex. Per agent, it considers up to 2,048 newest logs by modification time, reads up to 256 MiB, and skips individual JSONL records over 8 MiB. Records within a log are read in file order. The candidate limit is shared by the two agents.

Candidate caps and byte budgets apply **before** scan filters. Limiting results with `--path` or `--contains` does not extend those budgets. Use source flags to narrow a large scan. The source order is Git, editor history, then optional agents. Results can include old work unrelated to an incident.

The report embeds the selected text and bounded diff previews. It needs no server or network. Keep it and any exports private. A browser download goes to your browser's chosen destination. CLI exports create a new directory outside the source project. A write failure can leave partial output there.
