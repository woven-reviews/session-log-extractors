"""Exercise offline replay through pytest."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("override", ["", "missing-bundle"])
def test_bad_override_never_falls_back_and_fixed_checks_still_pass(override):
    env = os.environ.copy()
    env["SLE_FIXTURE_ROOT_CODEX"] = override

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "scripts/test_codex_fixture.py::test_native_human_text_preserves_literal_harness_markup",
            "scripts/test_codex_fixture.py::test_rollout_selection_uses_native_relationships",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=Path(__file__).resolve().parent.parent,
    )

    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 error" in result.stdout
    assert "7 passed" in result.stdout
    assert "SLE_FIXTURE_ROOT_CODEX" in result.stdout
