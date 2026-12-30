"""Local file boundaries shared by scans, diffs and exports."""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from pathlib import Path

_DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])")

PRIVATE = {
    ".git",
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".npmrc",
    ".netrc",
    ".pypirc",
    "credentials",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
}


def safe_path(name: str) -> bool:
    """Require portable, relative file names. Ignore common sensitive paths."""
    if not name or any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in name):
        return False
    for component in name.split("/"):
        part = component.casefold()
        if (
            not part
            or part in PRIVATE
            or part == ".env"
            or part.startswith(".env.")
            or part.endswith((".", " ", ".pem", ".p12", ".pfx", ".key", ".env"))
            or any(c in part for c in '\\:<>"|?*')
            or _DEVICE.fullmatch(part.partition(".")[0].rstrip())
        ):
            return False
    return True


def is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def text_file(data: bytes) -> bool:
    if b"\0" in data:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def current_file(root: Path, name: str, max_bytes: int) -> tuple[str, bytes | None]:
    """Read only regular files under a resolved root, skipping links and junctions."""
    if not safe_path(name):
        return "unreadable", None
    path = root
    try:
        for component in name.split("/"):
            path = path / component
            info = path.lstat()
            if is_link(info):
                return "unreadable", None
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            return "unreadable", None
        with path.open("rb") as file:
            data = file.read(max_bytes + 1)
        if len(data) <= max_bytes and text_file(data):
            return "changed", data
    except FileNotFoundError:
        return "missing", None
    except OSError:
        pass
    return "unreadable", None


def destination(root: Path | None, target: Path) -> Path:
    """A new leaf under an existing, resolved directory, outside the project."""
    if not target.name or target.name in (".", ".."):
        raise ValueError("Choose a new output name.")
    if os.name == "nt" and (
        ":" in target.name
        or target.name.endswith((".", " "))
        or _DEVICE.fullmatch(target.name.partition(".")[0].lower().rstrip())
    ):
        raise ValueError("Choose a regular Windows file or directory name.")
    parent = target.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("The output parent must be a directory.")
    target = parent / target.name
    if root is not None and target.is_relative_to(root.resolve()):
        raise ValueError("Choose an output outside the project, e.g. a sibling path.")
    if os.path.lexists(target):
        raise ValueError("Output already exists. Choose a new name.")
    return target


def write_new(target: Path, data: bytes) -> None:
    with os.fdopen(
        os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600),
        "wb",
    ) as stream:
        stream.write(data)
