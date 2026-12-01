"""Copilot owns its tool vocabulary while keeping complete native inputs."""

import json
from copy import deepcopy

import pytest
from copilot_fixture import native_records

from session_log_extractors import copilot_protocol
from session_log_extractors.tool_inputs.copilot import input_schema

_SCHEMA_CASES = [
    ("bash", {"command": "printf hello"}, "CopilotBash"),
    ("skill", {"skill": "example"}, "CopilotSkill"),
    ("view", {"path": "/app.py", "view_range": [1, 10]}, "CopilotView"),
    ("edit", {"path": "/app.py", "old_str": "a", "new_str": "b"}, "CopilotEdit"),
    ("create", {"path": "/app.py", "file_text": "content"}, "CopilotCreate"),
    ("ask_user", {"message": "Choose", "requestedSchema": {}}, "CopilotAskUser"),
    ("exit_plan_mode", {"summary": "Plan summary"}, "CopilotExitPlan"),
    ("glob", {"pattern": "*.py"}, "CopilotGlob"),
    ("grep", {"pattern": "hello", "output_mode": "content"}, "CopilotGrep"),
    ("sql", {"query": "SELECT 1"}, "CopilotSql"),
    ("task", {"prompt": "Explain the example", "agent_type": "explore"}, "CopilotTask"),
    ("task_complete", {"summary": "Finished"}, "CopilotTaskComplete"),
    ("read_bash", {"shellId": "example-shell", "delay": 10}, "CopilotReadBash"),
]


def test_captured_tool_inputs_have_copilot_schemas():
    expected = {}
    for name, _, schema in _SCHEMA_CASES:
        expected[name] = schema
    observed = set()
    for record in native_records():
        if record["type"] != copilot_protocol.TOOL_EXECUTION_START:
            continue
        data = record["data"]
        payload = data["arguments"]
        payload["future_extension"] = {"items": [None, True, 1.5, {"x": "y"}]}
        original = deepcopy(payload)
        tool_name = data["toolName"]
        actual = input_schema(tool_name, payload)
        if tool_name in expected:
            assert actual == expected[tool_name]
        assert payload == original
        assert json.loads(json.dumps(payload)) == original
        observed.add(data["toolName"])
    assert {"bash", "view", "edit", "create"} <= observed, (
        "Capture lacks required native tools"
    )


@pytest.mark.parametrize(("name", "recorded", "schema"), _SCHEMA_CASES)
def test_supported_tools_keep_their_schema_and_complete_input(name, recorded, schema):
    # Optional tools can be absent from a native capture.
    payload = {**recorded, "future_extension": {"items": [None, "kept"]}}
    original = deepcopy(payload)
    actual_input_schema = input_schema(name, payload)
    assert actual_input_schema == schema
    assert payload == original


@pytest.mark.parametrize("payload", [None, "raw", [], 42, True])
def test_non_object_input_uses_explicit_fallback(payload):
    actual_input_schema = input_schema("bash", payload)
    assert actual_input_schema == "unsupported"


@pytest.mark.parametrize(
    "name",
    [
        "Bash",
        "Read",
        "Skill",
        "AskUserQuestion",
        "ExitPlanMode",
        "plugin__DeployService",
    ],
)
def test_other_harness_or_unknown_names_are_unsupported(name):
    actual_input_schema = input_schema(name, {"recorded": True})
    assert actual_input_schema == "unsupported"


def test_recognition_is_distinct_from_runtime_validation():
    # Recognition identifies a supported object shape without validating fields.
    payload = {"command": ["unexpected type"], "extra": {"preserve": None}}
    original = deepcopy(payload)
    actual_input_schema = input_schema("bash", payload)
    assert actual_input_schema == "CopilotBash"
    assert payload == original
