"""Guard committed paths against native Windows checkout failures (QUAL-3477)."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _tracked_paths() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    paths = []
    for path in result.stdout.split("\0"):
        if path:
            paths.append(path)
    return paths


def test_tracked_paths_have_no_windows_incompatible_components():
    # Git for Windows refuses to check out a path component that ends in a
    # space or a period; pip's git-based install then exits with code 128
    # (Naseeb's QA finding 6). A regression here breaks that install for
    # every consumer, not just the one fixture caught in QUAL-3477.
    offending = []
    for path in _tracked_paths():
        for part in path.split("/"):
            if part != part.rstrip(" ."):
                offending.append(path)
                break
    assert offending == []
