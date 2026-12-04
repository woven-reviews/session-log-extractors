"""Contracts independently grounded in the current interactive native capture."""

import base64
import json
from copy import deepcopy

import pytest
from copilot_fixture import (
    native_source,
    recorded_calls,
)

from session_log_extractors import copilot_protocol
from session_log_extractors import extract_copilot_session_log as copilot
from session_log_extractors.session_log_envelope import export_session


def test_native_human_markup_survives_interpretation(copilot_replay):
    source = native_source(copilot_replay.main)
    native = None
    for record in source.state_records:
        if (
            record["type"] == copilot_protocol.USER_MESSAGE
            and "CAPTURE_LITERAL_MARKUP" in record["data"]["content"]
        ):
            native = record
            break

    assert native is not None, "Required human markup evidence is missing"
    session = copilot.interpret_source(source)
    matches = []
    for message in session["events"]:
        if message["id"] == native["id"]:
            matches.append(message)
    (message,) = matches
    expected = native["data"]["content"]
    actual_candidate_text = []
    for span in message["authorship"]:
        if span["source"] == "candidate":
            actual_candidate_text.append(message["text"][span["start"] : span["end"]])

    assert "CAPTURE_LITERAL_MARKUP" in expected
    assert message["submitted"]["text"] == expected
    assert actual_candidate_text == [expected]
    assert message["text"] == native["data"]["transformedContent"]


def test_native_plan_decisions_follow_boolean_approval_and_feedback(copilot_replay):
    source = native_source(copilot_replay.main)
    session = copilot.interpret_source(source)
    calls = recorded_calls(session)
    decisions = []
    for record in source.state_records:
        if record["type"] != copilot_protocol.HUMAN_RESPONSE_RECORDED:
            continue
        data = record["data"]
        response = data["response"]
        if response["responseKind"] != copilot_protocol.EXIT_PLAN_MODE:
            continue
        call = calls[data["toolCallId"]]
        (decision,) = call["plan_decisions"]
        expected = "approved" if response["approved"] else "rejected"
        assert decision["outcome"] == expected
        versions = {}
        for version in call["plan_versions"]:
            versions[version["ref"]] = version
        approved_version = versions[decision["version"]["version_ref"]]
        assert approved_version["text"] == response["planContent"]
        assert decision.get("candidate_feedback", "") == response.get("feedback", "")
        decisions.append(expected)
    assert set(decisions) == {"approved", "rejected"}


def test_native_child_messages_keep_their_recorded_agent_identity(copilot_replay):
    source = native_source(copilot_replay.main)
    child_messages = {}
    for record in source.state_records:
        if record["type"] == copilot_protocol.ASSISTANT_MESSAGE and record.get(
            "agentId"
        ):
            child_messages[record["id"]] = record["agentId"]
    assert child_messages, "Required child activity is missing"

    session = copilot.interpret_source(source)
    observed = {}
    for message in session["events"]:
        if message.get("id") in child_messages:
            observed[message["id"]] = message["agent_id"]
            if message.get("text"):
                assert message["authorship"]
                for span in message["authorship"]:
                    assert span["source"] == "harness"
                    assert {"field": "agentId", "value": message["agent_id"]} in span[
                        "markers"
                    ]
    assert observed == child_messages


def test_native_user_shell_retains_command_and_complete_result(copilot_replay):
    source = native_source(copilot_replay.main)
    requests = []
    for record in source.state_records:
        if record["type"] == "tool.user_requested":
            requests.append(record)
    assert len(requests) == 1, "Required user shell evidence is missing"
    (request,) = requests
    data = request["data"]

    session = copilot.interpret_source(source)
    shell_messages = []
    for message in session["events"]:
        if message.get("shell_command") == data["arguments"]["command"]:
            shell_messages.append(message)
    assert len(shell_messages) == 1
    (message,) = shell_messages
    assert message["shell_result"]["tool_call_id"] == data["toolCallId"]
    assert "CAPTURE_USER_STDOUT_" in message["shell_result"]["content"]["content"]
    assert "CAPTURE_USER_STDERR_" in message["shell_result"]["content"]["content"]
    assert message["authorship"]
    for span in message["authorship"]:
        assert span["source"] == "candidate"
    original = deepcopy(session)
    exported = export_session(session, -1)
    assert exported["events"]
    assert session == original


