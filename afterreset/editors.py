"""Read local VS Code family history. Only fetch bodies for this project."""

from __future__ import annotations

import heapq
import json
import os
import re
import stat
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .model import Snapshot
from .safety import is_link, safe_path

_EDITORS = {
    "vscode": "Code",
    "vscode-insiders": "Code - Insiders",
    "cursor": "Cursor",
    "windsurf": "Windsurf",
    "vscodium": "VSCodium",
}
_MAX_INDEX = 2 * 1024 * 1024
_UNSAFE = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff\\]")


def _defaults() -> dict[str, Path]:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        if not base.is_absolute():
            base = Path.home() / ".config"
    return {key: base / app / "User/History" for key, app in _EDITORS.items()}


def _relative(resource: object, root: Path) -> str | None:
    if not isinstance(resource, str) or _UNSAFE.search(resource):
        return None
    try:
        uri = urlsplit(resource)
        if uri.scheme != "file" or uri.netloc.lower() not in {"", "localhost"}:
            return None
        if uri.query or uri.fragment or re.search(r"%(?![0-9a-fA-F]{2})|%2[fF]", uri.path):
            return None
        local = unquote(uri.path, errors="strict")
        if _UNSAFE.search(local) or local.startswith("//") or ".." in local.split("/"):
            return None
        # VS Code commonly writes Windows drive letters as file:///c%3A/...
        if os.name == "nt" and re.match(r"^/[a-zA-Z]:/", local):
            local = local[1:]
        relative = Path(local).relative_to(root)
        if not safe_path(relative.as_posix()):
            return None
        current = root
        for part in relative.parts:
            current /= part
            try:
                if is_link(current.lstat()):
                    return None
            except FileNotFoundError:
                break  # The file or even the whole project may be gone.
        return relative.as_posix()
    except (OSError, ValueError):
        return None


def _regular(path: Path, maximum: int) -> bool:
    info = path.lstat()
    return (
        stat.S_ISREG(info.st_mode)
        and not is_link(info)
        and info.st_nlink == 1
        and info.st_size <= maximum
    )


def _read(path: Path, maximum: int) -> bytes:
    if not _regular(path, maximum):
        raise ValueError("unsafe or oversized file")
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("file grew while scanning")
    return data


def _entries(
    history: Path, root: Path, max_bytes: int, skipped: Counter[str]
) -> Iterator[tuple[float | None, str, Path]]:
    try:
        if is_link(history.lstat()):
            skipped["linked history directory"] += 1
            return
        folders = sorted(history.iterdir())
    except FileNotFoundError:
        return
    except OSError:
        skipped["unreadable history directory"] += 1
        return

    for folder in folders:
        try:
            info = folder.lstat()
            if is_link(info) or not stat.S_ISDIR(info.st_mode):
                continue
            index = json.loads(_read(folder / "entries.json", _MAX_INDEX))
            if not isinstance(index, dict) or not isinstance(index.get("entries"), list):
                raise TypeError("invalid history index")
        except (OSError, ValueError, TypeError, RecursionError):
            skipped["unreadable or invalid index"] += 1
            continue
        name = _relative(index.get("resource"), root)
        if name is None:
            continue
        for entry in index["entries"]:
            ref = entry.get("id") if isinstance(entry, dict) else None
            if (
                not isinstance(ref, str)
                or "/" in ref
                or not safe_path(ref)
                or ref.lower() == "entries.json"
            ):
                skipped["invalid entry"] += 1
                continue
            path = folder / ref
            try:
                if not _regular(path, max_bytes):
                    skipped["unsafe or oversized copy"] += 1
                    continue
            except OSError:
                skipped["missing or unreadable copy"] += 1
                continue
            millis = entry.get("timestamp")
            when = None
            if type(millis) in (int, float) and 0 <= millis < 253402300799000:
                when = millis / 1000
            yield when, name, path


def scan(
    root: Path,
    *,
    max_bytes: int,
    limit: int,
    warn: Callable[[str], None],
    histories: dict[str, Path] | None = None,
) -> Iterator[Snapshot]:
    """Yield the newest matching copies across all selected editor profiles."""
    if limit <= 0:
        return
    root = root.absolute()
    try:
        if is_link(root.lstat()):
            warn("Editor history skipped for a linked project root.")
            return
    except FileNotFoundError:
        pass
    except OSError:
        warn("Editor history skipped for an unreadable project root.")
        return
    if histories is None:
        histories = _defaults()
    skipped: Counter[str] = Counter()
    candidates = (
        (when, source, name, path)
        for source, history in histories.items()
        for when, name, path in _entries(history, root, max_bytes, skipped)
    )
    # Bound retained metadata and read only the selected bodies, newest first.
    newest = heapq.nlargest(limit + 1, candidates, key=lambda row: row[0] or 0)
    if len(newest) > limit:
        warn(f"Editor history limited to the newest {limit} copies.")
    for when, source, name, path in newest[:limit]:
        try:
            data = _read(path, max_bytes)
        except (OSError, ValueError):
            skipped["missing or unreadable copy"] += 1
            continue
        yield Snapshot(name, data, source, path.name, when)
    for reason, count in skipped.items():
        warn(f"Editor history skipped {count} ({reason}).")
