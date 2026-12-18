"""Dummy game processes ("hooks") that Discord mistakes for real games.

How detection works
-------------------
The Discord desktop app scans running processes and compares each one's
executable path with the paths in its detectable games list. A path like
``_retail_/wow.exe`` only matches when the process path *ends* with it.
So each hook is a copy of a tiny stub program (``stub/vq_stub.c``), placed
at that relative path inside a private sandbox and started there. The stub
only waits; it has no dependencies, so the same approach works on Linux and
Windows.

Hook styles
-----------
* ``copy``: the stub sits at the game's path (``games/_retail_/wow.exe``).
  This is what Windows and Linux-native game entries need.
* ``wine`` (Linux only): the stub is named ``wine64-preloader`` and its
  argv[0] holds the Windows path (``C:\\\\_retail_\\\\wow.exe``), the way a
  Windows game run through Wine/Proton looks. For clients that only match
  Windows entries on Wine processes.

Finding hooks again
-------------------
A hook's command line carries its end time, length, game name and the
computer's sleep counter at start, so any later run (or the background
queue) can find it, show the true time left, and stop it.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ..domain.executables import sanitize_executable_path
from ..errors import HookError
from ..oscompat import IS_WINDOWS, detached_kwargs, resource_dir, stub_name, suspended_seconds
from .processes import ProcessInfo, get_process, iter_processes, same_path, terminate_tree

HOOK_FLAG = "--veskquest-hook"
PROBE_FLAG = "--veskquest-probe"
GAMES_SUBDIR = "games"
STYLE_COPY, STYLE_WINE = "copy", "wine"
WINE_LOADER = "wine64-preloader"
WINE_SUFFIX = ".wine"
# How long a fresh hook must survive before it counts as started.
STARTUP_GRACE_SECONDS = 0.3
# Files younger than this are never swept: another process may be about to run them.
ORPHAN_MIN_AGE_SECONDS = 10.0


def find_stub() -> Path:
    """The hook stub shipped with veskquest for this OS.

    Raises:
        HookError: If veskquest was installed without one.
    """
    path = resource_dir() / "stub" / stub_name()
    if not path.is_file():
        raise HookError(
            f"The hook program {stub_name()} is missing from {path.parent}. "
            "Build it with stub/build.sh, or download a release of veskquest."
        )
    return path


def build_hook_args(game_name: str, ends_at: int, duration: int, notifier: Optional[str]) -> List[str]:
    """Arguments after argv[0] that the stub reads (see ``stub/vq_stub.c``)."""
    return [
        HOOK_FLAG,
        str(ends_at),
        str(duration),
        f"{suspended_seconds():.1f}",
        game_name.encode("utf-8").hex(),
        notifier or "-",
    ]


def parse_hook_args(argv: Sequence[str]) -> Optional[Tuple[int, str, float, int]]:
    """(ends_at, game name, sleep counter at start, total seconds) from a hook's command line."""
    if len(argv) < 7 or argv[1] != HOOK_FLAG:
        return None
    try:
        ends_at = int(argv[2])
        duration = int(argv[3])
        suspended_at_start = float(argv[4])
        name = bytes.fromhex(argv[5]).decode("utf-8")
    except ValueError:
        return None
    return ends_at, name, suspended_at_start, duration


def windows_argv0(exe_name: str) -> str:
    """argv[0] a Wine process would show for ``exe_name``."""
    return "C:\\" + exe_name.replace("/", "\\")


@dataclass
class Hook:
    """A running dummy game process."""

    name: str
    executable: str
    pid: int
    ends_at: float
    hook_path: str
    style: str = STYLE_COPY
    # Sleep counter when the hook started; time asleep since then is added back.
    suspended_at_start: float = 0.0
    # How long the hook was started for (0 if unknown), for progress bars.
    duration_seconds: int = 0
    # Set for hooks started by this process; None for hooks found from other runs.
    process: Optional["subprocess.Popen[bytes]"] = field(default=None, repr=False)

    @property
    def remaining_seconds(self) -> int:
        """Seconds until the hook exits on its own (time asleep doesn't count)."""
        slept = max(0.0, suspended_seconds() - self.suspended_at_start)
        return max(0, int(self.ends_at + slept - time.time()))

    @property
    def progress(self) -> float:
        """Fraction of the run done, 0 to 1 (0 when the total isn't known)."""
        if self.duration_seconds <= 0:
            return 0.0
        return min(1.0, max(0.0, 1 - self.remaining_seconds / self.duration_seconds))

    @property
    def owned(self) -> bool:
        """Whether this process started the hook (and may reap it)."""
        return self.process is not None

    @property
    def is_running(self) -> bool:
        """Whether the hook is still alive (PID reuse is ruled out by its path)."""
        if self.process is not None:
            return self.process.poll() is None
        info = get_process(self.pid)
        return info is not None and same_path(info.exe, self.hook_path)


