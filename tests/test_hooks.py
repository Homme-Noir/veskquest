"""Creating, finding and stopping dummy game processes."""

# pylint: disable=missing-function-docstring,protected-access

import os
import signal
import time
from pathlib import Path

import pytest

from veskquest.errors import HookError
from veskquest.infra import hooks as hooks_module
from veskquest.infra.hooks import HookManager, build_dummy_code, parse_dummy_code

from .conftest import wait_for


@pytest.fixture(name="manager")
def fixture_manager(tmp_path):
    manager = HookManager(tmp_path / "sandbox", notify=False)
    yield manager
    manager.stop_all()


def read_cmdline(pid):
    return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]


def test_hook_stays_alive_and_matches_arrpc_rules(manager):
    """argv[0] and /proc/<pid>/exe both end with the game path, including folders."""
    hook = manager.start("WoW", "_retail_\\Wow.exe", duration_seconds=5, arguments="-launch fast")
    time.sleep(0.2)
    argv = read_cmdline(hook.pid)
    assert argv[0].decode().endswith("/_retail_/wow.exe")
    assert os.readlink(f"/proc/{hook.pid}/exe").endswith("/_retail_/wow.exe")
    assert b" ".join(argv[1:]).decode().endswith("-launch fast")
    assert hook.is_running

    assert manager.stop("_retail_/wow.exe")
    assert not hook.is_running
    assert not (manager.games_dir / "_retail_").exists()


def test_copied_interpreter_finds_its_stdlib(manager):
    """Regression: relocatable Pythons died at once when copied (no 'encodings')."""
    hook = manager.start("Deep", "a/b/c/deep.exe", duration_seconds=5)
    time.sleep(0.5)
    assert hook.is_running
    assert manager._runtime_link().is_symlink()


def test_hook_that_cannot_run_is_an_error_not_a_success(tmp_path):
    """Regression: a hook that died at once used to be reported as launched."""
    manager = HookManager(tmp_path / "sandbox", notify=False, interpreter="/bin/false")
    with pytest.raises(HookError):
        manager.start("X", "x.exe", duration_seconds=60)
    assert not manager.active


def test_unparseable_arguments_are_a_hook_error(manager):
    with pytest.raises(HookError):
        manager.start("X", "x.exe", 60, arguments='-name "unterminated')


def test_rejects_bad_input(manager):
    with pytest.raises(ValueError):
        manager.start("Nothing", "../..", duration_seconds=1)
    with pytest.raises(ValueError):
        manager.start("Zero", "zero.exe", duration_seconds=0)
    with pytest.raises(ValueError):
        manager.start("Text", "text.exe", duration_seconds="60")  # type: ignore[arg-type]


def test_path_traversal_stays_in_sandbox(manager, tmp_path):
    manager.start("Escape", "../escape.exe", duration_seconds=5)
    assert (manager.games_dir / "escape.exe").is_file()
    assert not (tmp_path / "escape.exe").exists()


def test_game_paths_cannot_reach_the_stdlib_link(manager):
    """A game named like the runtime link must never write into the real stdlib."""
    link_name = str(manager._runtime_link().relative_to(manager.sandbox))
    hook = manager.start("Sneaky", f"{link_name}/evil.exe", duration_seconds=5)
    assert hook.hook_path.startswith(str(manager.games_dir))
    real_stdlib = Path(os.readlink(manager._runtime_link()))
    assert not (real_stdlib / "evil.exe").exists()
    manager.stop(hook.executable)
    assert not (real_stdlib / "evil.exe").exists()
    assert manager._runtime_link().is_symlink()


def test_prune_finished_removes_expired_hooks(manager):
    manager.start("Quick", "quick.exe", duration_seconds=1)
    assert wait_for(manager.prune_finished, timeout=5)
    assert "quick.exe" not in manager.active
    assert not (manager.games_dir / "quick.exe").exists()


def test_orphaned_hook_files_are_swept(manager, monkeypatch):
    """Regression: hooks killed while no one watched left their files behind."""
    hook = manager.start("Y", "dir/y.exe", duration_seconds=60)
    os.kill(hook.pid, signal.SIGKILL)
    hook.process.wait()
    later = HookManager(manager.sandbox, notify=False)
    monkeypatch.setattr(hooks_module, "ORPHAN_MIN_AGE_SECONDS", 0)
    later.discover()
    later.prune_finished()
    assert not list(manager.games_dir.rglob("*"))


def test_dummy_code_round_trips_state():
    code = build_dummy_code("Game; with 'quotes'\nand newline", 1730000000, "/usr/bin/notify-send")
    assert parse_dummy_code(code) == (1730000000, "Game; with 'quotes'\nand newline")
    assert parse_dummy_code("import os") is None
    assert parse_dummy_code("E=True; N='x'") is None


def test_background_hooks_are_found_by_a_later_run(manager):
    started = manager.start("Warframe", "warframe.exe", duration_seconds=30)
    manager.release_owned()  # simulate exiting while leaving it running

    second = HookManager(manager.sandbox, notify=False)
    found = second.discover()
    assert [(h.name, h.executable, h.pid) for h in found] == [("Warframe", "warframe.exe", started.pid)]
    assert not found[0].owned and 25 <= found[0].remaining_seconds <= 30

    second.stop_owned()
    assert found[0].is_running  # not ours, so left alone

    assert second.stop_all() == 1
    started.process.wait(timeout=3)
    assert not found[0].is_running
    assert not list(manager.games_dir.rglob("*"))


def test_stop_all_keeps_the_sandbox_usable(manager):
    manager.start("A", "A.exe", duration_seconds=5)
    manager.stop_all()
    assert manager.sandbox.exists()
    manager.start("B", "B.exe", duration_seconds=5)
    assert (manager.games_dir / "b.exe").is_file()
