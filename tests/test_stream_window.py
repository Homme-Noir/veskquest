"""Tests for placing the stream window out of the way."""

# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

import subprocess

import pytest

from veskquest.infra import stream_window


class FakeHyprctl:
    """Records hyprctl calls and answers with the given outputs in order."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, args, **_kwargs):
        self.calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=self.outputs.pop(0), stderr="")


@pytest.fixture(name="hyprland")
def fixture_hyprland(monkeypatch):
    """Pretend to run under Hyprland with hyprctl installed."""
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(stream_window.shutil, "which", lambda name: f"/usr/bin/{name}")
    return monkeypatch


def test_lua_hyprland_starts_window_hidden(hyprland):
    fake = FakeHyprctl(["ok"])
    hyprland.setattr(stream_window.subprocess, "run", fake)

    toggle = stream_window._start_hidden_on_hyprland(  # pylint: disable=protected-access
        ["python3", "window.py", "--title", "Warframe"]
    )

    assert 'workspace = "special:veskquest silent"' in fake.calls[0][-1]
    assert "toggle_special" in toggle


def test_classic_hyprland_syntax_is_the_fallback(hyprland):
    fake = FakeHyprctl(["error: lua not available", "ok"])
    hyprland.setattr(stream_window.subprocess, "run", fake)

    toggle = stream_window._start_hidden_on_hyprland(["yad"])  # pylint: disable=protected-access

    assert fake.calls[1][2:] == ["exec", "[workspace special:veskquest silent] yad"]
    assert toggle == "hyprctl dispatch togglespecialworkspace veskquest"


def test_not_hyprland_means_a_normal_small_window(monkeypatch):
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert stream_window._start_hidden_on_hyprland(["yad"]) == ""  # pylint: disable=protected-access
    assert stream_window.WINDOW_SIZE == (480, 270)
