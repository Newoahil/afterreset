"""Group copies, compare them with disk, then export explicit selections."""

from __future__ import annotations

import difflib
import hashlib
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .matching import Hint, build_matcher
from .model import Snapshot
from .safety import current_file, destination, safe_path, text_file, write_new

BUDGET = 32 * 1024 * 1024


def display(value: str) -> str:
    return "".join(
        ch
        if ch in "\n\t" or unicodedata.category(ch) not in {"Cc", "Cf", "Cs"}
        else f"\\u{ord(ch):04x}"
        for ch in value
    )


def iso(when: float | None) -> str | None:
    if when is None:
        return None
    instant = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=when)
    return instant.isoformat().replace("+00:00", "Z")


@dataclass
class Candidate:
    path: str | None
    data: bytes
    evidence: list[Snapshot]
    status: str
    current: bytes | None
    hint: Hint | None = None

    @property
    def id(self) -> str:
        payload = (self.path or "").encode() + b"\0" + self.data
        return hashlib.sha256(payload).hexdigest()[:16]

    @property
    def export_name(self) -> str:
        return self.path or f"_unplaced/{self.id}.txt"

    @property
    def timestamp(self) -> float | None:
        return max((s.when for s in self.evidence if s.when is not None), default=None)

    def info(self) -> dict:
        return {
            "id": self.id,
            "path": self.path,
            "status": self.status,
            "hint": asdict(self.hint) if self.hint else None,
            "bytes": len(self.data),
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "latest_observation": iso(self.timestamp),
            "evidence": [
                {"source": s.source, "ref": display(s.ref), "when": iso(s.when), "kind": s.kind}
                for s in self.evidence
            ],
            "export_path": self.export_name,
        }

    def diff(self, limit: int = 1000) -> list[str]:
        """Bound previews. The downloadable text always contains the complete copy."""
        if max(len(self.current or b""), len(self.data)) > 262144:
            return ["Preview too large. Inspect the full copy separately."]
        before = (self.current or b"").decode().replace("\r\n", "\n").splitlines(keepends=True)
        after = self.data.decode().replace("\r\n", "\n").splitlines(keepends=True)
        if max(len(before), len(after)) > 5000:
            return ["Preview too large. Inspect the full copy separately."]
        if self.current is None:
            lines = ("+" + line for line in after)
        else:
            lines = difflib.unified_diff(before, after, fromfile="on disk", tofile="candidate")
        result = []
        for index, line in enumerate(lines):
            if index == limit:
                result.append("… preview truncated …")
                break
            result.append(display(line.rstrip("\r\n")[:2048]) + (" …" if len(line) > 2049 else ""))
            if not line.endswith("\n"):
                result.append("\\ No newline at end of file")
        if not result and not self.data:
            return ["(empty file)"]
        if not result and self.current != self.data:
            return ["Line endings differ."]
        return result


def collect(
    root: Path,
    snapshots: Iterable[Snapshot],
    *,
    max_bytes: int,
    tracked: Iterable[str] = (),
    warn: Callable[[str], None],
    match: bool = True,
) -> list[Candidate]:
    groups: dict[tuple[str | None, bytes], list[Snapshot]] = defaultdict(list)
    names: dict[bytes, set[str]] = defaultdict(set)
    budget = BUDGET
    skipped = 0
    for item in snapshots:
        if (
            (item.path is not None and not safe_path(item.path))
            or len(item.data) > max_bytes
            or not text_file(item.data)
        ):
            skipped += 1
            continue
        budget -= len(item.data)
        if budget < 0:
            warn("Stopped at 32 MiB of evidence. Try fewer sources or smaller files.")
            break
        if item.path is not None:
            names[item.data].add(item.path)
        groups[item.path, item.data].append(item)
    if skipped:
        warn(f"Skipped {skipped} unsafe, sensitive, oversized or non-UTF-8 copies.")

    # Identical bytes link to a named snapshot only if there is exactly one such path.
    for data, paths in names.items():
        if len(paths) == 1 and (None, data) in groups:
            named = groups[next(iter(paths)), data]
            if any(e.kind == "copy" for e in named):
                named.extend(groups.pop((None, data)))

    matcher = None
    if match and any(path is None for path, _ in groups):
        saved = [(path, data) for path, data in groups if path]
        matcher = build_matcher(root, saved, tracked, max_bytes)
    results = []
    cache: dict[str, tuple[str, bytes | None]] = {}
    budget = BUDGET
    for (path, data), evidence in groups.items():
        hint = matcher.suggest(data) if not path and matcher else None
        compare = path or (hint.path if hint else None)
        if compare and compare not in cache:
            cache[compare] = current_file(root, compare, min(max_bytes, budget))
            budget -= len(cache[compare][1] or b"")
        status, current = cache.get(compare, ("unplaced", None))
        if path is None:
            status = "unplaced"
        elif current == data:
            status = "same"
        results.append(Candidate(path, data, evidence, status, current, hint))
    priority = {"missing": 0, "changed": 1, "unplaced": 2, "unreadable": 3, "same": 4}
    return sorted(results, key=lambda c: (priority[c.status], -(c.timestamp or 0), c.id))


def select(candidates: list[Candidate], ids: list[str]) -> list[Candidate]:
    chosen = []
    for prefix in ids:
        matches = [c for c in candidates if c.id.startswith(prefix.lower())]
        if len(prefix) < 6 or len(matches) != 1:
            raise ValueError(
                f"Unknown or ambiguous ID {display(prefix)!r}. Rescan with the same options."
            )
        chosen.append(matches[0])
    return chosen


def export(root: Path, candidates: list[Candidate], out: Path) -> dict[str, str]:
    """One revision per filename. Preflight all paths before creating anything."""
    if not candidates:
        raise ValueError("Choose at least one version.")
    target = destination(root, out)
    files = set()
    parents = set()
    for candidate in candidates:
        name = candidate.export_name
        if not safe_path(name):
            raise ValueError("Invalid recovery path.")
        path = Path(unicodedata.normalize("NFC", name).casefold())
        if path in files or path in parents or files.intersection(path.parents):
            raise ValueError("Conflicting paths. Export each version into a different directory.")
        parents.update(path.parents)
        files.add(path)
    target.mkdir(mode=0o700)
    result = {}
    for candidate in candidates:
        file = target / candidate.export_name
        file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_new(file, candidate.data)
        result[candidate.id] = candidate.export_name
    return result
