"""Finding the Discord app, warning about browser-based clients, and OS differences."""

# pylint: disable=missing-function-docstring

from veskquest import oscompat
from veskquest.infra import clients
from veskquest.infra.clients import CLIENTS, ClientStatus
from veskquest.infra.hooks import STYLE_COPY
from veskquest.infra.processes import ProcessInfo
from veskquest.paths import AppPaths
from veskquest.services import client_context
from veskquest.services.client_context import ClientContext
from veskquest.services.games import GameFinder

DISCORD = CLIENTS[0]


def fake_processes(monkeypatch, *procs):
    monkeypatch.setattr(clients, "iter_processes", lambda: iter(procs))


def test_main_discord_process_is_found_and_helpers_are_ignored(monkeypatch):
    fake_processes(
        monkeypatch,
        ProcessInfo(200, ["/opt/discord/Discord", "--type=renderer"], "/opt/discord/Discord", "Discord"),
        ProcessInfo(100, ["/opt/discord/Discord"], "/opt/discord/Discord", "Discord"),
        ProcessInfo(300, ["C:\\Users\\x\\AppData\\Local\\Discord\\app-1\\Discord.exe"], None, "Discord.exe"),
    )
    assert clients.find_main_pid(DISCORD) == 100
    assert clients.find_main_pid(CLIENTS[1]) is None  # PTB isn't running


def test_browser_based_clients_are_flagged(monkeypatch):
    fake_processes(
        monkeypatch,
        ProcessInfo(1, ["/opt/vesktop/vesktop"], "/opt/vesktop/vesktop", "vesktop"),
        ProcessInfo(
            2, ["electron43", "/usr/lib/equibop/app.asar"], "/usr/lib/electron43/electron", "electron"
        ),
        ProcessInfo(3, ["/opt/discord/Discord"], "/opt/discord/Discord", "Discord"),
    )
    assert clients.running_unsupported_clients() == ["Equibop", "Vesktop"]


def test_ready_needs_a_native_running_app():
    assert ClientStatus(DISCORD, "native", ["discord"], pid=1).ready
    assert not ClientStatus(DISCORD, "native", ["discord"], pid=None).ready
    flatpak = ClientStatus(DISCORD, "flatpak", ["flatpak"], pid=1)
    assert not flatpak.ready and any("Flatpak" in issue for issue in flatpak.problems())
    assert ClientStatus(DISCORD, None, None, None).problems() == ["Discord is not installed."]


def test_windows_install_is_found_through_update_exe(monkeypatch, tmp_path):
    (tmp_path / "Discord").mkdir()
    (tmp_path / "Discord" / "Update.exe").write_bytes(b"")
    monkeypatch.setattr(clients, "IS_WINDOWS", True)
    monkeypatch.setattr(clients, "local_app_data", lambda: tmp_path)
    kind, command = clients.find_install(DISCORD)
    assert kind == "native" and command == [
        str(tmp_path / "Discord" / "Update.exe"),
        "--processStart",
        "Discord.exe",
    ]
    assert clients.find_install(CLIENTS[2]) == (None, None)


def test_hook_style_depends_on_os(monkeypatch, paths: AppPaths):
    context = ClientContext(paths)
    monkeypatch.setattr(client_context, "IS_LINUX", True)
    assert context.hook_style("game.exe") == STYLE_COPY
    assert context.hook_style("bin/game", "linux") == STYLE_COPY
    monkeypatch.setattr(client_context, "IS_LINUX", False)
    assert context.hook_style("game.exe") == STYLE_COPY


def test_windows_only_offers_windows_executables(monkeypatch):
    app = {"executables": [{"name": "game", "os": "linux"}, {"name": "game.exe", "os": "win32"}]}
    monkeypatch.setattr("veskquest.services.games.IS_WINDOWS", True)
    assert [e.path for e in GameFinder.ranked_executables(app)] == ["game.exe"]
    monkeypatch.setattr("veskquest.services.games.IS_WINDOWS", False)
    assert [e.path for e in GameFinder.ranked_executables(app)] == ["game.exe", "game"]


def test_windows_paths(monkeypatch):
    monkeypatch.setattr("veskquest.paths.IS_WINDOWS", True)
    found = AppPaths.from_env({"LOCALAPPDATA": "/L", "APPDATA": "/R"})
    assert str(found.hook_sandbox).replace("\\", "/") == "/L/veskquest/run"
    assert str(found.config_dir).replace("\\", "/") == "/R/veskquest"


def test_stub_name_matches_os(monkeypatch):
    monkeypatch.setattr(oscompat, "IS_WINDOWS", True)
    monkeypatch.setattr(oscompat, "machine", lambda: "x86_64")
    assert oscompat.stub_name() == "vq-stub-windows-x86_64.exe"
    monkeypatch.setattr(oscompat, "IS_WINDOWS", False)
    assert oscompat.stub_name() == "vq-stub-linux-x86_64"


def test_detached_kwargs_per_os(monkeypatch):
    monkeypatch.setattr(oscompat, "IS_WINDOWS", False)
    assert oscompat.detached_kwargs()["start_new_session"] is True
    monkeypatch.setattr(oscompat, "IS_WINDOWS", True)
    assert "creationflags" in oscompat.detached_kwargs()


def test_suspended_seconds_is_never_negative():
    assert oscompat.suspended_seconds() >= 0


def test_launcher_named_executables_go_last(monkeypatch):
    # Marvel Rivals lists its launcher first without is_launcher; Discord ignores it.
    app = {
        "executables": [
            {"name": "marvelrivals/marvelrivals_launcher.exe", "os": "win32", "is_launcher": False},
            {"name": "win64/marvel-win64-shipping.exe", "os": "win32", "is_launcher": False},
            {"name": "marvel", "os": "linux"},
        ]
    }
    monkeypatch.setattr("veskquest.services.games.IS_WINDOWS", False)
    assert [e.path for e in GameFinder.ranked_executables(app)] == [
        "win64/marvel-win64-shipping.exe",
        "marvel",
        "marvelrivals/marvelrivals_launcher.exe",
    ]
    only = {"executables": [{"name": "Launcher.exe", "os": "win32"}]}
    assert [e.path for e in GameFinder.ranked_executables(only)] == ["launcher.exe"]