def test_complete_native_inputs_results_and_ownership(copilot_replay):
    source = native_source(copilot_replay.main)
    session = copilot.interpret_source(source)
    calls = recorded_calls(session)
    results = {}
    for call in calls.values():
        if "result_record" in call:
            result = call["result_record"]
            results[result["id"]] = result
    for message in session["events"]:
        if "shell_result" in message:
            result = message["shell_result"]
            results[result["id"]] = result
    for result in session["unmatched_tool_results"]:
        results[result["id"]] = result
    completions = 0
    starts = 0
    for record in source.state_records:
        data = record["data"]
        if record["type"] == copilot_protocol.TOOL_EXECUTION_START:
            starts += 1
            call = calls[data["toolCallId"]]
            assert call["input"] == data["arguments"]
            assert call["execution"]["input"] == data["arguments"]
        if record["type"] == copilot_protocol.TOOL_EXECUTION_COMPLETE:
            completions += 1
            result = results[record["id"]]
            assert result["tool_call_id"] == data["toolCallId"]
            assert result["content"] == data.get("result")
            if "error" in data:
                assert calls[data["toolCallId"]]["error"] == data["error"]
    assert starts > 20
    assert completions == len(results)


def test_large_native_write_and_long_paths_are_complete(copilot_replay):
    session = copilot.interpret_source(native_source(copilot_replay.main))
    writes = []
    long_paths = []
    for call in recorded_calls(session).values():
        payload = call["input"]
        if call["name"] == "create" and payload.get("path", "").endswith(
            "large-write.txt"
        ):
            writes.append(payload["file_text"])
        if call["name"] == "edit" and payload.get("path", "").endswith("greeting.py"):
            long_paths.append(payload["path"])
    assert writes and long_paths
    write_sizes = []
    for text in writes:
        write_sizes.append(len(text.encode()))
    assert max(write_sizes) > 4096
    for path in long_paths:
        assert len(path.removeprefix("/workspace/")) > 100
        assert " " in path and "雪" in path


@pytest.mark.parametrize("budget", [0, 17, 4096, -1])
def test_native_export_budgets_keep_inputs_and_do_not_mutate(copilot_replay, budget):
    session = copilot.interpret_source(native_source(copilot_replay.main))
    original = deepcopy(session)
    exported = export_session(session, budget)
    assert len(exported["events"]) == len(session["events"])
    saw_large_result = False
    for message, exported_message in zip(
        session["events"], exported["events"], strict=True
    ):
        for call, exported_call in zip(
            message.get("tool_calls", []),
            exported_message.get("tool_calls", []),
            strict=True,
        ):
            assert exported_call["input"] == call["input"]
            result = call["result"]
            if not isinstance(result, str):
                continue
            result_bytes = len(result.encode())
            saw_large_result |= result_bytes > 10000
            expected = (
                result
                if budget < 0
                else result.encode()[:budget].decode(errors="ignore")
            )
            actual_result = exported_call["result"]
            assert actual_result == expected
            assert exported_call["result_bytes"] == result_bytes
            assert exported_call["result_truncated"] is (
                budget >= 0 and result_bytes > budget
            )
    assert saw_large_result, "Capture lacks a persisted large result"
    assert session == original


def test_native_budget_splits_an_actual_multibyte_character(copilot_replay):
    session = copilot.interpret_source(native_source(copilot_replay.main))
    candidates = []
    for message in session["events"]:
        for call in message.get("tool_calls", []):
            if call["name"] == "view" and call["input"].get("path", "").endswith(
                "large.txt"
            ):
                candidates.append(call)
    assert len(candidates) == 1
    (call,) = candidates
    result = call["result"]
    prefix = 0
    for character in result:
        if len(character.encode()) > 1:
            break
        prefix += len(character.encode())
    budget = prefix + 1
    assert (
        result.encode()[:budget].decode(errors="ignore").encode()
        != result.encode()[:budget]
    )
    exported = export_session(session, budget)
    outputs = []
    for message in exported["events"]:
        for candidate in message.get("tool_calls", []):
            if (
                candidate["name"] == call["name"]
                and candidate["input"] == call["input"]
            ):
                outputs.append(candidate)
    assert len(outputs) == 1
    assert outputs[0]["result"] == result.encode()[:budget].decode(errors="ignore")
    assert outputs[0]["result_truncated"] is True


def _ordered_attachment_groups(record, attachments):
    # Some redraws repeat one attachment in the native array. The explicit
    # image references in the recorded message establish their display order.
    text = record["data"].get("transformedContent", record["data"].get("content", ""))
    referenced = []
    unreferenced = []
    for attachment, asset in attachments:
        filename = attachment["displayName"].removeprefix("@")
        position = text.find(f"[image: {filename}]")
        if position >= 0:
            referenced.append((position, attachment, asset))
        else:
            unreferenced.append((attachment, asset))
    ordered = []
    for _, attachment, asset in sorted(referenced, key=lambda item: item[0]):
        ordered.append((attachment, asset))
    return ordered + unreferenced


