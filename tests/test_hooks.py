"""Creating, finding and stopping dummy game processes (stub-based hooks)."""

# pylint: disable=missing-function-docstring,protected-access

import os
import signal
import sys
import time
from pathlib import Path

import pytest

from veskquest.errors import HookError
from veskquest.infra import hooks as hooks_module
from veskquest.infra.hooks import (
    STYLE_COPY,
    STYLE_WINE,
    WINE_LOADER,
    HookManager,
    build_hook_args,
    find_stub,
    parse_hook_args,
)

from .conftest import wait_for

LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc directly")


@pytest.fixture(name="manager")
def fixture_manager(tmp_path):
    manager = HookManager(tmp_path / "sandbox", notify=False)
    yield manager
    manager.stop_all()


def read_cmdline(pid):
    return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]


def test_stub_ships_with_the_package():
    assert find_stub().is_file()


@LINUX_ONLY
def test_hook_path_matches_discord_suffix_rules(manager):
    hook = manager.start("WoW", "_retail_\\Wow.exe", duration_seconds=5, arguments="-launch fast")
    time.sleep(0.2)
    argv = read_cmdline(hook.pid)
    assert argv[0].decode().endswith("/games/_retail_/wow.exe")
    assert os.readlink(f"/proc/{hook.pid}/exe").endswith("/games/_retail_/wow.exe")
    assert argv[-2:] == [b"-launch", b"fast"]
    assert hook.is_running and hook.style == STYLE_COPY

    assert manager.stop("_retail_/wow.exe")
    assert not hook.is_running
    assert not (manager.games_dir / "_retail_").exists()


@LINUX_ONLY
def test_wine_hook_looks_like_a_wine_process(manager):
    hook = manager.start("WoW", "_retail_/wow.exe", 30, arguments="-launch", style=STYLE_WINE)
    time.sleep(0.2)
    argv = read_cmdline(hook.pid)
    assert argv[0] == b"C:\\_retail_\\wow.exe" and argv[-1] == b"-launch"
    exe = Path(os.readlink(f"/proc/{hook.pid}/exe"))
    assert exe.name == WINE_LOADER and exe.parent.name == "wow.exe.wine"


def test_hook_runs_for_its_duration_then_exits(manager):
    hook = manager.start("Quick", "quick.exe", duration_seconds=1)
    assert hook.is_running
    assert wait_for(lambda: not hook.is_running, timeout=5)
    assert hook.process.returncode == 0
    assert wait_for(manager.prune_finished, timeout=5)
    assert not (manager.games_dir / "quick.exe").exists()


def test_hook_that_cannot_run_is_an_error_not_a_success(tmp_path):
    """A broken stub must be reported, not shown as a launched game."""
    broken = tmp_path / "broken"
    broken.write_bytes(b"not a program")
    broken.chmod(0o755)
    manager = HookManager(tmp_path / "sandbox", notify=False, stub=broken)
    with pytest.raises(HookError):
        manager.start("X", "x.exe", duration_seconds=60)
    assert not manager.active


def test_unparseable_arguments_are_a_hook_error(manager):
    with pytest.raises(HookError):
        manager.start("X", "x.exe", 60, arguments='-name "unterminated')


def test_rejects_bad_input(manager):
    for args in (("Nothing", "../..", 1), ("Zero", "zero.exe", 0), ("Text", "text.exe", "60")):
        with pytest.raises(ValueError):
            manager.start(*args)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        manager.start("Style", "s.exe", 5, style="proton")


def test_path_traversal_stays_in_sandbox(manager, tmp_path):
    manager.start("Escape", "../escape.exe", duration_seconds=5)
    assert (manager.games_dir / "escape.exe").is_file()
    assert not (tmp_path / "escape.exe").exists()


