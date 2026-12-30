"""Provider interface. A snapshot describes one piece of evidence."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Snapshot:
    path: str | None
    data: bytes
    source: str
    ref: str
    when: float | None = None
    kind: str = "copy"