def _native_attached_images(source):
    assets = {}
    for record in source.state_records:
        if record["type"] == copilot_protocol.BINARY_ASSET:
            assets[record["data"]["assetId"]] = record["data"]
    groups = {}
    for record in source.state_records:
        if record["type"] != copilot_protocol.USER_MESSAGE:
            continue
        seen_attachments = set()
        for attachment in record["data"].get("attachments", []):
            identity = (attachment.get("assetId"), attachment.get("path"))
            asset = assets.get(attachment.get("assetId"))
            if (
                asset
                and asset["mimeType"].startswith("image/")
                and identity not in seen_attachments
            ):
                groups.setdefault(record["id"], []).append((attachment, asset))
                seen_attachments.add(identity)
        if record["id"] in groups:
            groups[record["id"]] = _ordered_attachment_groups(
                record, groups[record["id"]]
            )
    return groups


def test_native_attachment_bytes_types_order_and_message_ownership(copilot_replay):
    source = native_source(copilot_replay.main)
    groups = _native_attached_images(source)
    session = copilot.interpret_source(source)
    messages = {}
    for message in session["events"]:
        if "id" in message:
            messages[message["id"]] = message
    seen = set()
    counts = []
    for record_id, expected in groups.items():
        counts.append(len(expected))
        images = messages[record_id]["images"]
        assert len(images) == len(expected)
        for (attachment, asset), image in zip(expected, images, strict=True):
            assert image["data"] == asset["data"]
            assert image["media_type"] == asset["mimeType"]
            expected_bytes = (
                copilot_replay.assets / attachment["displayName"].removeprefix("@")
            ).read_bytes()
            assert base64.b64decode(image["data"]) == expected_bytes
            seen.add(image["media_type"])
    assert len(counts) >= 2, "Capture lacks a later human image attachment"
    assert 2 in counts, "Capture lacks the same-message image pair"
    assert {"image/png", "image/jpeg", "image/gif", "image/webp"} <= seen


def test_native_permission_refusals_keep_human_and_configured_sources(copilot_replay):
    session = copilot.interpret_source(native_source(copilot_replay.main))
    refusals = {}
    for call in recorded_calls(session).values():
        for refusal in call.get("permission_refusals", []):
            refusals.setdefault(refusal["source"], []).append(refusal)
    assert "candidate" in refusals, "Capture lacks a human permission denial"
    feedback = []
    for refusal in refusals["candidate"]:
        if "CAPTURE_PERMISSION_DENY_" in refusal.get("candidate_feedback", ""):
            feedback.append(refusal["candidate_feedback"])
    assert feedback, "Capture lacks recorded human denial feedback"
    assert "settings" in refusals, "Capture lacks a separate configured refusal"
    explanations = []
    for refusal in refusals["settings"]:
        explanations.append(refusal.get("explanation", ""))
    assert "shell(touch)" in " ".join(explanations)


