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
The replay checks use the current approved recording by default. They include
running the extractor's command-line script against the recording. Tests for
historical formats, sanitization, and controlled edge cases read their inputs
directly, even when run in the same pytest invocation. When promoting a new
capture, retain the smallest piece of older recorded evidence needed to test
each older format we still support.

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

For example, a Codex manifest can declare a main rollout and one child:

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

Use `claude`, `codex`, or `copilot` for the harness. Each CLI keeps its
native layout and relationships:

- **Claude Code** puts child transcripts under the main transcript's
  `<stem>/subagents/` directory. They carry the main log's `sessionId`. The
  child-summary check uses the adjacent `.meta.json` to verify the agent type.
- **Codex** records the parent ID in the child's rollout and the child ID in
  the parent's subagent activity.
- **GitHub Copilot CLI** writes the main log to
  `native/session-state/<session_id>/events.jsonl`. The directory and the
  primary `session.start` record must agree on the session ID. Child activity
  appears in the same log.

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
