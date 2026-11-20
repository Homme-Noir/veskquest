"""Process spoofer module for creating lightweight dummy game processes.

Vesktop's built-in arRPC server scans ``/proc/<pid>/cmdline`` every few
seconds and matches the first argument (argv[0]) against the executable
paths in Discord's detectable games database. A path like
``_retail_/wow.exe`` only matches when the process path *ends* with that
path. Newer arRPC builds (e.g. Equibop's arrpc-bun) read ``/proc/<pid>/exe``
instead of argv[0], so each dummy is a real copy of the Python interpreter
placed at the full relative path inside a private sandbox directory. Both
ways of reading the path then agree.

Each dummy carries its end time and game name in its own command line, so
hooks left running in the background can be found again by later runs.
"""

import ast
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

DUMMY_FLAGS = ["-I", "-S", "-c"]
DUMMY_BODY = """
import time, subprocess
time.sleep(max(0, E - time.time()))
if Q:
    subprocess.run([Q, "-a", "veskquest", "-i", "input-gaming",
                    "Quest timer finished", N + " ran for its full time."], check=False)
"""


def default_run_dir() -> Path:
    """Return a per-user sandbox directory for dummy executables."""
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and Path(runtime_dir).is_dir():
        return Path(runtime_dir) / "veskquest"
    return Path(tempfile.gettempdir()) / f"veskquest-{os.getuid()}"


def build_dummy_code(game_name: str, ends_at: int, notifier: Optional[str]) -> str:
    """Python source run by a dummy: sleep until ``ends_at``, then notify."""
    return f"E={ends_at!r}; N={game_name!r}; Q={notifier!r}{DUMMY_BODY}"


def parse_dummy_code(code: str) -> Optional[Tuple[int, str]]:
    """Recover (ends_at, game name) from a dummy's source, if it is one."""
    header = code.split("\n", 1)[0]
    try:
        values = {
            node.targets[0].id: ast.literal_eval(node.value)  # type: ignore[attr-defined]
            for node in ast.parse(header).body
            if isinstance(node, ast.Assign)
        }
    except (SyntaxError, ValueError, AttributeError, IndexError):
        return None
    if not isinstance(values.get("E"), int) or not isinstance(values.get("N"), str):
        return None
    return values["E"], values["N"]


