"""Vesktop 1.7+: Wine-style hooks, the native detector adapter and hook style choice."""

# pylint: disable=missing-function-docstring,protected-access

import json
import os
import struct
import time
from pathlib import Path

import pytest

from veskquest.domain.executables import extract_executables, is_windows_executable
from veskquest.infra.detection import (
    BundledDatabase,
    DetectionMonitor,
    NativeGameDetector,
    extract_asar_file,
    read_asar_index,
)
from veskquest.infra.hooks import STYLE_COPY, STYLE_WINE, WINE_LOADER, HookManager
from veskquest.services import client_context as ctx_module
from veskquest.services.client_context import ClientContext
from veskquest.services.queue import QuestQueue, QueueRunner

from .conftest import wait_for


def make_asar(path: Path, files: dict) -> None:
    """Write a minimal Electron asar holding ``files`` ({"a/b/c": bytes})."""
    tree: dict = {"files": {}}
    blob = b""
    for name, data in files.items():
        node = tree
        *dirs, leaf = name.split("/")
        for part in dirs:
            node = node["files"].setdefault(part, {"files": {}})
        node["files"][leaf] = {"size": len(data), "offset": str(len(blob))}
        blob += data
    header_json = json.dumps(tree).encode()
    padded = header_json + b"\0" * (-len(header_json) % 4)
    header = struct.pack("<II", len(padded) + 4, len(header_json)) + padded
    path.write_bytes(struct.pack("<II", 4, len(header)) + header + blob)


@pytest.fixture(name="manager")
def fixture_manager(tmp_path):
    manager = HookManager(tmp_path / "sandbox", notify=False)
    yield manager
    manager.stop_all()


def read_cmdline(pid):
    return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]


def test_wine_hook_looks_like_a_wine_process(manager):
    hook = manager.start("WoW", "_retail_\\Wow.exe", 30, arguments="-launch", style=STYLE_WINE)
    time.sleep(0.2)
    argv = read_cmdline(hook.pid)
    assert argv[0] == b"C:\\_retail_\\wow.exe"
    exe = os.readlink(f"/proc/{hook.pid}/exe")
    assert Path(exe).name == WINE_LOADER and Path(exe).parent.name == "wow.exe.wine"
    assert argv[-1] == b"-launch"
    assert hook.is_running and hook.style == STYLE_WINE


def test_wine_hooks_are_rediscovered_and_cleaned_up(manager):
    started = manager.start("WoW", "_retail_/wow.exe", 30, style=STYLE_WINE)
    manager.release_owned()
    later = HookManager(manager.sandbox, notify=False)
    found = later.discover()
    assert [(h.name, h.executable, h.style, h.pid) for h in found] == [
        ("WoW", "_retail_/wow.exe", STYLE_WINE, started.pid)
    ]
    assert found[0].is_running
    assert later.stop("_retail_/wow.exe")
    started.process.wait(timeout=3)
    assert not found[0].is_running
    assert not list(manager.games_dir.rglob("*"))


def test_both_styles_can_run_side_by_side(manager):
    linux = manager.start("Linux Game", "bin/linuxgame", 30)
    windows = manager.start("Win Game", "game.exe", 30, style=STYLE_WINE)
    assert linux.style == STYLE_COPY and windows.style == STYLE_WINE
    assert linux.is_running and windows.is_running
    assert manager.stop_all() == 2


def test_unknown_style_is_rejected(manager):
    with pytest.raises(ValueError):
        manager.start("X", "x.exe", 30, style="proton")


@pytest.mark.parametrize(
    "path, os_name, expected",
    [
        ("game.exe", "", True),
        ("bin/game", "", False),
        ("game.exe", "linux", False),
        ("launcher", "win32", True),
        ("GAME.EXE", None, True),
    ],
)
def test_is_windows_executable(path, os_name, expected):
    assert is_windows_executable(path, os_name or "") is expected


def test_extracted_executables_keep_their_os():
    exes = extract_executables(
        {"executables": [{"name": "a.exe", "os": "win32"}, {"name": "a", "os": "linux"}]}
    )
    assert [(e.path, e.os) for e in exes] == [("a.exe", "win32"), ("a", "linux")]


def test_asar_index_and_extraction(tmp_path):
    asar = tmp_path / "app.asar"
    make_asar(asar, {"static/dist/x.node": b"MODULE", "main.js": b"code"})
    assert set(read_asar_index(asar)["files"]) == {"static", "main.js"}
    assert extract_asar_file(asar, ["static", "dist", "x.node"], tmp_path / "out" / "x.node")
    assert (tmp_path / "out" / "x.node").read_bytes() == b"MODULE"
    assert not extract_asar_file(asar, ["missing"], tmp_path / "nope")
    assert read_asar_index(tmp_path / "missing.asar") is None


