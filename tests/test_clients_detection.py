"""Discord client detection, settings, bundled games lists and detection checks."""

# pylint: disable=missing-function-docstring

import json
import os
import time

import pytest

from veskquest.infra import clients
from veskquest.infra.clients import CLIENTS, ClientStatus, is_main_process, is_server_process
from veskquest.infra.detection import BundledDatabase, DetectionMonitor
from veskquest.infra.hooks import Hook

VESKTOP, EQUIBOP = CLIENTS
FAKE_ASAR = (
    b'junk po.exports=[{aliases:[],executables:[{is_launcher:!1,name:"overwatch.exe",os:"win32"}],'
    b'hook:!0,id:"356875221078245376",name:"Overwatch"},{executables:[{is_launcher:!1,'
    b'name:"_retail_\\\\wow.exe",os:"win32"},{name:">game64.exe",os:"win32"}],id:"1",name:"WoW"}]'
)


def fake_hook(pid, name="Warframe", exe="warframe.exe"):
    return Hook(name=name, executable=exe, pid=pid, ends_at=time.time() + 60, hook_path="")


def test_bundled_database_knows_games(tmp_path):
    asar = tmp_path / "app.asar"
    asar.write_bytes(FAKE_ASAR)
    db = BundledDatabase(asar, tmp_path / "cache")
    assert db.knows_executable("overwatch.exe")
    assert db.knows_executable("_retail_/wow.exe")
    assert db.knows_executable("game64.exe")
    assert db.knows_executable("new-game.exe") is False
    assert db.knows_app("356875221078245376") and db.knows_app(999) is False
    # The second load comes from the cache, even with the source gone unreadable.
    assert BundledDatabase(asar, tmp_path / "cache").knows_executable("overwatch.exe")


def test_missing_database_means_unknown(tmp_path):
    db = BundledDatabase(tmp_path / "missing.asar", tmp_path / "cache")
    assert db.knows_executable("overwatch.exe") is None and db.knows_app("1") is None
    assert BundledDatabase(None, tmp_path).knows_app("1") is None


def test_unminified_database_format(tmp_path):
    source = tmp_path / "arrpc"
    source.write_bytes(
        b'executables: [\n  {\n    is_launcher: false,\n    name: "overwatch.exe",\n'
        b'    os: "win32"\n  }\n],\nid: "356875221078245376",\n name: "Overwatch"'
    )
    db = BundledDatabase(source, tmp_path / "cache")
    assert db.knows_executable("overwatch.exe") and db.knows_app("356875221078245376")


def test_main_process_detection():
    assert is_main_process(VESKTOP, ["/opt/vesktop/vesktop"])
    assert not is_main_process(VESKTOP, ["/opt/vesktop/vesktop", "--type=gpu-process"])
    assert is_main_process(EQUIBOP, ["electron43", "/usr/lib/equibop/app.asar", "--no-sandbox"])
    assert not is_main_process(EQUIBOP, ["/opt/vesktop/vesktop"])


def test_equibop_server_process_detection():
    assert is_server_process(EQUIBOP, ["/usr/lib/equibop/arrpc/arrpc"])
    assert not is_server_process(EQUIBOP, ["/usr/bin/arrpc"])  # someone else's arRPC
    assert not is_server_process(VESKTOP, ["/usr/lib/equibop/arrpc/arrpc"])


@pytest.mark.parametrize(
    "spec, settings, expected",
    [
        (VESKTOP, {"arRPC": True}, True),
        (VESKTOP, {}, False),
        (EQUIBOP, {"arRPC": True}, True),
        (EQUIBOP, {"arRPC": True, "arRPCDisabled": True}, False),
        (EQUIBOP, {}, None),
    ],
)
def test_rich_presence_settings(spec, settings, expected):
    assert spec.rich_presence(settings) is expected


def test_equibop_counts_as_ready_when_its_arrpc_server_runs(
    monkeypatch, paths
):  # pylint: disable=unused-argument
    """Regression: with no arRPC key in settings, Equibop stayed 'unknown' and never ready."""
    monkeypatch.setattr(clients, "read_settings", lambda spec: {})
    monkeypatch.setattr(clients, "server_running", lambda spec: True)
    assert clients.read_rich_presence(EQUIBOP, running=True) is True
    monkeypatch.setattr(clients, "server_running", lambda spec: False)
    assert clients.read_rich_presence(EQUIBOP, running=True) is None


def write_state(directory, content, idx=0):
    (directory / f"arrpc-state-{idx}").write_text(
        json.dumps(content) if not isinstance(content, str) else content
    )


def test_state_file_confirms_by_pid(tmp_path, paths):
    monitor = DetectionMonitor([], paths, state_dir=tmp_path)
    assert monitor.method is None and monitor.is_detected(fake_hook(123)) is None
    write_state(
        tmp_path,
        {"timestamp": time.time() * 1000, "activities": [{"socketId": "1", "name": "Warframe", "pid": 123}]},
    )
    assert monitor.method == "arRPC state file"
    assert monitor.is_detected(fake_hook(123)) is True
    assert monitor.is_detected(fake_hook(456)) is False


@pytest.mark.parametrize(
    "content",
    [
        {"timestamp": "oops", "activities": []},
        {"timestamp": True},
        {"activities": [{"pid": 1}]},
        [1, 2, 3],
        "not json",
        {"timestamp": 9e99, "activities": "nope"},
    ],
)
def test_malformed_state_files_never_crash(tmp_path, paths, content):
    """Regression: a string timestamp crashed the Now Playing screen."""
    write_state(tmp_path, content)
    monitor = DetectionMonitor([], paths, state_dir=tmp_path)
    assert monitor.is_detected(fake_hook(1)) in (None, False)


def test_log_confirms_by_game_name_and_follows_appends(tmp_path, paths):
    status = ClientStatus(VESKTOP, "native", ["vesktop"], pid=os.getpid(), rich_presence=True)
    log_file, record = paths.client_log("vesktop"), paths.client_launch_record("vesktop")
    log_file.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"pid": os.getpid()}))
    log_file.write_text(
        "[\x1b[38;2;88;101;242marRPC\x1b[0m > process] detected game! Warframe\n"
        "[arRPC > process] detected game! ROBLOX\n"
        "[arRPC > process] lost game! ROBLOX\n"
        "[arRPC > process] detected game! Half"  # incomplete line
    )
    monitor = DetectionMonitor([status], paths, state_dir=tmp_path)
    assert monitor.method == "client log (started by veskquest)"
    assert monitor.is_detected(fake_hook(1, "Warframe")) is True
    assert monitor.is_detected(fake_hook(1, "ROBLOX", "roblox.exe")) is False
    assert monitor.is_detected(fake_hook(1, "x.exe", "x.exe")) is None  # manual hook

    with open(log_file, "a", encoding="utf-8") as log:
        log.write("-Life\n[arRPC > process] lost game! Warframe\n")
    assert monitor.is_detected(fake_hook(1, "Half-Life", "hl.exe")) is True
    assert monitor.is_detected(fake_hook(1, "Warframe")) is False

    record.write_text(json.dumps({"pid": 1}))  # a log from an earlier client run doesn't count
    assert monitor.method is None
