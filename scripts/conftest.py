"""Only tests that request a harness replay fixture load a candidate bundle."""

import pytest
from fixture_replay import BundleError, selected_bundle

_REPLAY_FIXTURES = ("claude_replay", "codex_replay", "copilot_replay")


def pytest_configure(config):
    for name in _REPLAY_FIXTURES:
        config.addinivalue_line(
            "markers",
            f"{name}: native fixture replay for {name.removesuffix('_replay')}",
        )


def pytest_collection_modifyitems(items):
    for item in items:
        for name in _REPLAY_FIXTURES:
            if name in getattr(item, "fixturenames", ()):
                item.add_marker(name)


def _replay(harness):
    try:
        return selected_bundle(harness)
    except BundleError as exc:
        pytest.fail(str(exc), pytrace=False)


@pytest.fixture(scope="session")
def claude_replay():
    return _replay("claude")


@pytest.fixture(scope="session")
def codex_replay():
    return _replay("codex")


@pytest.fixture(scope="session")
def copilot_replay():
    return _replay("copilot")