def _read_argv(pid: int) -> List[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return raw.decode(errors="replace").split("\0")[:-1]


@dataclass
class GameExecutable:
    """An executable entry Discord uses to detect a game."""

    path: str
    arguments: str = ""

    def __str__(self) -> str:
        if self.arguments:
            return f"{self.path} {self.arguments}"
        return self.path


@dataclass
class ActiveProcess:
    """Represents a running spoofed game process."""

    name: str
    executable: str
    pid: int
    ends_at: float
    hook_path: str
    # Set for hooks started by this run; None for hooks found from earlier runs.
    process: Optional[subprocess.Popen] = None  # type: ignore[type-arg]

    @property
    def remaining_seconds(self) -> int:
        """Seconds until the dummy exits on its own."""
        return max(0, int(self.ends_at - time.time()))

    @property
    def owned(self) -> bool:
        """Whether this run started the hook."""
        return self.process is not None

    @property
    def is_running(self) -> bool:
        """Whether the dummy process is still alive."""
        if self.process is not None:
            return self.process.poll() is None
        argv = _read_argv(self.pid)
        return bool(argv) and argv[0] == self.hook_path


class ProcessSpoofer:
    """Manages spawning, tracking, and stopping spoofed game processes."""

    # Platforms whose executable entries arRPC can match on Linux.
    SUPPORTED_OS = {"win32", "linux", None}

    def __init__(self, run_dir: Optional[Path] = None, notify: bool = True) -> None:
        self.run_dir = run_dir or default_run_dir()
        self.run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.notifier = shutil.which("notify-send") if notify else None
        self.active_processes: Dict[str, ActiveProcess] = {}

    @staticmethod
    def _sanitize_executable_path(exe_name: str) -> str:
        """Normalize an executable path to a safe relative path in the sandbox.

        Directory components are kept (arRPC matches on path suffixes), but
        anything that could escape the sandbox is dropped.
        """
        name = exe_name.strip().lstrip(">").replace("\\", "/")
        parts = [p.strip() for p in name.split("/")]
        parts = [p for p in parts if p and p not in {".", ".."}]
        if not parts:
            raise ValueError("Executable name is required and must be a valid filename.")
        return "/".join(parts).lower()

    def normalize_executable(self, exe_name: str) -> str:
        """Public form of the sandbox path used for ``exe_name``."""
        return self._sanitize_executable_path(exe_name)

    def extract_executables(self, app_data: Dict[str, object]) -> List[GameExecutable]:
        """Extract usable executable entries from Discord application metadata.

        Launchers and macOS-only entries are skipped because arRPC never
        matches them on Linux.

        Args:
            app_data: Raw JSON payload of an application.

        Returns:
            List[GameExecutable]: Sanitized executable entries.
        """
        executables: List[GameExecutable] = []
        raw_list = app_data.get("executables")
        if not isinstance(raw_list, list):
            return executables

        seen = set()
        for item in raw_list:
            if not isinstance(item, dict) or item.get("is_launcher"):
                continue
            if item.get("os") not in self.SUPPORTED_OS:
                continue
            name = item.get("name")
            if not isinstance(name, str):
                continue
            try:
                path = self._sanitize_executable_path(name)
            except ValueError:
                continue
            arguments = item.get("arguments")
            entry = GameExecutable(path, arguments if isinstance(arguments, str) else "")
            if str(entry) not in seen:
                seen.add(str(entry))
                executables.append(entry)
        return executables

    def start_game(
        self,
        game_name: str,
        exe_name: str,
        duration_seconds: int = 1800,
        arguments: str = "",
    ) -> ActiveProcess:
        """Create and launch a dummy process that looks like the game.

        The dummy is a copy of the Python interpreter named after the game
        executable. It sleeps for the duration and then sends
        a desktop notification (when ``notify-send`` is available).

        Args:
            game_name (str): Label of the game.
            exe_name (str): Executable path Discord watches.
            duration_seconds (int): Runtime before dummy self-terminates.
            arguments (str): Extra command line arguments Discord expects.

        Returns:
            ActiveProcess: The spawned process tracker.
        """
        exe_name = self._sanitize_executable_path(exe_name)
        if duration_seconds <= 0:
            raise ValueError("Duration must be a positive number of seconds.")

        self.discover()
        if exe_name in self.active_processes:
            self.stop_game(exe_name)

        target_file = self.run_dir / exe_name
        target_file.parent.mkdir(parents=True, exist_ok=True)
        if target_file.is_symlink() or target_file.is_file():
            target_file.unlink()

        # A copy (not a symlink) so /proc/<pid>/exe also shows the game path.
        shutil.copy(os.path.realpath(sys.executable), target_file)
        target_file.chmod(0o700)

        ends_at = int(time.time()) + int(duration_seconds)
        code = build_dummy_code(game_name, ends_at, self.notifier)
        # Process must persist outside scope; pylint requires a suppression here
        proc = subprocess.Popen(  # pylint: disable=consider-using-with
            [str(target_file), *DUMMY_FLAGS, code, *shlex.split(arguments)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        record = ActiveProcess(
            name=game_name,
            executable=exe_name,
            pid=proc.pid,
            ends_at=ends_at,
            hook_path=str(target_file),
            process=proc,
        )
        self.active_processes[exe_name] = record
        return record

    def discover(self) -> List[ActiveProcess]:
        """Adopt hooks still running from earlier (background) runs.

        Returns:
            List[ActiveProcess]: Newly found hooks.
        """
        prefix = str(self.run_dir) + os.sep
        tracked = {rec.pid for rec in self.active_processes.values()}
        found: List[ActiveProcess] = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit() or int(entry.name) in tracked:
                continue
            argv = _read_argv(int(entry.name))
            if len(argv) < 5 or not argv[0].startswith(prefix) or argv[1:4] != DUMMY_FLAGS:
                continue
            parsed = parse_dummy_code(argv[4])
            if parsed is None:
                continue
            exe_name = argv[0][len(prefix):]
            record = ActiveProcess(
                name=parsed[1],
                executable=exe_name,
                pid=int(entry.name),
                ends_at=parsed[0],
                hook_path=argv[0],
            )
            self.active_processes[exe_name] = record
            found.append(record)
        return found

    def _remove_hook_file(self, exe_name: str) -> None:
        """Delete a hook file and any now-empty parent directories."""
        hook_file = self.run_dir / exe_name
        if hook_file.is_symlink() or hook_file.is_file():
            hook_file.unlink()
        parent = hook_file.parent
        while parent != self.run_dir and self.run_dir in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    def prune_finished(self) -> List[ActiveProcess]:
        """Forget dummy processes that already exited on their own.

        Returns:
            List[ActiveProcess]: The records that were removed.
        """
        finished = [rec for rec in self.active_processes.values() if not rec.is_running]
        for record in finished:
            self.active_processes.pop(record.executable, None)
            self._remove_hook_file(record.executable)
        return finished

    def stop_game(self, exe_name: str) -> bool:
        """Stop a running spoofed process by executable name.

        Args:
            exe_name (str): The executable name to stop.

        Returns:
            bool: True if stopped, False if not found.
        """
        try:
            exe_name = self._sanitize_executable_path(exe_name)
        except ValueError:
            return False
        record = self.active_processes.pop(exe_name, None)
        if not record:
            return False

        if record.process is not None:
            record.process.terminate()
            try:
                record.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                record.process.kill()
                record.process.wait()
        elif record.is_running:
            # Not our child: signal it and poll until it is gone.
            for sig, wait_s in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 1.0)):
                try:
                    os.kill(record.pid, sig)
                except ProcessLookupError:
                    break
                deadline = time.time() + wait_s
                while record.is_running and time.time() < deadline:
                    time.sleep(0.05)
                if not record.is_running:
                    break

        self._remove_hook_file(exe_name)
        return True

    def stop_owned(self) -> None:
        """Stop only the hooks started by this run."""
        for record in list(self.active_processes.values()):
            if record.owned:
                self.stop_game(record.executable)

    def stop_all(self) -> None:
        """Stop every spoofed process, including background ones."""
        self.discover()
        for exe_name in list(self.active_processes.keys()):
            self.stop_game(exe_name)

        self.run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        for entry in self.run_dir.iterdir():
            if entry.is_symlink() or entry.is_file():
                entry.unlink()
            elif entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)


def spawn_veskquest(*args: str) -> int:
    """Start ``python -m veskquest <args>`` detached from this process.

    Used for helpers that must outlive the menu, such as the queue runner.

    Returns:
        int: The new process's PID.
    """
    package_parent = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(package_parent), env.get("PYTHONPATH")]))
    # The helper must outlive this process; pylint requires a suppression here
    proc = subprocess.Popen(  # pylint: disable=consider-using-with
        [sys.executable, "-m", "veskquest", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    return proc.pid