def test_hook_args_round_trip_odd_names():
    for name in ("Game; with 'quotes'\nand newline", "Pokémon™", "[/] markup", ""):
        argv = ["x", *build_hook_args(name, 1730000000, 900, None), "-extra"]
        assert parse_hook_args(argv)[:2] == (1730000000, name)
        assert parse_hook_args(argv)[3] == 900
    assert parse_hook_args(["x", "--veskquest-hook", "nope", "1", "0", "zz", "-"]) is None
    assert parse_hook_args(["python", "-c", "pass"]) is None


def test_background_hooks_are_found_by_a_later_run(manager):
    started = manager.start("Warframe", "warframe.exe", duration_seconds=30)
    manager.release_owned()  # simulate exiting while leaving it running

    second = HookManager(manager.sandbox, notify=False)
    found = second.discover()
    assert [(h.name, h.executable, h.pid) for h in found] == [("Warframe", "warframe.exe", started.pid)]
    assert not found[0].owned and 25 <= found[0].remaining_seconds <= 31

    second.stop_owned()
    assert found[0].is_running  # not ours, so left alone

    assert second.stop_all() == 1
    started.process.wait(timeout=3)
    assert not found[0].is_running
    assert not manager.games_dir.exists() or not list(manager.games_dir.rglob("*"))


@LINUX_ONLY
def test_wine_hooks_are_rediscovered(manager):
    started = manager.start("WoW", "_retail_/wow.exe", 30, style=STYLE_WINE)
    manager.release_owned()
    found = HookManager(manager.sandbox, notify=False).discover()
    assert [(h.executable, h.style, h.pid) for h in found] == [("_retail_/wow.exe", STYLE_WINE, started.pid)]


def test_time_left_ignores_time_asleep(manager, monkeypatch):
    """Regression: after a laptop slept, the list showed '0m 00s left' for a running hook."""
    hook = manager.start("Sleepy", "sleepy.exe", duration_seconds=600)
    before = hook.remaining_seconds
    monkeypatch.setattr(hooks_module, "suspended_seconds", lambda: hook.suspended_at_start + 3600)
    monkeypatch.setattr(hooks_module.time, "time", lambda real=time.time: real() + 3600)
    assert abs(hook.remaining_seconds - before) <= 2


@LINUX_ONLY
def test_orphaned_hook_files_are_swept(manager, monkeypatch):
    hook = manager.start("Y", "dir/y.exe", duration_seconds=60)
    os.kill(hook.pid, signal.SIGKILL)
    hook.process.wait()
    later = HookManager(manager.sandbox, notify=False)
    monkeypatch.setattr(hooks_module, "ORPHAN_MIN_AGE_SECONDS", 0)
    later.discover()
    later.prune_finished()
    assert not list(manager.games_dir.rglob("*"))


def test_stop_all_keeps_the_sandbox_usable(manager):
    manager.start("A", "A.exe", duration_seconds=5)
    manager.stop_all()
    manager.start("B", "B.exe", duration_seconds=5)
    assert (manager.games_dir / "b.exe").is_file()


@LINUX_ONLY
def test_leftovers_from_version_1_are_cleaned_up_safely(tmp_path):
    """Regression: a `.probe` folder from 1.x made the new probe crash with IsADirectoryError."""
    sandbox = tmp_path / "sandbox"
    real_stdlib = tmp_path / "real-stdlib"
    real_stdlib.mkdir()
    (real_stdlib / "os.py").write_text("# must survive")
    (sandbox / ".probe").mkdir(parents=True)
    (sandbox / "lib").mkdir()
    (sandbox / "lib" / "python3.14").symlink_to(real_stdlib, target_is_directory=True)
    manager = HookManager(sandbox, notify=False)
    try:
        hook = manager.start("A", "a.exe", 5)
        assert hook.is_running
        assert not (sandbox / ".probe").exists() and not (sandbox / "lib").exists()
        assert (real_stdlib / "os.py").read_text() == "# must survive"
    finally:
        manager.stop_all()
