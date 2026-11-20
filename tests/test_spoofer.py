"""Tests for creating, finding and stopping dummy game processes."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

import os
import time
from pathlib import Path

import pytest

from veskquest.spoofer import (
    GameExecutable,
    ProcessSpoofer,
    build_dummy_code,
    parse_dummy_code,
)


def read_cmdline(pid):
    return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]


def test_stop_all_keeps_run_dir_for_future_processes(tmp_path):
    spoofer = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)

    spoofer.start_game("Example Game", "Example.exe", duration_seconds=1)
    spoofer.stop_all()

    assert spoofer.run_dir.exists()

    spoofer.start_game("Next Game", "Next.exe", duration_seconds=1)
    assert (spoofer.run_dir / "next.exe").is_file()

    spoofer.stop_all()


def test_sanitizes_path_like_executable_name(tmp_path):
    spoofer = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)

    spoofer.start_game("Example Game", "../escape.exe", duration_seconds=1)
    assert (spoofer.run_dir / "escape.exe").is_file()
    assert not (tmp_path / "escape.exe").exists()

    spoofer.stop_all()


def test_cmdline_matches_arrpc_suffix_rules(tmp_path):
    """arRPC matches argv[0] path suffixes, including directories."""
    spoofer = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)

    active = spoofer.start_game(
        "WoW", "_retail_\\Wow.exe", duration_seconds=5, arguments="-launch fast"
    )
    time.sleep(0.2)
    argv = read_cmdline(active.pid)

    assert argv[0].decode().lower().endswith("/_retail_/wow.exe")
    # Newer arRPC builds read the real binary path instead of argv[0].
    assert os.readlink(f"/proc/{active.pid}/exe").endswith("/_retail_/wow.exe")
    assert b" ".join(argv[1:]).decode().find("-launch fast") > -1
    assert active.is_running

    assert spoofer.stop_game("_retail_/wow.exe")
    assert not active.is_running
    assert not (spoofer.run_dir / "_retail_").exists()


def test_prune_finished_removes_expired_hooks(tmp_path):
    spoofer = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)
    spoofer.start_game("Quick", "quick.exe", duration_seconds=1)

    deadline = time.time() + 5
    while time.time() < deadline and not spoofer.prune_finished():
        time.sleep(0.1)

    assert "quick.exe" not in spoofer.active_processes
    assert not (spoofer.run_dir / "quick.exe").exists()


def test_rejects_empty_names(tmp_path):
    spoofer = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)
    with pytest.raises(ValueError):
        spoofer.start_game("Nothing", "../..", duration_seconds=1)


def test_extract_executables_skips_launchers_and_mac(tmp_path):
    spoofer = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)
    app = {
        "executables": [
            {"is_launcher": True, "name": "launcher.exe", "os": "win32"},
            {"is_launcher": False, "name": "game.app", "os": "darwin"},
            {"is_launcher": False, "name": "bin/game.exe", "os": "win32"},
            {"is_launcher": False, "name": ">game64.exe", "os": "win32", "arguments": "-x"},
            {"is_launcher": False, "name": "bin/game.exe", "os": "win32"},
        ]
    }

    assert spoofer.extract_executables(app) == [
        GameExecutable("bin/game.exe"),
        GameExecutable("game64.exe", "-x"),
    ]


def test_dummy_code_round_trips_state():
    code = build_dummy_code("Game; with 'quotes'\nand newline", 1730000000, "/usr/bin/notify-send")
    assert parse_dummy_code(code) == (1730000000, "Game; with 'quotes'\nand newline")
    assert parse_dummy_code("import os") is None


def test_background_hooks_are_found_by_a_later_run(tmp_path):
    first = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)
    started = first.start_game("Warframe", "warframe.exe", duration_seconds=30)
    first.active_processes.clear()  # simulate exiting while leaving it running

    second = ProcessSpoofer(run_dir=tmp_path / "sandbox", notify=False)
    found = second.discover()

    assert [(r.name, r.executable, r.pid) for r in found] == [
        ("Warframe", "warframe.exe", started.pid)
    ]
    assert not found[0].owned
    assert 25 <= found[0].remaining_seconds <= 30

    second.stop_owned()
    assert found[0].is_running  # not ours, so left alone

    second.stop_all()
    started.process.wait(timeout=3)
    assert not found[0].is_running
    assert not list((tmp_path / "sandbox").iterdir())
