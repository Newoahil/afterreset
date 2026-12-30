"""A small, synthetic incident for the offline tour. No user data is scanned."""

from .matching import Matcher
from .model import Snapshot
from .recovery import Candidate


def incident() -> list[Candidate]:
    before = b"""from datetime import timedelta

def next_attempt(job, now):
    delay = 2 ** job.attempts
    return now + timedelta(seconds=delay)
"""
    after = b"""from datetime import timedelta
from random import uniform

def next_attempt(job, now):
    if job.attempts >= 8:
        return None
    delay = min(300, 2 ** job.attempts)
    jitter = uniform(0, delay * 0.2)
    return now + timedelta(seconds=delay + jitter)
"""
    test = b"""from worker.retry import next_attempt

def test_stops_after_eight(job, now):
    job.attempts = 8
    assert next_attempt(job, now) is None
"""
    old = after.replace(b"300", b"120").replace(b" >= 8", b" >= 5")
    config = b'queue = "mail-out"\nmax_attempts = 8\nretry_delay = 300\n'
    config_before = config.replace(b"300", b"90")
    guide = b"# Worker retries\n\nUse jitter to spread out retries after an outage.\n"
    retry = "worker/retry.py"
    stamp = 1781523720
    return [
        Candidate(
            retry,
            after,
            [
                Snapshot(retry, after, "vscode", "xK7a.py", stamp),
                Snapshot(None, after, "git-blob", "bf1d4a8"),
            ],
            "changed",
            before,
        ),
        Candidate(
            "tests/test_retry.py",
            test,
            [Snapshot("tests/test_retry.py", test, "cursor", "6Qgx.py", stamp - 90)],
            "missing",
            None,
        ),
        Candidate(
            None,
            config,
            [Snapshot(None, config, "git-blob", "851a2af")],
            "unplaced",
            config_before,
            Matcher([("worker.toml", config_before)]).suggest(config),
        ),
        Candidate(
            "docs/retries.md",
            guide,
            [Snapshot("docs/retries.md", guide, "codex", "sample:17", stamp - 240, "recorded")],
            "missing",
            None,
        ),
        Candidate(
            retry,
            old,
            [Snapshot(retry, old, "claude", "sample:11", stamp - 525)],
            "changed",
            before,
        ),
    ]
