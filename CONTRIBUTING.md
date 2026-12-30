# Contributing

A useful bug report gives the OS, Python version, Git version, editor or agent version, and a minimal **synthetic** reproduction. Keep real source, reports, paths, session logs and recovery data private.

Run these commands in a checkout with Python 3.10+ and Git.

```sh
python -m unittest discover -s tests -v
python examples/reproduce.py
python scripts/build.py
python -I dist/afterreset.pyz demo --json
```

The example initializes a temporary Git repository, stages a change, resets that temporary repository and verifies the exported bytes. It never needs your editor or agent histories.

For a new source, describe its on-disk format and retention limits. Add synthetic tests for missing files, unrelated projects and malformed records. Label unverified text as recorded. Keep the scanner local, dependency-free and read-only. Preserve old JSON fields or propose a schema change in `docs/adr/`.
