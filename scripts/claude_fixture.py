"""Offline Claude fixture paths shared by tests; capture uses the agent workflow."""

import re
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures" / "claude" / "2.1.312"
NATIVE = ROOT / "native"
TRANSCRIPT = NATIVE / "65036844-09ed-4e91-8ed7-8636dfd163db.jsonl"
CHILD_TRANSCRIPT = (
    TRANSCRIPT.with_suffix("") / "subagents" / "agent-a2923ceb80fc3e3ac.jsonl"
)
ASSETS = ROOT / "assets"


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
