"""Offline Codex fixture selection and native-record helpers for tests."""

from functools import cache
from pathlib import Path

from session_log_extractors import codex_protocol, codex_sources
from session_log_extractors.codex_rollouts import CodexRolloutKind
from session_log_extractors.codex_sources import CodexSource, load_entries

ROOT = Path(__file__).parent / "fixtures" / "codex" / "0.166.0"
ASSETS = ROOT / "assets"


def is_parent_rollout(source: CodexSource) -> bool:
    return (
        source.rollout.kind == CodexRolloutKind.ORDINARY
        and source.parent_session_id is None
    )


def related_children(parent: CodexSource, paths: list[Path]) -> tuple[Path, ...]:
    child_ids = recorded_child_ids(parent.entries)
    children = []
    for path in paths:
        if path == parent.path or path.suffix != ".jsonl":
            continue
        child = codex_sources.read_source(path)
        if (
            child.parent_session_id == parent.session_id
            and child.session_id in child_ids
        ):
            children.append(path)
    return tuple(children)


@cache
def _committed_parent(root: Path) -> CodexSource:
    parents = []
    for path in sorted((root / "native").rglob("*.jsonl")):
        source = codex_sources.read_source(path)
        if source.session_id and is_parent_rollout(source):
            parents.append(source)
    (parent,) = parents
    return parent


def committed_transcript(root: Path = ROOT) -> Path:
    return _committed_parent(root).path


def committed_session_id(root: Path = ROOT) -> str:
    session_id = _committed_parent(root).session_id
    assert session_id, "Committed Codex capture lacks a recorded session ID"
    return session_id


@cache
def committed_children(root: Path = ROOT) -> tuple[Path, ...]:
    paths = sorted((root / "native").rglob("*.jsonl"))
    return related_children(_committed_parent(root), paths)


def committed_child() -> Path:
    (child,) = committed_children()
    return child


def recorded_child_ids(entries):
    """The parent rollout records which child threads participated."""
    child_ids = set()
    for entry in entries:
        payload = entry.get("payload")
        item = payload.get("item") if isinstance(payload, dict) else None
        if (
            isinstance(item, dict)
            and item.get("type") == codex_protocol.SUBAGENT_ACTIVITY
        ):
            identity = item.get("agent_thread_id")
            if isinstance(identity, str) and identity:
                child_ids.add(identity)
    return child_ids


def response_items(entries, kind):
    matches = []
    for entry in entries:
        if (
            entry.get("type") == codex_protocol.RESPONSE_ITEM
            and entry["payload"].get("type") == kind
        ):
            matches.append(entry)
    assert matches, f"Capture lacks required response items: {kind}"
    return matches


def human_message(entries):
    for entry in response_items(entries, "message"):
        payload = entry["payload"]
        metadata = payload.get("internal_chat_message_metadata_passthrough", {})
        if payload.get("role") == "user" and metadata.get("content_item_kinds") == [
            codex_protocol.USER_TEXT
        ]:
            return entry
    raise AssertionError("Capture lacks a native human text message")


def image_message(entries):
    for entry in response_items(entries, "message"):
        payload = entry["payload"]
        if payload.get("role") != "user":
            continue
        images = []
        for block in payload.get("content", []):
            if block.get("type") == codex_protocol.INPUT_IMAGE:
                images.append(block)
        if len(images) == 2:
            return entry
    raise AssertionError("Capture lacks the two-image native user message")


def exec_interactions():
    """Two recorded same-name calls and their ID-matched results for boundaries."""
    entries = load_entries(committed_transcript())
    calls = []
    for entry in response_items(entries, codex_protocol.CUSTOM_TOOL_CALL):
        if entry["payload"]["name"] == "exec":
            calls.append(entry)
            if len(calls) == 2:
                break
    assert len(calls) == 2
    results = []
    for call in calls:
        for entry in response_items(entries, codex_protocol.CUSTOM_TOOL_CALL_OUTPUT):
            if entry["payload"]["call_id"] == call["payload"]["call_id"]:
                results.append(entry)
                break
    assert len(results) == 2
    return [human_message(entries), *calls, *results]


def question_interaction(transcript=None):
    """One native request/answer pair, without unrelated calls in the full session."""
    entries = load_entries(transcript or committed_transcript())
    for call in response_items(entries, codex_protocol.FUNCTION_CALL):
        if call["payload"]["name"] != codex_protocol.REQUEST_USER_INPUT:
            continue
        for result in response_items(entries, codex_protocol.FUNCTION_CALL_OUTPUT):
            if result["payload"]["call_id"] == call["payload"]["call_id"]:
                return [human_message(entries), call, result]
    raise AssertionError("Capture lacks an ID-matched structured question result")
