"""Load a sanitized recording for tests that opt into native fixture replay."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import claude_fixture
import codex_fixture
import copilot_fixture

from session_log_extractors import claude_sources, codex_sources, copilot_sources
from session_log_extractors.codex_rollouts import CodexRolloutKind
from session_log_extractors.json_types import JsonValue, parse_json

_Harness = Literal["claude", "codex", "copilot"]


class BundleError(ValueError):
    """A candidate override cannot be replayed."""


@dataclass(frozen=True)
class ReplayBundle:
    harness: _Harness
    root: Path
    main: Path
    session_id: str
    children: tuple[Path, ...]

    @property
    def assets(self) -> Path:
        return self.root / "assets"

    def require_child(self) -> Path:
        assert len(self.children) == 1, (
            f"{self.harness} replay requires one related child transcript "
            f"for this check, found {len(self.children)}"
        )
        return self.children[0]


def _object(value: JsonValue, field: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _string(value: JsonValue, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value


def _safe_location(root: Path, path: Path, field: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"{field} must resolve inside the bundle")
    return resolved


def _native_file(root: Path, value: JsonValue, field: str) -> Path:
    relative = Path(_string(value, field))
    if relative.is_absolute():
        raise ValueError(f"{field} must be bundle-relative")
    path = _safe_location(root, root / relative, field)
    if relative.parts[:1] != ("native",) or not path.parent.is_relative_to(
        root / "native"
    ):
        raise ValueError(f"{field} must be under native/")
    if not path.is_file():
        raise ValueError(f"{field} is missing or is not a file: {relative}")
    return path


def _manifest(root: Path, harness: _Harness) -> dict[str, JsonValue]:
    path = _safe_location(root, root / "manifest.json", "manifest.json")
    try:
        data = parse_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read manifest.json: {exc}") from exc
    manifest = _object(data, "manifest")
    version = manifest.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("schema_version must be 1")
    if manifest.get("harness") != harness:
        raise ValueError(f"harness must be {harness}")
    _string(manifest.get("cli_version"), "cli_version")
    _string(manifest.get("run_id"), "run_id")
    return manifest


def _sidecar_paths(root: Path, sidecars: JsonValue) -> list[Path]:
    if not isinstance(sidecars, list):
        raise ValueError("sidecars must be an array")
    paths = []
    for index, entry in enumerate(sidecars):
        field = f"sidecars[{index}]"
        sidecar = _object(entry, field)
        path = _native_file(root, sidecar.get("path"), f"{field}.path")
        if path not in paths:
            paths.append(path)
    return paths


def _claude_ids(path: Path) -> set[str]:
    identities = set()
    for entry in claude_sources.load_entries(path):
        value = entry.get("sessionId")
        if isinstance(value, str) and value:
            identities.add(value)
    return identities


def _check_recorded_id(matches: bool) -> None:
    if not matches:
        raise ValueError(
            "main transcript recorded session ID does not match main.session_id"
        )


def _claude_children(
    root: Path, main: Path, session_id: str, sidecars: list[Path]
) -> tuple[Path, ...]:
    _check_recorded_id(_claude_ids(main) == {session_id})
    directory = main.with_suffix("") / "subagents"
    children = []
    for path in sidecars:
        if path.parent != directory or path.suffix != ".jsonl":
            continue
        if _claude_ids(path) == {session_id}:
            _safe_location(
                root, path.with_suffix(".meta.json"), "Claude child metadata"
            )
            children.append(path)
    return tuple(children)


def _codex_children(
    main: Path, session_id: str, sidecars: list[Path]
) -> tuple[Path, ...]:
    parent = codex_sources.read_source(main)
    _check_recorded_id(parent.session_id == session_id)
    if (
        parent.rollout.kind != CodexRolloutKind.ORDINARY
        or parent.parent_session_id is not None
    ):
        raise ValueError("main.path must identify a parent rollout")
    child_ids = codex_fixture.recorded_child_ids(parent.entries)
    children = []
    for path in sidecars:
        if path == main or path.suffix != ".jsonl":
            continue
        child = codex_sources.read_source(path)
        if child.parent_session_id == session_id and child.session_id in child_ids:
            children.append(path)
    return tuple(children)


def _check_copilot_identity(root: Path, main: Path, session_id: str) -> None:
    relative = main.relative_to(root)
    if relative.parts != ("native", "session-state", session_id, "events.jsonl"):
        raise ValueError(
            "main.path must be native/session-state/<session_id>/events.jsonl"
        )
    source = copilot_sources.read_source(main)
    _check_recorded_id(source.session.session_id == session_id)


def _native_children(
    root: Path, harness: _Harness, main: Path, session_id: str, sidecars: list[Path]
) -> tuple[Path, ...]:
    if harness == "claude":
        return _claude_children(root, main, session_id, sidecars)
    if harness == "codex":
        return _codex_children(main, session_id, sidecars)
    _check_copilot_identity(root, main, session_id)
    return ()


def replay_bundle(harness: _Harness, root: Path) -> ReplayBundle:
    """Check bundle integrity and select related recorded native files."""
    try:
        root = root.resolve()
        manifest = _manifest(root, harness)
        main = _object(manifest.get("main"), "main")
        session_id = _string(main.get("session_id"), "main.session_id")
        path = _native_file(root, main.get("path"), "main.path")
        sidecars = _sidecar_paths(root, manifest.get("sidecars"))
        _safe_location(root, root / "assets", "assets")
        children = _native_children(root, harness, path, session_id, sidecars)
    except (OSError, ValueError, RuntimeError) as exc:
        raise BundleError(f"{harness} replay bundle at {root}: {exc}") from exc
    return ReplayBundle(harness, root, path, session_id, children)


def selected_bundle(harness: _Harness) -> ReplayBundle:
    """Use the committed capture only when the corresponding override is unset."""
    variable = f"SLE_FIXTURE_ROOT_{harness.upper()}"
    override = os.environ.get(variable)
    if override is None:
        return _committed_bundle(harness)
    if not override.strip():
        raise BundleError(f"{variable}: {harness} replay bundle root is empty")
    try:
        return replay_bundle(harness, Path(override))
    except BundleError as exc:
        raise BundleError(f"{variable}: {exc}") from exc


def _committed_bundle(harness: _Harness) -> ReplayBundle:
    if harness == "claude":
        return ReplayBundle(
            harness,
            claude_fixture.ROOT,
            claude_fixture.TRANSCRIPT,
            claude_fixture.TRANSCRIPT.stem,
            (claude_fixture.CHILD_TRANSCRIPT,),
        )
    if harness == "codex":
        session_id = codex_sources.session_id_from_file(codex_fixture.TRANSCRIPT)
        assert session_id, "Committed Codex capture lacks a recorded session ID"
        return ReplayBundle(
            harness,
            codex_fixture.ROOT,
            codex_fixture.TRANSCRIPT,
            session_id,
            (codex_fixture.CHILD_TRANSCRIPT,),
        )
    return ReplayBundle(
        harness,
        copilot_fixture.ROOT,
        copilot_fixture.TRANSCRIPT,
        copilot_fixture.SESSION_ID,
        (),
    )