class HookManager:
    """Starts, finds and stops hooks inside one sandbox directory."""

    def __init__(
        self,
        sandbox: Path,
        notify: bool = True,
        stub: Optional[Path] = None,
    ) -> None:
        self.sandbox = sandbox
        self.games_dir = sandbox / GAMES_SUBDIR
        # Windows has no notify-send; finished games are shown in veskquest instead.
        self.notifier = None if IS_WINDOWS or not notify else shutil.which("notify-send")
        self._stub = stub
        self.active: Dict[str, Hook] = {}
        self._probed = False

    # --- the sandbox --------------------------------------------------------

    @property
    def stub(self) -> Path:
        """The stub binary copied for each hook."""
        if self._stub is None:
            self._stub = find_stub()
        return self._stub

    def _prepare(self) -> None:
        """Create the sandbox and check a stub copy can run there (e.g. not noexec).

        Raises:
            HookError: If it can't.
        """
        try:
            self.games_dir.mkdir(parents=True, exist_ok=True)
            if not IS_WINDOWS:
                os.chmod(self.sandbox, 0o700)
        except OSError as err:
            raise HookError(f"Couldn't create the game folder {self.games_dir}: {err}") from err
        if self._probed:
            return
        self._remove_legacy_files()
        probe = self.sandbox / (".stub-probe.exe" if IS_WINDOWS else ".stub-probe")
        try:
            self._copy_stub(probe)
        except OSError as err:
            raise HookError(f"Couldn't copy the hook program into {self.sandbox}: {err}") from err
        try:
            result = subprocess.run(
                [str(probe), PROBE_FLAG],
                capture_output=True,
                timeout=10,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0,
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            raise HookError(f"veskquest can't run programs in {self.sandbox}: {err}") from err
        finally:
            try:
                probe.unlink()
            except OSError:
                pass
        if result.returncode != 0:
            raise HookError(
                f"The hook program failed its self-test in {self.sandbox} "
                f"(exit code {result.returncode})."
            )
        self._probed = True

    def _remove_legacy_files(self) -> None:
        """Remove what veskquest 1.x left in the sandbox (a Python stdlib link and a probe folder)."""
        for leftover in (self.sandbox / ".probe", *self.sandbox.glob("lib*")):
            try:
                if leftover.is_symlink() or leftover.is_file():
                    leftover.unlink()
                elif leftover.is_dir():
                    for link in leftover.iterdir():  # lib/python3.x -> the real stdlib: unlink only
                        if link.is_symlink() or link.is_file():
                            link.unlink()
                    leftover.rmdir()
            except OSError:
                continue

    def _copy_stub(self, destination: Path) -> None:
        if destination.is_symlink() or destination.is_file():
            destination.unlink()
        shutil.copyfile(self.stub, destination)
        if not IS_WINDOWS:
            destination.chmod(stat.S_IRWXU)

    @staticmethod
    def _contained(root: Path, path: Path) -> bool:
        """Whether ``path``'s directory really is inside ``root`` (symlinks resolved)."""
        real_root, real_parent = root.resolve(), path.parent.resolve()
        return real_parent == real_root or real_root in real_parent.parents

    def _hook_file(self, exe_name: str, style: str = STYLE_COPY) -> Path:
        """Sandbox path of the hook binary for a sanitized executable, refusing any escape."""
        if style == STYLE_WINE:
            path = self.games_dir / (exe_name + WINE_SUFFIX) / WINE_LOADER
        else:
            path = self.games_dir / exe_name
        if not self._contained(self.games_dir, path):
            raise HookError(f"Refusing to place a hook outside the sandbox: {exe_name}")
        return path

    # --- starting -----------------------------------------------------------

    def start(
        self,
        game_name: str,
        exe_name: str,
        duration_seconds: int = 1800,
        arguments: str = "",
        style: str = STYLE_COPY,
    ) -> Hook:
        """Start a hook that looks like ``exe_name`` for ``duration_seconds``.

        Raises:
            ValueError: For an empty executable name, a bad duration or an unknown style.
            HookError: If the hook couldn't be created or exited at once.
        """
        exe_name = sanitize_executable_path(exe_name)
        if style not in (STYLE_COPY, STYLE_WINE) or (style == STYLE_WINE and IS_WINDOWS):
            raise ValueError(f"Unsupported hook style here: {style!r}")
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
            raise ValueError("Duration must be a whole number of seconds.")
        if duration_seconds <= 0:
            raise ValueError("Duration must be a positive number of seconds.")
        try:
            extra_args = shlex.split(arguments, posix=not IS_WINDOWS)
        except ValueError as err:
            raise HookError(f"Can't parse the game's arguments {arguments!r}: {err}") from err

        self._prepare()
        self.discover()
        if exe_name in self.active:
            self.stop(exe_name)

        target_file = self._hook_file(exe_name, style)
        try:
            target_file.parent.mkdir(parents=True, exist_ok=True)
            self._copy_stub(target_file)
        except OSError as err:
            raise HookError(f"Couldn't create the hook file {target_file}: {err}") from err

        ends_at = int(time.time()) + duration_seconds + 1
        argv0 = windows_argv0(exe_name) if style == STYLE_WINE else str(target_file)
        hook_args = build_hook_args(game_name, ends_at, duration_seconds, self.notifier)
        try:
            # The hook must outlive this call; pylint wants a `with` otherwise.
            proc = subprocess.Popen(  # pylint: disable=consider-using-with
                [argv0, *hook_args, *extra_args],
                executable=str(target_file),
                cwd=str(self.sandbox),
                **detached_kwargs(),
            )
        except OSError as err:
            self._remove_hook_file(exe_name)
            raise HookError(f"Couldn't start the hook {target_file}: {err}") from err

        hook = Hook(
            game_name,
            exe_name,
            proc.pid,
            ends_at,
            str(target_file),
            style=style,
            suspended_at_start=float(hook_args[3]),
            duration_seconds=duration_seconds,
            process=proc,
        )
        self._check_started(hook)
        self.active[exe_name] = hook
        return hook

    def _check_started(self, hook: Hook) -> None:
        """Fail loudly if the hook died right away instead of reporting success."""
        deadline = time.time() + STARTUP_GRACE_SECONDS
        while time.time() < deadline:
            if not hook.is_running:
                code = hook.process.returncode if hook.process else None
                self._remove_hook_file(hook.executable)
                raise HookError(f"The hook for {hook.executable} exited at once (code {code}).")
            time.sleep(0.05)

    # --- finding ------------------------------------------------------------

    def _relative(self, path: Optional[str]) -> Optional[str]:
        """``path`` relative to the games folder, with "/" separators, if inside it."""
        if not path:
            return None
        for root in (str(self.games_dir), os.path.realpath(self.games_dir)):
            prefix = root + os.sep
            if os.path.normcase(path).startswith(os.path.normcase(prefix)):
                return path[len(prefix) :].replace(os.sep, "/")
        return None

    def _parse_process(self, info: ProcessInfo) -> Optional[Hook]:
        """A Hook for ``info`` if it is one of this sandbox's hooks."""
        parsed = parse_hook_args(info.argv)
        if parsed is None:
            return None
        relative = self._relative(info.exe)
        if relative is None:
            return None
        style = STYLE_COPY
        folder, _, binary = relative.rpartition("/")
        if binary == WINE_LOADER and folder.endswith(WINE_SUFFIX):
            relative, style = folder[: -len(WINE_SUFFIX)], STYLE_WINE
        ends_at, name, suspended_at_start, duration = parsed
        return Hook(
            name,
            relative.lower(),
            info.pid,
            ends_at,
            info.exe or "",
            style=style,
            suspended_at_start=suspended_at_start,
            duration_seconds=duration,
        )

    def discover(self) -> List[Hook]:
        """Adopt hooks still running from other runs.

        Returns:
            List[Hook]: Hooks that weren't known before this call.
        """
        tracked = {hook.pid for hook in self.active.values()}
        found: List[Hook] = []
        for info in iter_processes():
            if info.pid in tracked:
                continue
            hook = self._parse_process(info)
            if hook is not None and hook.executable not in self.active:
                self.active[hook.executable] = hook
                found.append(hook)
        return found

    def find(self, exe_name: str) -> Optional[Hook]:
        """The running hook for ``exe_name``, if any."""
        try:
            return self.active.get(sanitize_executable_path(exe_name))
        except ValueError:
            return None

    # --- stopping and cleaning up -----------------------------------------

    def _remove_hook_file(self, exe_name: str) -> None:
        """Delete a hook's file(s) and any folders they leave empty."""
        for path in (self.games_dir / (exe_name + WINE_SUFFIX) / WINE_LOADER, self.games_dir / exe_name):
            if not self._contained(self.games_dir, path):
                continue
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink()
            except OSError:
                continue  # Windows: still in use; the orphan sweep retries later
            parent = path.parent
            while parent != self.games_dir and self.games_dir in parent.parents:
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent

    def prune_finished(self) -> List[Hook]:
        """Forget hooks that exited on their own and clean up after them.

        Returns:
            List[Hook]: The hooks that were removed.
        """
        finished = [hook for hook in self.active.values() if not hook.is_running]
        for hook in finished:
            self.active.pop(hook.executable, None)
            self._remove_hook_file(hook.executable)
        self.sweep_orphans()
        return finished

    def sweep_orphans(self) -> int:
        """Delete hook files whose process is gone (e.g. killed while no one watched).

        Returns:
            int: Number of files removed.
        """
        if not self.games_dir.is_dir():
            return 0
        in_use = {os.path.normcase(hook.hook_path) for hook in self.active.values()}
        in_use.update(os.path.normcase(info.exe) for info in iter_processes() if info.exe)
        removed = 0
        now = time.time()
        for path in sorted(self.games_dir.rglob("*"), reverse=True):
            try:
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()  # only succeeds once empty
                elif (
                    os.path.normcase(str(path)) not in in_use
                    and now - path.lstat().st_mtime > ORPHAN_MIN_AGE_SECONDS
                ):
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed

    def stop(self, exe_name: str) -> bool:
        """Stop the hook for ``exe_name``.

        Returns:
            bool: True if a hook was found (and is now stopped).
        """
        try:
            exe_name = sanitize_executable_path(exe_name)
        except ValueError:
            return False
        hook = self.active.pop(exe_name, None)
        if hook is None:
            return False
        if hook.process is not None:
            hook.process.terminate()
            try:
                hook.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                hook.process.kill()
                hook.process.wait()
        elif hook.is_running:
            terminate_tree(hook.pid)
        self._remove_hook_file(exe_name)
        return True

    def stop_owned(self) -> None:
        """Stop only the hooks this process started."""
        for hook in list(self.active.values()):
            if hook.owned:
                self.stop(hook.executable)

    def release_owned(self) -> int:
        """Let this process's hooks keep running after it exits.

        Returns:
            int: Number of hooks released.
        """
        owned = [exe for exe, hook in self.active.items() if hook.owned]
        for exe in owned:
            del self.active[exe]
        return len(owned)

    def stop_all(self) -> int:
        """Stop every hook in the sandbox, including other runs' ones.

        Returns:
            int: Number of hooks stopped.
        """
        self.discover()
        stopped = sum(self.stop(exe) for exe in list(self.active))
        if self.games_dir.is_dir():
            shutil.rmtree(self.games_dir, ignore_errors=True)
        return stopped


def self_command(*args: str) -> List[str]:
    """Command line that runs veskquest itself (the executable, or ``python -m veskquest``)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, "-m", "veskquest", *args]


def self_env() -> Dict[str, str]:
    """Environment for a veskquest helper process that must outlive this one."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        # A single-file executable's children otherwise reuse its unpacked temp
        # folder, which is deleted when this process exits (PyInstaller >= 6.9).
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        package_parent = Path(__file__).resolve().parents[2]
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(package_parent), env.get("PYTHONPATH")]))
    return env


def spawn_self(*args: str) -> int:
    """Start veskquest with ``args`` detached from this process.

    Used for helpers that must outlive the menu, such as the queue runner.

    Returns:
        int: The new process's PID.
    """
    # The helper must outlive this process, so no `with` block.
    command, env = self_command(*args), self_env()
    proc = subprocess.Popen(command, env=env, **detached_kwargs())  # pylint: disable=consider-using-with
    return proc.pid