def test_native_detector_is_found_only_when_shipped(tmp_path):
    with_detector = tmp_path / "new.asar"
    make_asar(with_detector, {"/".join(NativeGameDetector.module_parts()): b"\x7fELF"})
    old = tmp_path / "old.asar"
    make_asar(old, {"main.js": b"arrpc"})
    found = NativeGameDetector.for_asar(with_detector, tmp_path / "vesktop", tmp_path / "cache")
    assert found is not None
    assert found.database == tmp_path / "vesktop" / "sessionData" / "arrpc-detectable-db.json"
    assert NativeGameDetector.for_asar(old, tmp_path / "vesktop", tmp_path / "cache") is None
    assert NativeGameDetector.for_asar(None, tmp_path, tmp_path) is None


def test_hook_style_follows_the_detector(paths, monkeypatch):
    context = ClientContext(paths)
    context.native = None
    assert context.hook_style("game.exe") == STYLE_COPY
    context.native = NativeGameDetector(Path("/x.asar"), Path("/db.json"), paths.cache_dir)
    assert context.hook_style("game.exe") == STYLE_WINE
    assert context.hook_style("bin/game", "linux") == STYLE_COPY
    assert context.hook_style("odd.exe", "linux") == STYLE_COPY
    del monkeypatch  # fixture keeps env isolated


def test_monitor_uses_the_native_detector(paths, monkeypatch, tmp_path):
    database = tmp_path / "db.json"
    database.write_text("[]")
    native = NativeGameDetector(Path("/x.asar"), database, paths.cache_dir, node="/usr/bin/node")
    monkeypatch.setattr(native, "detected_pids", lambda: {111})
    monitor = DetectionMonitor([], paths, state_dir=tmp_path)
    monitor.native = native
    hook = type("H", (), {"pid": 111, "name": "G", "executable": "g.exe", "is_running": True})()
    assert monitor.method == "Vesktop's game detector"
    assert monitor.is_detected(hook) is True
    hook.pid = 222
    assert monitor.is_detected(hook) is False
    native.node = None  # no Node.js: the check is off, not wrong
    assert monitor.method is None and monitor.is_detected(hook) is None


def test_json_games_list_is_read_properly(tmp_path):
    database = tmp_path / "arrpc-detectable-db.json"
    database.write_text(
        json.dumps(
            [
                {
                    "id": "356875221078245376",
                    "name": "Overwatch",
                    "executables": [{"name": "overwatch.exe", "os": "win32"}],
                },
                {
                    "id": "1",
                    "name": "WoW",
                    "executables": [{"name": "_retail_\\wow.exe", "os": "win32"}, {"name": ">g64.exe"}],
                },
                "junk",
            ]
        )
    )
    db = BundledDatabase(database, tmp_path / "cache")
    assert db.knows_executable("overwatch.exe") and db.knows_executable("_retail_/wow.exe")
    assert db.knows_executable("g64.exe") and db.knows_executable("nope.exe") is False
    assert db.knows_app("356875221078245376") and db.knows_app("2") is False


def test_queue_runner_starts_each_game_in_the_chosen_style(paths):
    queue = QuestQueue(paths, spawn=lambda notify: os.getpid())
    queue.path.parent.mkdir(parents=True, exist_ok=True)
    queue.path.write_text(
        json.dumps(
            {
                "items": [
                    {"name": "Win", "path": "win.exe", "arguments": "", "duration_minutes": 1},
                ]
            }
        )
    )
    hooks = HookManager(paths.hook_sandbox, notify=False)
    runner = QueueRunner(queue, hooks, poll_seconds=0.05, style_for=lambda item: STYLE_WINE)
    import threading  # pylint: disable=import-outside-toplevel

    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        assert wait_for(lambda: "win.exe" in hooks.active)
        assert hooks.active["win.exe"].style == STYLE_WINE
        assert "wine hook" in "\n".join(queue.last_log_lines())
    finally:
        hooks.stop("win.exe")
        thread.join(timeout=5)


def test_find_asar_prefers_the_running_binary(tmp_path, monkeypatch):
    resources = tmp_path / "opt" / "resources"
    resources.mkdir(parents=True)
    (resources / "app.asar").write_bytes(b"x")
    monkeypatch.setattr(ctx_module, "read_exe", lambda pid: str(tmp_path / "opt" / "vesktop"))
    status = type("S", (), {"pid": 1, "spec": type("Spec", (), {"database_files": ("/nope/app.asar",)})()})()
    assert ctx_module.find_asar(status) == resources / "app.asar"  # type: ignore[arg-type]
