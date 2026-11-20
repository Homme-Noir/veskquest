"""Tests for Discord client detection, settings, bundled databases and detection checks."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

import json
import os
import tempfile
import time

import pytest

from veskquest import clients
from veskquest.clients import (
    CLIENTS,
    BundledDatabase,
    ClientStatus,
    DetectionMonitor,
    is_main_process,
)
from veskquest.spoofer import ActiveProcess

FAKE_ASAR = (
    b'junk po.exports=[{aliases:[],executables:[{is_launcher:!1,name:"overwatch.exe",os:"win32"}],'
    b'hook:!0,id:"356875221078245376",name:"Overwatch"},{executables:[{is_launcher:!1,'
    b'name:"_retail_\\\\wow.exe",os:"win32"},{name:">game64.exe",os:"win32"}],id:"1",name:"WoW"}]'
)


def test_bundled_database_knows_games(tmp_path):
    asar = tmp_path / "app.asar"
    asar.write_bytes(FAKE_ASAR)
    db = BundledDatabase(asar, cache_dir=tmp_path / "cache")

    assert db.knows_executable("overwatch.exe")
    assert db.knows_executable("_retail_/wow.exe")
    assert db.knows_executable("game64.exe")
    assert db.knows_executable("new-game.exe") is False
    assert db.knows_app("356875221078245376")
    assert db.knows_app(999) is False


def test_missing_asar_means_unknown(tmp_path):
    db = BundledDatabase(tmp_path / "missing.asar", cache_dir=tmp_path / "cache")
    assert db.knows_executable("overwatch.exe") is None
    assert db.knows_app("1") is None


VESKTOP, EQUIBOP = CLIENTS


def test_unminified_database_format(tmp_path):
    asar = tmp_path / "arrpc"
    asar.write_bytes(
        b'executables: [\n  {\n    is_launcher: false,\n    name: "overwatch.exe",\n'
        b'    os: "win32"\n  }\n],\nid: "356875221078245376",\n name: "Overwatch"'
    )
    db = BundledDatabase(asar, cache_dir=tmp_path / "cache")
    assert db.knows_executable("overwatch.exe")
    assert db.knows_app("356875221078245376")
    # second load comes from the cache
    assert BundledDatabase(asar, cache_dir=tmp_path / "cache").knows_executable("overwatch.exe")


def test_main_process_detection():
    assert is_main_process(VESKTOP, ["/opt/vesktop/vesktop"])
    assert not is_main_process(VESKTOP, ["/opt/vesktop/vesktop", "--type=gpu-process"])
    assert is_main_process(EQUIBOP, ["electron43", "/usr/lib/equibop/app.asar", "--no-sandbox"])
    assert not is_main_process(EQUIBOP, ["/opt/vesktop/vesktop"])


@pytest.mark.parametrize(
    "spec, settings, expected",
    [
        (VESKTOP, {"arRPC": True}, True),
        (VESKTOP, {}, False),
        (EQUIBOP, {"arRPC": True}, True),
        (EQUIBOP, {"arRPC": True, "arRPCDisabled": True}, False),
        (EQUIBOP, {"arRPC": False}, None),
    ],
)
def test_rich_presence_settings(spec, settings, expected):
    assert spec.rich_presence(settings) is expected


def fake_hook(pid, name="Warframe", exe="warframe.exe"):
    return ActiveProcess(name=name, executable=exe, pid=pid, ends_at=time.time() + 60, hook_path="")


def test_state_file_confirms_by_pid(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monitor = DetectionMonitor([])
    assert monitor.method is None
    assert monitor.is_detected(fake_hook(123)) is None

    (tmp_path / "arrpc-state-0").write_text(json.dumps({
        "timestamp": time.time() * 1000,
        "activities": [{"socketId": "1", "name": "Warframe", "pid": 123}],
    }))
    assert monitor.method == "arRPC state file"
    assert monitor.is_detected(fake_hook(123)) is True
    assert monitor.is_detected(fake_hook(456)) is False


def test_log_confirms_by_game_name(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-state"))
    status = ClientStatus(VESKTOP, "native", ["vesktop"], pid=os.getpid(), rich_presence=True)
    log_file, record = clients.log_paths(VESKTOP)
    record.write_text(json.dumps({"pid": os.getpid()}))
    log_file.write_text(
        "[\x1b[38;2;88;101;242marRPC\x1b[0m > process] detected game! Warframe\n"
        "[arRPC > process] detected game! ROBLOX\n"
        "[arRPC > process] lost game! ROBLOX\n"
    )
    monitor = DetectionMonitor([status])
    assert monitor.method == "client log (started by veskquest)"
    assert monitor.is_detected(fake_hook(1, "Warframe")) is True
    assert monitor.is_detected(fake_hook(1, "ROBLOX", "roblox.exe")) is False
    assert monitor.is_detected(fake_hook(1, "x.exe", "x.exe")) is None  # manual hook

    # A log from an earlier client run doesn't count.
    record.write_text(json.dumps({"pid": 1}))
    assert monitor.method is None
