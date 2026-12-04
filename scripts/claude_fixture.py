"""Offline Claude fixture paths shared by tests; capture uses the agent workflow."""

import re
from functools import cache
from pathlib import Path

from session_log_extractors.claude_sources import load_entries

ROOT = Path(__file__).parent / "fixtures" / "claude" / "2.1.312"
ASSETS = ROOT / "assets"


@cache
def committed_transcript(root: Path = ROOT) -> Path:
    """Find the committed capture's main file in its native directory."""
    (transcript,) = (root / "native").glob("*.jsonl")
    return transcript


def recorded_session_ids(path: Path) -> set[str]:
    identities = set()
    for entry in load_entries(path):
        value = entry.get("sessionId")
        if isinstance(value, str) and value:
            identities.add(value)
    return identities


@cache
def committed_session_id(root: Path = ROOT) -> str:
    (session_id,) = recorded_session_ids(committed_transcript(root))
    return session_id


def subagents_directory(main: Path) -> Path:
    return main.with_suffix("") / "subagents"


def related_children(
    main: Path, session_id: str, paths: list[Path]
) -> tuple[Path, ...]:
    directory = subagents_directory(main)
    children = []
    for path in paths:
        if path.parent == directory and path.suffix == ".jsonl":
            if recorded_session_ids(path) == {session_id}:
                children.append(path)
    return tuple(children)


@cache
def committed_children(root: Path = ROOT) -> tuple[Path, ...]:
    main = committed_transcript(root)
    paths = sorted(subagents_directory(main).glob("*.jsonl"))
    return related_children(main, committed_session_id(root), paths)


def committed_child() -> Path:
    (child,) = committed_children()
    return child


def workspace_command(entries):
    """Find the native workspace command carrying nonempty recorded arguments."""
    for entry in entries:
        if entry.get("type") != "user" or entry.get("isMeta"):
            continue
        text = entry.get("message", {}).get("content")
        if not isinstance(text, str):
            continue
        command = re.search(r"<command-name>(/[^<]+)</command-name>", text)
        arguments = re.search(r"<command-args>([^<]+)</command-args>", text)
        if command and arguments:
            return entry, command[1], arguments[1]
    raise AssertionError("Capture lacks the workspace slash command with arguments")


def _read_owners(entries):
    reads = {}
    for entry in entries:
        if entry.get("type") != "assistant":
            continue
        for block in entry.get("message", {}).get("content", []):
            if isinstance(block, dict) and block.get("name") == "Read":
                reads[block["id"]] = entry, block
    return reads


def large_read_interaction(entries):
    """Find the prepared multibyte read and join its recorded tool ID."""
    reads = _read_owners(entries)
    for entry in entries:
        if entry.get("type") != "user":
            continue
        blocks = entry.get("message", {}).get("content")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict) or block.get("tool_use_id") not in reads:
                continue
            content = block.get("content")
            if (
                isinstance(content, str)
                and "CAPTURE_MULTIBYTE" in content
                and len(content.encode()) > 10_000
            ):
                assistant, call = reads[block["tool_use_id"]]
                return assistant, entry, call
    raise AssertionError("Capture lacks an ID-linked multibyte Read result over 10 KB")
