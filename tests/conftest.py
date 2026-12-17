"""Shared fixtures: every test gets its own runtime, cache and config directories."""

import time

import pytest

from veskquest.paths import AppPaths


@pytest.fixture(name="paths")
def fixture_paths(tmp_path, monkeypatch):
    """Isolated AppPaths, with the XDG variables pointing at the same place."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    # Windows reads these instead of the XDG variables.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    return AppPaths.from_env()


def wait_for(condition, timeout=10.0):
    """Poll ``condition`` until it is truthy or ``timeout`` passes."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return False
