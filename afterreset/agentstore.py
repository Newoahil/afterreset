"""Read full versions from local session records. Never run a recorded command."""

from __future__ import annotations

import heapq
import json
import re
import stat
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

from .model import Snapshot
from .safety import is_link, safe_path

_MAX_LINE = 8 * 1024 * 1024
_MAX_LOG_BYTES = 256 * 1024 * 1024  # Per agent, most recently modified logs first.
_MAX_LOGS = 2048


def _plain(path: Path, directory: bool = False) -> bool:
    """Skip symlinks, junctions, devices and FIFOs."""
    try:
        info = path.lstat()
    except OSError:
        return False
    if is_link(info):
        return False
    if directory:
        return stat.S_ISDIR(info.st_mode)
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _logs(folder: Path, warn: Callable[[str], None], depth: int = 0):
    if depth > 8 or not _plain(folder, directory=True):
        return
    try:
        for child in folder.iterdir():
            if child.suffix == ".jsonl" and _plain(child):
                yield child.lstat().st_mtime, child
            elif _plain(child, directory=True):
                yield from _logs(child, warn, depth + 1)
    except OSError:
        warn("Some agent logs could not be listed.")


def _records(folders: list[Path], warn: Callable[[str], None]):
    logs = heapq.nlargest(
        _MAX_LOGS + 1, (item for folder in folders for item in _logs(folder, warn))
    )
    if len(logs) > _MAX_LOGS:
        warn(f"Scanned only the {_MAX_LOGS} newest session logs for an agent.")
    remaining = _MAX_LOG_BYTES
    for _, log in logs[:_MAX_LOGS]:
        try:
            with log.open("rb") as stream:
                number = 0
                while True:
                    line = stream.readline(min(remaining, _MAX_LINE) + 1)
                    if not line:
                        break
                    number += 1
                    remaining -= len(line)
                    if len(line) > _MAX_LINE:
                        warn("Skipped oversized agent records.")
                        while not line.endswith(b"\n") and remaining >= 0:
                            line = stream.readline(min(remaining, _MAX_LINE) + 1)
                            remaining -= len(line)
                            if not line:
                                break
                        line = b""
                    if remaining < 0:
                        warn("Reached the session log byte budget for an agent.")
                        return
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except (ValueError, RecursionError):
                        warn("Skipped unreadable agent records.")
                        continue
                    if isinstance(row, dict):
                        yield log, number, row
        except OSError:
            warn("Some agent logs could not be read.")


def _project_path(root: Path, cwd: object, raw: object) -> str | None:
    # Only classify the recorded name. Never open a file at a logged path.
    if not isinstance(raw, str) or not raw or len(raw) > 4096:
        return None
    path = Path(raw)
    if not path.is_absolute():
        if path.anchor or not isinstance(cwd, str) or not Path(cwd).is_absolute():
            return None
        path = Path(cwd) / path
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        return None
    return relative if safe_path(relative) else None


def _when(value: object) -> float | None:
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                value = stamp.timestamp()
                if 0 <= value < 253402300799:
                    return value
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _added(patch: str):
    """Require a complete patch envelope and a contiguous, all-plus Add section."""
    lines = patch.replace("\r\n", "\n").rstrip("\n").split("\n")
    if lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        return
    i = 1
    while i < len(lines) - 1:
        header = lines[i]
        i += 1
        if not header.startswith("*** Add File: "):
            continue
        start = i
        while lines[i].startswith("+"):
            i += 1
        if i > start and lines[i].startswith(
            ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** End Patch")
        ):
            yield (
                header.removeprefix("*** Add File: "),
                "".join(line[1:] + "\n" for line in lines[start:i]),
            )


def _codex(row: dict):
    payload = row.get("payload")
    if not isinstance(payload, dict):
        return
    if row.get("type") == "event_msg" and payload.get("type") == "patch_apply_end":
        changes = payload.get("changes")
        if isinstance(changes, dict):
            for name, change in changes.items():
                if isinstance(change, dict) and change.get("type") in ("add", "delete"):
                    yield name, change.get("content")
    elif row.get("type") == "response_item" and payload.get("name") == "apply_patch":
        if payload.get("type") == "custom_tool_call":
            patch = payload.get("input")
        elif payload.get("type") == "function_call":
            try:
                args = json.loads(payload.get("arguments"))
            except (TypeError, ValueError, RecursionError):
                return
            patch = args.get("patch") if isinstance(args, dict) else None
        else:
            return
        if isinstance(patch, str):
            yield from _added(patch)


