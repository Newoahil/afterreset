"""Read index, dangling and stash blobs without checking anything out."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from .model import Snapshot
from .safety import safe_path

_OID = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_RAW = (
    "--raw",
    "-z",
    "--no-abbrev",
    "--no-renames",
    "--no-color",
    "--ignore-submodules=all",
    "--no-ext-diff",
    "--no-textconv",
)


class _Git:
    def __init__(self, root: Path, executable: str, warn: Callable[[str], None]):
        self.warn = warn
        self.command = [
            executable,
            "--no-pager",
            "-C",
            str(root),
            "-c",
            "core.fsmonitor=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "log.showSignature=false",
            "-c",
            "gc.auto=0",
        ]
        # In particular, ignore inherited GIT_DIR, GIT_INDEX_FILE, config and
        # trace destinations. Disallow all transports even on older Git.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            LC_ALL="C",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_OPTIONAL_LOCKS="0",
            GIT_CEILING_DIRECTORIES=str(root.resolve().parent),
            GIT_NO_LAZY_FETCH="1",
            GIT_ALLOW_PROTOCOL="",
            GIT_TERMINAL_PROMPT="0",
        )

    def run(self, *args: str, data: bytes = b"") -> bytes:
        try:
            result = subprocess.run(
                [*self.command, *args],
                check=False,
                input=data,
                env=self.env,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            self.warn(f"Git {args[0]} timed out after 60s. Retry on a local copy.")
            return b""
        except OSError:
            self.warn(f"Could not run Git {args[0]}. Check your Git installation.")
            return b""
        if result.returncode:
            self.warn(f"Git {args[0]} failed. Check access and repository integrity.")
            # fsck can report valid dangling objects alongside unrelated issues.
            if args[0] != "fsck":
                return b""
        return result.stdout


def _open(root: Path, warn: Callable[[str], None]) -> _Git | None:
    if not (root / ".git").exists():
        return None
    executable = shutil.which("git")
    if not executable:
        warn("Git evidence skipped. Install Git or add it to PATH.")
        return None
    if Path(executable).resolve().is_relative_to(root.resolve()):
        warn("Git evidence skipped. Use a Git executable outside the scanned project.")
        return None
    return _Git(root, executable, warn)


def _path(raw: bytes) -> str | None:
    try:
        path = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return path if safe_path(path) else None


def tracked(root: Path, limit: int) -> Iterator[str]:
    """Return at most limit tracked paths for optional similarity matching."""
    git = _open(root, lambda _: None)
    if git and limit > 0:
        raw = git.run("ls-files", "-z", "--cached", "--")
        for name in raw.split(b"\0", limit)[:limit]:
            if (path := _path(name)) is not None:
                yield path


@dataclass(frozen=True)
class _Entry:
    oid: bytes
    path: str | None
    source: str
    when: float | None = None
    label: str = ""


def _changes(raw: bytes, headers: dict[bytes, tuple[float, str]] | None = None) -> Iterator[_Entry]:
    # -z separates the raw record and its path. Renames are disabled so
    # even paths containing tabs, newlines or a leading colon are unambiguous.
    records = iter(raw.split(b"\0"))
    when, label = None, ""
    for record in records:
        if headers and record in headers:
            when, label = headers[record]
            continue
        if not record.startswith(b":"):
            continue
        path = _path(next(records, b""))
        fields = record.split()
        if path is None or len(fields) != 5 or fields[1] not in (b"100644", b"100755"):
            continue  # unsafe names, deleted entries, symlinks and submodules
        oid = fields[3]
        if _OID.fullmatch(oid) and oid.strip(b"0"):
            yield _Entry(oid, path, "git-stash" if headers else "git-index", when, label)


def _stashes(git: _Git, limit: int) -> Iterator[_Entry]:
    listing = git.run(
        "stash",
        "list",
        "--format=%H %ct %P",
        "--no-show-signature",
        "--no-patch",
        f"--max-count={limit + 1}",
    )
    # A stash's first parent is the base, the second is the index, and the
    # optional third is a root commit containing otherwise untracked files.
    requests = []
    headers = {}
    for number, line in enumerate(listing.splitlines()):
        if number == limit:
            git.warn(f"Git stash limit reached ({limit}). Increase the limit for older stashes.")
            break
        fields = line.split()
        if len(fields) not in (4, 5):
            continue
        work, timestamp, base, index, *extra = fields
        if not all(_OID.fullmatch(x) for x in (work, base, index, *extra)):
            continue
        if not timestamp.isdigit() or len(timestamp) > 11:
            continue
        for oid, part in zip((work, index, *extra), ("worktree", "index", "untracked")):
            requests.append(oid + (b" " + base if part != "untracked" else b"") + b"\n")
            headers[oid] = (float(timestamp), f"stash@{{{number}}} {part} ")
    if not requests:
        return
    raw = git.run("diff-tree", "--stdin", "--root", "-r", *_RAW, data=b"".join(requests))
    seen = set()
    for item in _changes(raw, headers):
        # A staged-only change also appears in the worktree snapshot.
        key = (item.path, item.oid)
        if key not in seen:
            seen.add(key)
            yield item


def _candidates(git: _Git, limit: int) -> Iterator[_Entry]:
    yield from _changes(git.run("diff", "--cached", *_RAW, "--"))
    for line in git.run("fsck", "--full", "--dangling", "--no-progress").splitlines():
        if line.startswith(b"dangling blob "):
            oid = line.removeprefix(b"dangling blob ")
            if _OID.fullmatch(oid):
                yield _Entry(oid, None, "git-blob")
    yield from _stashes(git, limit)


def _contents(git: _Git, batch: list[tuple[_Entry, int]]) -> Iterator[Snapshot]:
    raw = git.run("cat-file", "--batch", data=b"".join(e.oid + b"\n" for e, _ in batch))
    offset = 0
    for entry, size in batch:
        header = entry.oid + b" blob " + str(size).encode() + b"\n"
        start = offset + len(header)
        end = start + size
        if not raw.startswith(header, offset) or raw[end : end + 1] != b"\n":
            git.warn("Git objects changed or were unavailable during scan. Retry on a stable copy.")
            return
        ref = entry.label + entry.oid[:12].decode()
        yield Snapshot(entry.path, raw[start:end], entry.source, ref, entry.when)
        offset = end + 1


def scan(
    root: Path, *, max_bytes: int, limit: int, warn: Callable[[str], None]
) -> Iterator[Snapshot]:
    """Inspect at most limit candidates, checking size before reading any blob."""
    git = _open(root, warn)
    if not git or limit <= 0:
        return
    entries = list(islice(_candidates(git, limit), limit + 1))
    if not entries:
        return
    if len(entries) > limit:
        warn(f"Git candidate limit reached ({limit}). Increase the limit to inspect more.")
        entries.pop()
    sizes = git.run("cat-file", "--batch-check", data=b"".join(e.oid + b"\n" for e in entries))
    batch = []
    total = oversized = missing = 0
    for entry, row in zip(entries, sizes.splitlines()):
        fields = row.split()
        if len(fields) != 3 or fields[:2] != [entry.oid, b"blob"] or not fields[2].isdigit():
            missing += 1
            continue
        size = int(fields[2])
        if size > max_bytes:
            oversized += 1
            continue
        if batch and total + size > 4 * 1024 * 1024:
            yield from _contents(git, batch)
            batch, total = [], 0
        batch.append((entry, size))
        total += size
    if batch:
        yield from _contents(git, batch)
    if oversized:
        warn(f"Git skipped {oversized} blob(s) above the size limit of {max_bytes} bytes.")
    if missing:
        warn(f"Git could not read {missing} blob(s) locally. Try a complete local clone.")
