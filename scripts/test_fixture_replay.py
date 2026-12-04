"""Exercise offline replay with copies of the committed sanitized captures."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import claude_fixture
import codex_fixture
import copilot_fixture
import pytest
from fixture_replay import BundleError, replay_bundle, selected_bundle

from session_log_extractors import claude_sources, codex_sources

_COMMITTED = {
    "claude": claude_fixture,
    "codex": codex_fixture,
    "copilot": copilot_fixture,
}
_CHECKS = {
    "claude": (
        "test_extract_claude_session_log.py::test_native_multiselect_answer",
        "test_extract_claude_session_log.py::test_native_subagent_summary_retains_evidence_without_guessing_ownership",
        "test_extract_claude_session_log.py::test_capture_without_workspace_command_reports_missing_evidence",
    ),
    "codex": (
        "test_codex_fixture.py::test_native_human_text_preserves_literal_harness_markup",
        "test_codex_fixture.py::test_native_child_interpretation_excludes_inherited_parent_history",
        "test_codex_fixture.py::test_rollout_selection_uses_native_relationships",
    ),
    "copilot": (
        "test_copilot_interactive.py::test_native_human_markup_survives_interpretation",
        "test_copilot_interactive.py::test_native_child_messages_keep_their_recorded_agent_identity",
        "test_extract_copilot_session_log.py::test_copilot_permissions_join_approval_denial_and_pending",
    ),
}


@pytest.mark.parametrize(
    ("harness", "bundle_fixture"),
    [
        pytest.param("claude", "claude_replay", marks=pytest.mark.claude_replay),
        pytest.param("codex", "codex_replay", marks=pytest.mark.codex_replay),
        pytest.param("copilot", "copilot_replay", marks=pytest.mark.copilot_replay),
    ],
)
def test_script_exports_fixture_json(harness, bundle_fixture, request, tmp_path):
    bundle = request.getfixturevalue(bundle_fixture)
    checkout = Path(__file__).resolve().parents[1]
    script = checkout / "scripts" / f"extract_{harness}_session_log.py"
    output = tmp_path / "session.json"
    if harness == "copilot":
        arguments = [
            bundle.session_id,
            "--state-root",
            str(bundle.main.parent.parent),
        ]
    else:
        arguments = ["--transcript", str(bundle.main)]

    subprocess.run(
        [sys.executable, str(script), *arguments, "--output", str(output)],
        cwd=checkout,
        check=True,
        capture_output=True,
        text=True,
    )

    envelope = json.loads(output.read_text())
    assert envelope["schema"] == "raw-session-log/1"
    assert envelope["harness"] == harness
    assert envelope["session_id"] == bundle.session_id
    assert envelope["events"]


def _copy_bundle(parent, harness):
    committed = _COMMITTED[harness]
    root = parent / harness
    shutil.copytree(committed.ROOT, root)
    main_path = committed.TRANSCRIPT.relative_to(committed.ROOT)
    if harness == "claude":
        session_id = main_path.stem
    elif harness == "codex":
        session_id = codex_sources.session_id_from_file(committed.TRANSCRIPT)
    else:
        session_id = committed.SESSION_ID
    sidecars = []
    for path in sorted((root / "native").rglob("*")):
        if path.is_file() and path != root / main_path:
            sidecars.append({"path": str(path.relative_to(root))})
    manifest = {
        "schema_version": 1,
        "harness": harness,
        "cli_version": committed.ROOT.name,
        "run_id": "offline-replay-test",
        "main": {"session_id": session_id, "path": str(main_path)},
        "sidecars": sidecars,
    }
    _write_manifest(root, manifest)
    (root / "coverage.json").write_text("[]", encoding="utf-8")
    return root, manifest


def _write_manifest(root, manifest):
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _pytest(harness, *args, override=None):
    env = os.environ.copy()
    for name in _COMMITTED:
        env.pop(f"SLE_FIXTURE_ROOT_{name.upper()}", None)
    if override is not None:
        env[f"SLE_FIXTURE_ROOT_{harness.upper()}"] = str(override)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=Path(__file__).resolve().parent.parent,
    )


@pytest.mark.parametrize("harness", ["claude", "codex", "copilot"])
def test_replays_full_copied_bundle(harness, tmp_path):
    root, manifest = _copy_bundle(tmp_path, harness)

    result = _pytest(harness, "scripts", "-m", f"{harness}_replay", override=root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert " passed" in result.stdout
    assert replay_bundle(harness, root).session_id == manifest["main"]["session_id"]


@pytest.mark.parametrize(
    ("harness", "feature", "replacement", "missing"),
    [
        (
            "claude",
            r'("multiSelect"\s*:\s*)true',
            r"\g<1>false",
            "answered multi-select",
        ),
        (
            "codex",
            "CAPTURE_LITERAL_",
            "CONTROL_REMOVED_",
            "operator-controlled fenced XML",
        ),
        (
            "copilot",
            "CAPTURE_LITERAL_MARKUP",
            "CONTROL_REMOVED_MARKUP",
            "human markup evidence is missing",
        ),
    ],
)
def test_opted_in_main_check_reads_candidate_data(
    harness, feature, replacement, missing, tmp_path
):
    root, manifest = _copy_bundle(tmp_path, harness)
    transcript = root / manifest["main"]["path"]
    text = transcript.read_text()
    mutated, changes = re.subn(feature, replacement, text)
    assert changes, "The mutation must remove known feature evidence"
    transcript.write_text(mutated, encoding="utf-8")
    main, child, _ = _CHECKS[harness]

    result = _pytest(harness, f"scripts/{main}", f"scripts/{child}", override=root)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 failed, 1 passed" in result.stdout
    assert f"FAILED scripts/{main}" in result.stdout
    assert missing in result.stdout


@pytest.mark.parametrize("harness", ["claude", "codex", "copilot"])
def test_override_loads_manifest_main_assets_and_related_children(
    harness, tmp_path, monkeypatch
):
    root, manifest = _copy_bundle(tmp_path, harness)
    monkeypatch.setenv(f"SLE_FIXTURE_ROOT_{harness.upper()}", str(root))

    selected = selected_bundle(harness)

    assert selected.main == root / manifest["main"]["path"]
    assert selected.assets == root / "assets"
    committed = _COMMITTED[harness]
    if harness == "copilot":
        assert selected.children == ()
    else:
        original_child = committed.CHILD_TRANSCRIPT.relative_to(committed.ROOT)
        assert selected.require_child() == root / original_child


def _remove_child(root, manifest, harness):
    if harness == "copilot":
        path = root / manifest["main"]["path"]
        lines = []
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if not row.get("agentId") and not row["type"].startswith("subagent."):
                lines.append(line)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        for sidecar in manifest["sidecars"]:
            (root / sidecar["path"]).unlink()
        manifest["sidecars"] = []
        _write_manifest(root, manifest)


@pytest.mark.parametrize("harness", ["claude", "codex", "copilot"])
def test_childless_bundle_runs_main_and_fixed_checks(harness, tmp_path):
    root, manifest = _copy_bundle(tmp_path, harness)
    _remove_child(root, manifest, harness)
    main, child, fixed = _CHECKS[harness]
    other = "claude" if harness != "claude" else "codex"
    other_main, _, _ = _CHECKS[other]
    nodes = []
    for check in (main, child, fixed, other_main):
        nodes.append(f"scripts/{check}")

    collection = _pytest(harness, "--collect-only", *nodes, override=root)
    result = _pytest(harness, *nodes, override=root)

    assert collection.returncode == 0, collection.stdout + collection.stderr
    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 failed" in result.stdout
    assert f"FAILED scripts/{child}" in result.stdout
    assert "child" in result.stdout.lower()


def test_claude_child_check_requires_recorded_agent_type(tmp_path):
    root, manifest = _copy_bundle(tmp_path, "claude")
    child = claude_fixture.CHILD_TRANSCRIPT.relative_to(claude_fixture.ROOT)
    metadata = child.with_suffix(".meta.json")
    (root / metadata).unlink()
    manifest["sidecars"].remove({"path": str(metadata)})
    _write_manifest(root, manifest)
    main, child_check, _ = _CHECKS["claude"]

    result = _pytest(
        "claude", f"scripts/{main}", f"scripts/{child_check}", override=root
    )

    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 failed, 1 passed" in result.stdout
    assert f"FAILED scripts/{child_check}" in result.stdout
    assert "Capture lacks Claude child metadata" in result.stdout


@pytest.mark.parametrize("harness", ["claude", "codex", "copilot"])
def test_main_identity_must_be_recorded(harness, tmp_path):
    root, manifest = _copy_bundle(tmp_path, harness)
    if harness == "copilot":
        path = root / manifest["main"]["path"]
        lines = path.read_text().splitlines()
        for index, line in enumerate(lines):
            row = json.loads(line)
            if row["type"] == "session.start":
                row["data"]["sessionId"] = "unrelated-recorded-id"
                lines[index] = json.dumps(row)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        manifest["main"]["session_id"] = "unrelated-manifest-id"
        _write_manifest(root, manifest)

    with pytest.raises(BundleError, match=rf"{harness}.*recorded.*session ID"):
        replay_bundle(harness, root)


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("absent manifest", "manifest.json"),
        ("malformed JSON", "manifest.json"),
        ("non-object manifest", "manifest must be an object"),
        ("wrong harness", "harness must be"),
        ("schema version", "schema_version"),
        ("empty version", "cli_version"),
        ("empty run", "run_id"),
        ("invalid main", "main must be an object"),
        ("empty ID", "main.session_id"),
        ("empty path", "main.path"),
        ("missing main", "main.path.*missing"),
        ("escape", "main.path.*inside the bundle"),
        ("absolute", "main.path.*relative"),
        ("outside native", "main.path.*native/"),
        ("dot path", "main.path.*native/"),
        ("invalid sidecars", "sidecars must be an array"),
        ("invalid sidecar", r"sidecars\[0\] must be an object"),
        ("missing sidecar", r"sidecars\[0\].path.*missing"),
    ],
)
def test_bad_manifest_fails_as_a_bundle_error(problem, message, tmp_path):
    root, manifest = _copy_bundle(tmp_path, "codex")
    if problem == "absent manifest":
        (root / "manifest.json").unlink()
    elif problem == "malformed JSON":
        (root / "manifest.json").write_text("{")
    else:
        _alter_manifest(root, manifest, problem)

    with pytest.raises(BundleError, match=f"codex.*{message}"):
        replay_bundle("codex", root)


def _alter_manifest(root, manifest, problem):
    main = manifest["main"]
    updates = {
        "wrong harness": {"harness": "claude"},
        "schema version": {"schema_version": True},
        "empty version": {"cli_version": ""},
        "empty run": {"run_id": " "},
        "invalid main": {"main": []},
        "empty ID": {"main": dict(main, session_id="")},
        "empty path": {"main": dict(main, path="")},
        "missing main": {"main": dict(main, path="native/missing.jsonl")},
        "escape": {"main": dict(main, path="../outside.jsonl")},
        "absolute": {"main": dict(main, path=str(root / main["path"]))},
        "outside native": {"main": dict(main, path="assets/red.png")},
        "dot path": {"main": dict(main, path=".")},
        "invalid sidecars": {"sidecars": None},
        "invalid sidecar": {"sidecars": ["native/child.jsonl"]},
        "missing sidecar": {"sidecars": [{"path": "native/missing.jsonl"}]},
    }
    if problem == "non-object manifest":
        _write_manifest(root, [])
    else:
        manifest.update(updates[problem])
        _write_manifest(root, manifest)


@pytest.mark.parametrize("override", ["", "missing-bundle"])
def test_bad_override_never_falls_back_and_fixed_checks_still_pass(override):
    main, _, fixed = _CHECKS["codex"]
    result = _pytest("codex", f"scripts/{main}", f"scripts/{fixed}", override=override)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 error" in result.stdout
    assert "7 passed" in result.stdout
    assert "SLE_FIXTURE_ROOT_CODEX" in result.stdout


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_unrelated_child_is_not_selected(harness, tmp_path):
    root, manifest = _copy_bundle(tmp_path, harness)
    committed = _COMMITTED[harness]
    child = root / committed.CHILD_TRANSCRIPT.relative_to(committed.ROOT)
    rows = []
    for line in child.read_text().splitlines():
        row = json.loads(line)
        if harness == "claude" and "sessionId" in row:
            row["sessionId"] = "unrelated"
        elif harness == "codex" and row.get("type") == "session_meta":
            row["payload"]["parent_thread_id"] = "unrelated"
        rows.append(json.dumps(row))
    child.write_text("\n".join(rows) + "\n", encoding="utf-8")

    bundle = replay_bundle(harness, root)

    assert bundle.children == ()
    if harness == "claude":
        assert claude_sources.read_subagent_sources(root / manifest["main"]["path"])


def test_symlink_cannot_escape_native_bundle(tmp_path):
    root, manifest = _copy_bundle(tmp_path, "codex")
    outside = tmp_path / "outside.jsonl"
    shutil.copyfile(root / manifest["main"]["path"], outside)
    alias = root / "native" / "alias.jsonl"
    alias.symlink_to(outside)
    manifest["main"]["path"] = "native/alias.jsonl"
    _write_manifest(root, manifest)

    with pytest.raises(BundleError, match="codex.*main.path.*inside the bundle"):
        replay_bundle("codex", root)


def test_copilot_manifest_requires_native_session_state_layout(tmp_path):
    root, manifest = _copy_bundle(tmp_path, "copilot")
    wrong_location = root / "native" / "events.jsonl"
    shutil.copyfile(root / manifest["main"]["path"], wrong_location)
    manifest["main"]["path"] = "native/events.jsonl"
    _write_manifest(root, manifest)

    with pytest.raises(BundleError, match="copilot.*main.path.*session-state"):
        replay_bundle("copilot", root)


def test_codex_child_id_must_appear_in_parent_activity(tmp_path):
    root, manifest = _copy_bundle(tmp_path, "codex")
    child_path = codex_fixture.CHILD_TRANSCRIPT.relative_to(codex_fixture.ROOT)
    child = root / child_path
    lines = child.read_text().splitlines()
    header = json.loads(lines[0])
    header["payload"]["id"] = "thread-with-no-parent-activity"
    lines[0] = json.dumps(header)
    child.write_text("\n".join(lines) + "\n", encoding="utf-8")

    bundle = replay_bundle("codex", root)

    assert bundle.children == ()
    assert bundle.session_id == manifest["main"]["session_id"]


def test_codex_main_cannot_be_an_owned_child(tmp_path):
    root, manifest = _copy_bundle(tmp_path, "codex")
    child = codex_fixture.CHILD_TRANSCRIPT.relative_to(codex_fixture.ROOT)
    manifest["main"] = {
        "path": str(child),
        "session_id": codex_sources.session_id_from_file(root / child),
    }
    _write_manifest(root, manifest)

    with pytest.raises(BundleError, match="codex.*main.path.*parent rollout"):
        replay_bundle("codex", root)


@pytest.mark.parametrize("override", ["", "missing-bundle"])
def test_override_diagnostics_name_the_environment_variable(override, monkeypatch):
    monkeypatch.setenv("SLE_FIXTURE_ROOT_CODEX", override)

    with pytest.raises(BundleError, match="SLE_FIXTURE_ROOT_CODEX.*bundle"):
        selected_bundle("codex")
