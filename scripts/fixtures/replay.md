# Replay sanitized native captures offline

Run these commands from the extractor checkout after
`uv sync --locked --extra test`. In the private workflow, run the baseline and
candidate commands at the same recorded extractor commit. Use one candidate
bundle per harness and keep the pytest exit status and output for each run.

| Harness | Baseline with the override unset | Candidate |
| --- | --- | --- |
| Claude Code | `env -u SLE_FIXTURE_ROOT_CLAUDE uv run --locked pytest scripts -m claude_replay` | `SLE_FIXTURE_ROOT_CLAUDE=/path/to/claude-bundle uv run --locked pytest scripts -m claude_replay` |
| Codex | `env -u SLE_FIXTURE_ROOT_CODEX uv run --locked pytest scripts -m codex_replay` | `SLE_FIXTURE_ROOT_CODEX=/path/to/codex-bundle uv run --locked pytest scripts -m codex_replay` |
| GitHub Copilot CLI | `env -u SLE_FIXTURE_ROOT_COPILOT uv run --locked pytest scripts -m copilot_replay` | `SLE_FIXTURE_ROOT_COPILOT=/path/to/copilot-bundle uv run --locked pytest scripts -m copilot_replay` |

Append `--collect-only -q` to list the current replay node IDs for a harness.
Tests opt in by requesting its replay fixture. Historical recordings, sanitizer
checks, and deliberately controlled inputs keep their committed fixture paths
when run in the same pytest invocation. Each committed baseline selects a
version directory. Tests discover its main log and related child files during
execution from the native layout and recorded identities.

## Bundle layout and manifest

Put `manifest.json`, `coverage.json`, `native/`, and `assets/` at the bundle
root. Keep native names and directory relationships under `native/`. Retain the
prepared inputs and snapshots used by the checks under `assets/`. For example,
the Codex image check compares the persisted image with bytes from the prepared
image assets, and plan checks compare recorded plan versions with the editor
snapshots. See each [committed capture](README.md#native-evidence-and-limits)
for the corresponding asset layout.

Each manifest path is relative to the bundle root and must resolve to a file
under its `native/` directory. Include every native file you intend to declare
as a sidecar or support file. A declared file must exist. Omit a sidecar whose
interaction produced no file. An empty `sidecars` array is valid. Replay uses
native evidence to select related child transcripts from the declared files.
The downstream workflow uses `coverage.json` to classify missing evidence.
Replay leaves the ledger available for that step.

### Claude Code

```json
{
  "schema_version": 1,
  "harness": "claude",
  "cli_version": "2.1.312",
  "run_id": "daily-claude-123",
  "main": {
    "session_id": "65036844-09ed-4e91-8ed7-8636dfd163db",
    "path": "native/65036844-09ed-4e91-8ed7-8636dfd163db.jsonl"
  },
  "sidecars": [
    {"path": "native/65036844-09ed-4e91-8ed7-8636dfd163db/subagents/agent-a2923ceb80fc3e3ac.jsonl"},
    {"path": "native/65036844-09ed-4e91-8ed7-8636dfd163db/subagents/agent-a2923ceb80fc3e3ac.meta.json"}
  ]
}
```

A child transcript belongs in the main transcript's `<stem>/subagents/`
directory and carries the main log's recorded `sessionId`. Keep the adjacent
`.meta.json` when the CLI writes it.

### Codex

```json
{
  "schema_version": 1,
  "harness": "codex",
  "cli_version": "0.166.0",
  "run_id": "daily-codex-123",
  "main": {
    "session_id": "01a18e5c-0900-7111-91f6-195916aa5e3c",
    "path": "native/rollout-2026-10-30T15-49-18-01a18e5c-0900-7111-91f6-195916aa5e3c.jsonl"
  },
  "sidecars": [
    {"path": "native/rollout-2026-10-30T15-53-14-01a18e5f-a3ec-7360-a6f5-c31e4e8ebb77.jsonl"}
  ]
}
```

Replay verifies the owning `session_meta` in each rollout. The child records
the main rollout's ID as its parent, and the main rollout includes the child's
ID in recorded subagent activity.

### GitHub Copilot CLI

```json
{
  "schema_version": 1,
  "harness": "copilot",
  "cli_version": "1.0.104-3",
  "run_id": "daily-copilot-123",
  "main": {
    "session_id": "07640183-dc62-4ab4-813f-d9f285a63b90",
    "path": "native/session-state/07640183-dc62-4ab4-813f-d9f285a63b90/events.jsonl"
  },
  "sidecars": []
}
```

The directory name and the main log's primary `session.start` ID must match
`main.session_id`. Child activity is inline and uses recorded agent scope.
Replay needs the event log and its prepared assets. Other native files, such
as `plan.md`, can be declared if retained with the bundle.

## Verification and private workflow handoff

`uv run --locked pytest scripts/test_fixture_replay.py` runs each replay marker
against a temporary copy of the corresponding committed capture with a v1
manifest. It also removes evidence to prove the tests read the candidate,
checks collection and main-session behavior with missing children, and
exercises malformed overrides. The regular suite runs against the committed
baseline when the override variables are unset.

A missing child is reported by the child check. An invalid override, including
an empty variable, wrong identity, escaping path, or missing declared file,
fails during replay fixture setup. Keep the attempt's bundle and pytest output
with the harness, CLI version, run ID, and extractor commit.

For QUAL-3218, permit up to two automatic recaptures after the initial attempt
per harness and CLI version when incomplete capture is the only finding. Keep
each attempt and verdict independently identifiable. A passing retry can verify
the version. If both retries remain incomplete, summarize the attempts and
leave the version unverified. Route compatibility and operational failures
through the existing alert path and preserve their evidence.

Use the replay markers to inventory selectors for QUAL-3212. Confirm the
manifest and invocations with the private producer and consumer on QUAL-3209
before merging either side.
