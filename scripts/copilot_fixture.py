"""The explicitly selected current Copilot capture, shared by offline tests."""

from functools import cache
from pathlib import Path

from session_log_extractors import copilot_protocol
from session_log_extractors import copilot_sources as sources

ROOT = Path(__file__).parent / "fixtures" / "copilot" / "1.0.104-3"
STATE_ROOT = ROOT / "native" / "session-state"
DATABASE = ROOT / "native" / "session-store.db"
ASSETS = ROOT / "assets"


@cache
def committed_transcript(root: Path = ROOT) -> Path:
    (transcript,) = (root / "native" / "session-state").glob("*/events.jsonl")
    return transcript


@cache
def committed_session_id(root: Path = ROOT) -> str:
    return sources.read_source(committed_transcript(root)).session.session_id


def native_records():
    return sources.parse_state_records(committed_transcript().read_text().splitlines())


def native_source(transcript=None):
    """Load the whole selected session without consulting the operator's store."""
    return sources.read_source(transcript or committed_transcript())


def recorded_calls(session):
    calls = {}
    for message in session["events"]:
        for call in message.get("tool_calls", []):
            if "id" in call:
                calls[call["id"]] = call
    return calls


def _stdout_owner(records):
    matching_ids = set()
    for record in records:
        if record["type"] != copilot_protocol.TOOL_EXECUTION_COMPLETE:
            continue
        result = record["data"].get("result", {})
        if "CAPTURE_STDOUT_OK" in result.get("content", ""):
            matching_ids.add(record["data"]["toolCallId"])
    requests = []
    for record in records:
        if record["type"] != copilot_protocol.ASSISTANT_MESSAGE:
            continue
        for request in record["data"].get("toolRequests", []):
            if request["name"] == "bash" and request["toolCallId"] in matching_ids:
                requests.append((record, request))
    assert len(requests) == 1, "Capture must contain one ID-linked stdout/stderr call"
    (match,) = requests
    return match


def native_tool_source():
    """Select the operator-requested stdout/stderr call and its native owners."""
    source = native_source()
    owner, request = _stdout_owner(source.state_records)
    owner["data"]["toolRequests"] = [request]
    message_id = owner["data"]["originatingMessageId"]
    selected = []
    for record in source.state_records:
        data = record["data"]
        if (
            record["type"] == copilot_protocol.USER_MESSAGE
            and data.get("messageId") == message_id
        ):
            selected.append(record)
        elif record == owner or data.get("toolCallId") == request["toolCallId"]:
            selected.append(record)
        elif record["type"] == copilot_protocol.ASSISTANT_MESSAGE:
            if data.get("originatingMessageId") == message_id and not data.get(
                "toolRequests"
            ):
                selected.append(record)
    source.state_records = selected
    return source


def single_image_source():
    """Narrow native two-image input to its red attachment for legacy boundaries."""
    source = native_source()
    assets = []
    users = []
    for record in source.state_records:
        if record["type"] == copilot_protocol.BINARY_ASSET:
            assets.append(record)
        if (
            record["type"] == copilot_protocol.USER_MESSAGE
            and len(record["data"].get("attachments", [])) == 2
        ):
            users.append(record)
    assert len(users) == 1, "Expected one native two-image message"
    (user,) = users
    user["data"]["attachments"] = user["data"]["attachments"][:1]
    source.state_records = [user, *assets]
    return source


def native_prose_source():
    """Select a recorded user exchange with a reply and no tool requests."""
    source = native_source()
    replies = {}
    tool_owners = set()
    for record in source.state_records:
        if record["type"] != copilot_protocol.ASSISTANT_MESSAGE:
            continue
        data = record["data"]
        owner = data.get("originatingMessageId")
        if data.get("toolRequests"):
            tool_owners.add(owner)
        elif data.get("content"):
            replies.setdefault(owner, []).append(record)
    for record in source.state_records:
        if record["type"] != copilot_protocol.USER_MESSAGE:
            continue
        owner = record["data"].get("messageId")
        if (
            owner in replies
            and owner not in tool_owners
            and record["data"].get("content")
        ):
            source.state_records = [record, *replies[owner]]
            return source
    raise AssertionError("Capture lacks an ID-linked tool-free conversation")


def write_events_log(state_root: Path, session_id: str, lines: list[str]) -> Path:
    """Write supplied lines under an explicit isolated state directory."""
    session_dir = state_root / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    path = session_dir / "events.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
