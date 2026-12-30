"""Recover path hints from the lines shared with other local copies."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

from .safety import current_file

MAX_FILES = 2500
MAX_LINES = 300_000


@dataclass(frozen=True)
class Hint:
    path: str
    shared_lines: int
    similarity: int


def signatures(data: bytes) -> set[bytes]:
    # A repeated brace or blank line says little about a file's identity.
    return {line for raw in data.splitlines() if 8 <= len(line := raw.strip()) <= 512}


class Matcher:
    def __init__(self, copies: Iterable[tuple[str, bytes]]):
        self.lines: dict[bytes, list[int]] = defaultdict(list)
        self.sizes: list[tuple[str, int]] = []
        budget = MAX_LINES
        for name, data in copies:
            lines = signatures(data)
            if len(lines) < 2:
                continue
            if len(lines) > budget:
                break
            budget -= len(lines)
            for line in lines:
                self.lines[line].append(len(self.sizes))
            self.sizes.append((name, len(lines)))

    def suggest(self, data: bytes) -> Hint | None:
        """Prefer silence for ties, near-ties and weak overlaps."""
        unique = signatures(data)
        overlap = Counter(i for line in unique for i in self.lines.get(line, ()))
        scores: dict[str, tuple[float, int]] = {}
        for i, count in overlap.items():
            if count >= 2:
                name, size = self.sizes[i]
                score = 2 * count / (size + len(unique))
                scores[name] = max((score, count), scores.get(name, (0.0, 0)))
        ranked = sorted(scores, key=scores.get, reverse=True)
        if not ranked:
            return None
        best = ranked[0]
        score, count = scores[best]
        if score < 0.5 or (len(ranked) > 1 and score - scores[ranked[1]][0] < 0.1):
            return None
        return Hint(best, count, round(score * 100))


def build_matcher(
    root: Path, saved: list[tuple[str, bytes]], tracked: Iterable[str], max_bytes: int
) -> Matcher:
    def examples():
        yield from saved
        seen = set()
        budget = 32 * 1024 * 1024
        for path in chain((name for name, _ in saved), tracked):
            if path in seen:
                continue
            seen.add(path)
            _, data = current_file(root, path, min(max_bytes, budget))
            if data:
                yield path, data
                budget -= len(data)
            if not budget or len(seen) >= MAX_FILES:
                break

    return Matcher(examples())