def test_native_cli_stdout_and_file_agree(
    copilot_replay, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(
        copilot.copilot_sources, "COPILOT_STATE_ROOT", copilot_replay.main.parent.parent
    )
    output = tmp_path / "session.json"
    common = [
        copilot_replay.session_id,
        "--tool-result-bytes",
        "17",
        "--output",
    ]
    file_status = copilot.main([*common, str(output)])
    file_diagnostics = capsys.readouterr()
    stdout_status = copilot.main([*common, "-"])
    stdout_diagnostics = capsys.readouterr()
    assert file_status == stdout_status == 0
    assert file_diagnostics.out == ""
    assert json.loads(output.read_text()) == json.loads(stdout_diagnostics.out)
    assert "using session:" in file_diagnostics.err
    assert "using session:" in stdout_diagnostics.err


def test_native_skill_calls_and_slash_arguments_remain_distinct(copilot_replay):
    source = native_source(copilot_replay.main)
    session = copilot.interpret_source(source)
    skill_calls = []
    commands = []
    for call in recorded_calls(session).values():
        if call["name"] == "skill":
            skill_calls.append(call)
    for message in session["events"]:
        if message.get("command") == "/capture-command":
            commands.append(message)
    assert len(skill_calls) == 2
    assert skill_calls[0]["id"] != skill_calls[1]["id"]
    assert session["skills_used"].count("capture-greeting") == 1
    assert len(commands) == 1
    (command,) = commands
    expected = None
    for record in source.state_records:
        if record.get("id") == command["id"]:
            expected = record["data"]["content"]
    assert expected is not None, "Capture lacks the recorded slash command"
    name, _, arguments = expected.partition(" ")
    assert name == command["command"]
    assert arguments and command["command_args"] == arguments
    assert command["submitted"]["text"] == expected


def test_native_plan_editor_assets_agree_with_approved_plan(copilot_replay):
    before = (copilot_replay.assets / "plan-before-editor.md").read_text()
    after = (copilot_replay.assets / "plan-after-editor.md").read_text()
    assert "CAPTURE_PLAN_EDIT_" not in before
    assert "CAPTURE_PLAN_EDIT_" in after
    session = copilot.interpret_source(native_source(copilot_replay.main))
    edited_approvals = []
    for call in recorded_calls(session).values():
        for decision in call.get("plan_decisions", []):
            if decision["outcome"] != "approved":
                continue
            version_ref = decision["version"]["version_ref"]
            for version in call["plan_versions"]:
                if (
                    version["ref"] == version_ref
                    and "CAPTURE_PLAN_EDIT_" in version["text"]
                ):
                    edited_approvals.append(version)
    assert len(edited_approvals) == 1
    assert edited_approvals[0]["text"] == after
    # Copilot does not record an explicit edit relationship.
    assert edited_approvals[0]["kind"] == "unknown"
    assert "edited_from" not in edited_approvals[0]


def test_native_image_tool_result_resolves_bytes_without_changing_raw_payload(
    copilot_replay,
):
    source = native_source(copilot_replay.main)
    session = copilot.interpret_source(source)
    image_calls = []
    for call in recorded_calls(session).values():
        if call["name"] == "view" and call["input"].get("path", "").endswith("red.png"):
            image_calls.append(call)
    assert len(image_calls) == 1
    (call,) = image_calls
    (image,) = call["result_images"]
    assert (
        base64.b64decode(image["data"])
        == (copilot_replay.assets / "red.png").read_bytes()
    )
    assert image["media_type"] == "image/png"
    blocks = call["result_record"]["content"]["binaryResultsForLlm"]
    assert blocks[0]["assetId"]
    assert call["result"]


def test_missing_tool_image_asset_is_explicitly_unavailable():
    source = native_source()
    retained = []
    for record in source.state_records:
        if record["type"] != copilot_protocol.BINARY_ASSET:
            retained.append(record)
    source.state_records = retained
    session = copilot.interpret_source(source)
    images = []
    for call in recorded_calls(session).values():
        images.extend(call.get("result_images", []))
    assert len(images) == 1
    assert images[0]["unavailable"] is True
    assert images[0]["ref"].startswith("sha256:")


def test_duplicate_user_shell_completion_preserves_first_and_unmatched():
    source = native_source()
    completions = []
    for record in source.state_records:
        if record["type"] == copilot_protocol.TOOL_EXECUTION_COMPLETE and record[
            "data"
        ].get("isUserRequested"):
            completions.append(record)
    assert len(completions) == 1
    (completion,) = completions
    duplicate = deepcopy(completion)
    duplicate["id"] = "controlled-duplicate-shell-result"
    duplicate["data"]["result"] = {"content": "different duplicate output"}
    source.state_records.append(duplicate)

    session = copilot.interpret_source(source)

    shells = []
    for message in session["events"]:
        if message.get("shell_result"):
            shells.append(message)
    assert len(shells) == 1
    assert shells[0]["shell_result"]["id"] == completion["id"]
    assert shells[0]["shell_result"]["content"] == completion["data"]["result"]
    (unmatched,) = session["unmatched_tool_results"]
    assert unmatched["id"] == duplicate["id"]
    assert unmatched["content"] == duplicate["data"]["result"]


def test_empty_user_shell_output_has_no_empty_authorship_range():
    source = native_source()
    for record in source.state_records:
        if record["type"] == copilot_protocol.TOOL_EXECUTION_COMPLETE and record[
            "data"
        ].get("isUserRequested"):
            # Keep the native IDs, replacing only the successful result's output.
            record["data"]["result"] = {"content": ""}
    session = copilot.interpret_source(source)
    shells = []
    for message in session["events"]:
        if message.get("shell_result"):
            shells.append(message)
    assert len(shells) == 1
    (message,) = shells
    assert message["text"] == message["shell_command"]
    assert message["shell_result"]["content"] == {"content": ""}
    for span in message["authorship"]:
        assert 0 <= span["start"] < span["end"] <= len(message["text"])
