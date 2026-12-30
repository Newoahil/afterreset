"""Public command-line interface and versioned agent output."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from itertools import chain
from pathlib import Path

from . import __version__, agentstore, editors, gitstore
from .demo import incident
from .matching import MAX_FILES
from .recovery import Candidate, collect, display, export, select
from .report import render
from .safety import destination, write_new


def positive(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 32 * 1024 * 1024:
        raise argparse.ArgumentTypeError("Expected a positive integer up to 33554432.")
    return number


def timestamp(value: str) -> float:
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.tzinfo:
            return instant.timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    raise argparse.ArgumentTypeError("Include time and UTC offset, e.g. 2026-06-15T12:00:00Z.")


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        prog="afterreset",
        description="Find surviving copies of uncommitted work. Scans never restore in place.",
    )
    cli.add_argument("--version", action="version", version=f"afterreset {__version__}")
    sub = cli.add_subparsers(dest="action", required=True)
    for action, help_text in [
        ("demo", "Try a synthetic incident without scanning any files"),
        ("scan", "Find copies in Git and editor history"),
        ("diff", "Preview one version against the file on disk"),
        ("export", "Copy selected versions to a fresh directory outside the project"),
    ]:
        command = sub.add_parser(action, help=help_text, description=help_text)
        command.add_argument("--json", action="store_true", help="Write one JSON object to stdout")
        if action in ("demo", "scan"):
            command.add_argument(
                "--html", type=Path, help="Write a new private offline HTML report"
            )
        if action == "demo":
            continue
        command.add_argument(
            "project",
            type=Path,
            nargs="?",
            default=Path("."),
            help="Original project root, even if deleted (default: current directory)",
        )
        sources = command.add_argument_group("evidence sources")
        sources.add_argument(
            "--agents", action="store_true", help="Also inspect local Claude Code and Codex history"
        )
        sources.add_argument(
            "--history",
            type=Path,
            action="append",
            metavar="DIR",
            help="Use this User/History instead of editor defaults, repeatable",
        )
        sources.add_argument("--no-editors", action="store_true", help="Skip editor history")
        sources.add_argument("--no-git", action="store_true", help="Skip Git")
        sources.add_argument(
            "--no-match", action="store_true", help="Skip line similarity hints for anonymous blobs"
        )
        sources.add_argument("--limit", type=positive, default=500, help="Per-provider limit (500)")
        sources.add_argument(
            "--max-bytes", type=positive, default=1048576, help="Maximum bytes per copy (1048576)"
        )
        if action == "scan":
            command.add_argument(
                "--contains", metavar="TEXT", help="Search file contents literally"
            )
            command.add_argument("--path", help="Substring of recorded or suggested path")
            command.add_argument(
                "--before",
                type=timestamp,
                metavar="ISO8601",
                help="Only observations at or before a time, excluding undated copies",
            )
            command.add_argument(
                "--include-same", action="store_true", help="Include copies identical to disk"
            )
        else:
            command.add_argument(
                "--id",
                required=True,
                action="append",
                metavar="ID",
                help="ID from scan (at least six characters)"
                + (", repeatable" if action == "export" else ""),
            )
        if action == "export":
            command.add_argument("--to", type=Path, required=True, help="New output directory")
    return cli


def scan(root: Path, args: argparse.Namespace, warnings: list[str]) -> list[Candidate]:
    if args.no_editors and args.history:
        raise ValueError("--history cannot be combined with --no-editors.")
    if args.no_git and args.no_editors and not args.agents:
        raise ValueError("Choose at least one source.")
    if root.exists() and not root.is_dir():
        raise ValueError("The project root must be a directory.")
    if not root.exists():
        warnings.append("Project folder missing. Checking historical paths only.")
    elif not args.no_git and not (root / ".git").exists():
        warnings.append("No .git at this path. Point to the repository root for Git evidence.")
    options = {"max_bytes": args.max_bytes, "limit": args.limit, "warn": warnings.append}
    sources = []
    if not args.no_git:
        sources.append(gitstore.scan(root, **options))
    if not args.no_editors:
        histories = None
        if args.history:
            histories = {}
            for i, folder in enumerate(args.history):
                if not folder.is_dir():
                    raise ValueError(
                        "History directory unavailable. Point --history to User/History."
                    )
                histories[f"editor-{i + 1}"] = folder
        sources.append(editors.scan(root, **options, histories=histories))
    if args.agents:
        sources.append(agentstore.scan(root, **options))
    tracked = gitstore.tracked(root, MAX_FILES) if not args.no_git else ()
    return collect(
        root,
        chain.from_iterable(sources),
        max_bytes=args.max_bytes,
        tracked=tracked,
        warn=warnings.append,
        match=not args.no_match,
    )


def filter_results(items: list[Candidate], args: argparse.Namespace) -> list[Candidate]:
    chosen = []
    for c in items:
        if c.status == "same" and not args.include_same:
            continue
        if args.contains and args.contains.encode() not in c.data:
            continue
        name = c.path or (c.hint.path if c.hint else "")
        if args.path and args.path.casefold() not in name.casefold():
            continue
        if args.before is not None:
            observations = [e for e in c.evidence if e.when is not None and e.when <= args.before]
            if not observations:
                continue
            c.evidence = observations
        chosen.append(c)
    return chosen


def summary(items: list[Candidate]) -> None:
    if not items:
        print("No matching versions. Check the original path or try another source.")
        return
    print(f"{'ID':16}  {'STATUS':10}  {'BYTES':>8}  {'SOURCE':20}  PATH")
    for c in items:
        name = c.path or (f"? {c.hint.path} ({c.hint.similarity}% overlap)" if c.hint else "?")
        source = "+".join(dict.fromkeys(e.source for e in c.evidence))
        if all(e.kind == "recorded" for e in c.evidence):
            source += "*"
        print(f"{c.id}  {c.status:10}  {len(c.data):8}  {source:20}  {name}")
    print(f"\n{len(items)} version(s). Use diff --id ID to inspect or export --id ID --to DIR.")
    if any(not c.path for c in items):
        print("? means the original name is unknown. Hints never determine an export path.")
    if any(all(e.kind == "recorded" for e in c.evidence) for c in items):
        print("* means logged text only. The operation may not have run.")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    warnings: list[str] = []
    result = {"schema": 1, "action": args.action, "warnings": warnings}
    try:
        demo = args.action == "demo"
        root = None if demo else args.project.resolve()
        items = incident() if demo else scan(root, args, warnings)
        if args.action == "scan":
            items = filter_results(items, args)
        if args.action in ("scan", "demo"):
            if args.html:
                target = destination(root, args.html)
                write_new(target, render(items, warnings, demo))
                result["report"] = str(target)
            result["candidates"] = [c.info() for c in items]
            if not args.json:
                if demo:
                    print("Synthetic demo. These IDs are examples only.\n")
                summary(items)
                if args.html:
                    print(f"Private report (contains code): {display(str(target))}")
        elif args.action == "diff":
            if len(args.id) != 1:
                raise ValueError("Choose one ID for diff.")
            (c,) = select(items, args.id)
            result.update(candidate=c.info(), diff=c.diff())
            if not args.json:
                summary([c])
                print("\n".join(result["diff"]))
        elif args.action == "export":
            selected = select(items, args.id)
            result["exported"] = export(root, selected, args.to)
            if not args.json:
                for cid, name in result["exported"].items():
                    print(f"{cid}  {display(str(args.to / name))}")
        if args.json:
            print(json.dumps(result))
        else:
            for message in warnings:
                print("Warning:", message, file=sys.stderr)
        return 0
    except (ValueError, OSError, RuntimeError) as error:
        if args.json:
            result["error"] = str(error)
            print(json.dumps(result))
        else:
            print("afterreset:", display(str(error)), file=sys.stderr)
        return 2