def _claude_versions(row: dict):
    # Some Edit/Write results retain the entire previous text, even when the
    # external checkpoint has expired. Never infer a file from a partial patch.
    result = row.get("toolUseResult")
    if row.get("type") == "user" and isinstance(result, dict):
        yield result.get("filePath"), result.get("originalFile")
        return
    message = row.get("message")
    if row.get("type") != "assistant" or not isinstance(message, dict):
        return
    blocks = message.get("content")
    if not isinstance(blocks, list):
        return
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        inputs = block.get("input")
        if block.get("name") == "Write" and isinstance(inputs, dict):
            yield inputs.get("file_path"), inputs.get("content")


def _backups(
    home: Path,
    session: str,
    row: dict,
    root: Path,
    cwd: object,
    ref: str,
    seen: set[tuple[str, str]],
    max_bytes: int,
    warn: Callable[[str], None],
) -> Iterator[Snapshot]:
    snapshot = row.get("snapshot")
    if not isinstance(snapshot, dict) or not re.fullmatch(r"[a-zA-Z0-9_-]+", session):
        return
    backups = snapshot.get("trackedFileBackups")
    if not isinstance(backups, dict):
        return
    folder = home / "file-history" / session
    for raw, entry in backups.items():
        name = _project_path(root, cwd, raw)
        if not name or not isinstance(entry, dict):
            continue
        key = entry.get("backupFileName")
        if not isinstance(key, str) or not re.fullmatch(r"[\w-]+@v[0-9]+", key):
            continue
        if (name, key) in seen:
            continue
        seen.add((name, key))
        backup = folder / key
        if not (_plain(folder.parent, True) and _plain(folder, True) and _plain(backup)):
            warn("Some Claude checkpoints were missing or unsafe to open.")
            continue
        try:
            with backup.open("rb") as stream:
                data = stream.read(max_bytes + 1)
        except OSError:
            warn("Some Claude checkpoints could not be read.")
            continue
        if len(data) > max_bytes:
            warn("Skipped agent files larger than the per-file byte limit.")
            continue
        when = _when(entry.get("backupTime") or snapshot.get("timestamp"))
        yield Snapshot(name, data, "claude", ref, when)


def scan(
    root: Path,
    *,
    max_bytes: int,
    limit: int,
    warn: Callable[[str], None],
    claude: Path | None = None,
    codex: Path | None = None,
) -> Iterator[Snapshot]:
    """Limit combined results. Recorded calls are evidence of intent, even if rejected."""
    if limit <= 0 or max_bytes < 0:
        return
    root = root.absolute()
    claude = claude or Path.home() / ".claude"
    codex = codex or Path.home() / ".codex"
    notices: set[str] = set()

    def once(message: str):
        if message not in notices:
            notices.add(message)
            warn(message)

    for source, home, folders in (
        ("claude", claude, [claude / "projects"]),
        ("codex", codex, [codex / "sessions", codex / "archived_sessions"]),
    ):
        if not _plain(home, directory=True):
            continue
        previous = None
        seen: set[tuple[str, str]] = set()
        cwd = None
        for log, line, row in _records(folders, once):
            if log != previous:
                previous = log
                cwd = None
                seen.clear()
            ref = re.sub(r"[^a-zA-Z0-9_-]", "_", log.stem[-16:]) + f":{line}"
            if source == "claude":
                cwd = row.get("cwd", cwd)
                if row.get("type") == "file-history-snapshot":
                    for saved in _backups(
                        home, log.stem, row, root, cwd, ref, seen, max_bytes, once
                    ):
                        yield saved
                        limit -= 1
                        if limit == 0:
                            once("Reached the agent snapshot limit.")
                            return
                calls = _claude_versions(row)
            else:
                payload = row.get("payload")
                if row.get("type") in ("session_meta", "turn_context") and isinstance(
                    payload, dict
                ):
                    cwd = payload.get("cwd", cwd)
                calls = _codex(row)
            for raw, content in calls:
                name = _project_path(root, cwd, raw)
                if not name or not isinstance(content, str):
                    continue
                try:
                    data = content.encode("utf-8")
                except UnicodeEncodeError:
                    once("Skipped invalid Unicode in an agent record.")
                    continue
                if len(data) > max_bytes:
                    once("Skipped agent files larger than the per-file byte limit.")
                    continue
                yield Snapshot(name, data, source, ref, _when(row.get("timestamp")), "recorded")
                limit -= 1
                if limit == 0:
                    once("Reached the agent snapshot limit.")
                    return
