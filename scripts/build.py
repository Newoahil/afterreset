"""Build a reproducible, standard-library-only Python zipapp."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "dist" / "afterreset.pyz"
FILES = (
    "LICENSE",
    "afterreset/__init__.py",
    "afterreset/__main__.py",
    "afterreset/agentstore.py",
    "afterreset/cli.py",
    "afterreset/demo.py",
    "afterreset/editors.py",
    "afterreset/gitstore.py",
    "afterreset/matching.py",
    "afterreset/model.py",
    "afterreset/recovery.py",
    "afterreset/report.html",
    "afterreset/report.py",
    "afterreset/safety.py",
)
ENTRY_POINT = "from afterreset.cli import main\n\nraise SystemExit(main())\n"


def build() -> bytes:
    buffer = BytesIO()
    buffer.write(b"#!/usr/bin/env python3\n")
    with ZipFile(buffer, mode="w") as archive:
        for name in ("__main__.py", *FILES):
            # Normalize newlines, permissions, host OS and timestamp. Store
            # uncompressed so the bytes do not depend on the zlib version.
            text = ENTRY_POINT if name == "__main__.py" else (ROOT / name).read_text("utf-8")
            info = ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


if __name__ == "__main__":
    data = build()
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_bytes(data)
    OUTPUT.chmod(0o755)
    print(f"{sha256(data).hexdigest()}  {OUTPUT.relative_to(ROOT).as_posix()}")
