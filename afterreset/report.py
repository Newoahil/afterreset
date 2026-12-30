"""Generate a standalone, offline review document."""

from __future__ import annotations

import json
import secrets
from importlib.resources import files

from .recovery import Candidate


def render(candidates: list[Candidate], warnings: list[str], demo: bool = False) -> bytes:
    budget = 8 * 1024 * 1024
    items = []
    for c in candidates:
        diff = c.diff(400) if budget > 0 else ["Diff budget reached. See the full copy."]
        budget -= sum(len(line.encode()) for line in diff)
        items.append({**c.info(), "text": c.data.decode(), "diff": diff})
    model = {"demo": demo, "warnings": warnings, "items": items}
    # Keep user-controlled text inside a single JSON value and out of HTML syntax.
    data = json.dumps(model, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    page = files("afterreset").joinpath("report.html").read_text(encoding="utf-8")
    return page.replace("__NONCE__", secrets.token_urlsafe(24)).replace("__DATA__", data).encode()
