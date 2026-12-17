"""Dummy game processes ("hooks") that arRPC mistakes for real games.

How detection works
-------------------
Vesktop's arRPC scans ``/proc/<pid>/cmdline`` every few seconds and
matches argv[0] against the executable paths in Discord's games list; a
path like ``_retail_/wow.exe`` only matches when the process path *ends*
with it. Equibop's ``arrpc-bun`` reads ``/proc/<pid>/exe`` instead. So each
hook is a real *copy* of the Python interpreter placed at that relative
path inside a private sandbox, and both ways of reading the path agree.

Why the runtime link exists
---------------------------
A copied interpreter finds its standard library by searching the
directories above its own location, then falling back to the prefix it
was built with. Relocatable builds (uv, conda, python-build-standalone,
some pyenv setups) were built under a prefix that doesn't exist on this
machine, so a bare copy dies at once with "No module named 'encodings'".
The sandbox therefore holds ``lib/pythonX.Y`` -> the real stdlib, which
the search finds first. Game files live under ``games/`` so a game path
can never land inside that link.

Two hook styles
---------------
* ``copy``: the interpreter copy sits at the game's path, as above. Used for
  Linux games and for clients running arRPC (Equibop, Vesktop before 1.7).
* ``wine``: Vesktop 1.7 replaced arRPC with a native detector that matches
  Windows (``win32``) entries only for processes that look like Wine: the
  binary must be named ``wine64-preloader`` and argv[0] holds the Windows
  path (``C:\\_retail_\\wow.exe``). Such hooks live at
  ``games/<path>.wine/wine64-preloader``.

Finding hooks again
-------------------
Each hook carries its end time and game name in its own command line, so
background hooks (and the queue's) can be rediscovered by any later run.
Hooks are recognized by their real binary (``/proc/<pid>/exe``), which
works for both styles.
"""

from __future__ import annotations

import ast
import math
import os
import shlex
import shutil
import signal
import subprocess
import sys
import sysconfig
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ..domain.executables import sanitize_executable_path
from ..errors import HookError
from .procfs import iter_pids, read_argv, read_exe

DUMMY_FLAGS = ["-I", "-S", "-c"]
# Wine-style hooks have a Windows path as argv[0], so Python can't find itself
# from it; they get PYTHONHOME instead, which -I would ignore. -s skips user
# site-packages, and the cleaned environment plus cwd keep imports predictable.
WINE_FLAGS = ["-S", "-s", "-c"]
DUMMY_BODY = """
import time, subprocess
time.sleep(max(0, E - time.time()))
if Q:
    subprocess.run([Q, "-a", "veskquest", "-i", "input-gaming",
                    "Quest timer finished", N + " ran for its full time."], check=False)
"""
GAMES_SUBDIR = "games"
STYLE_COPY, STYLE_WINE = "copy", "wine"
WINE_LOADER = "wine64-preloader"
WINE_SUFFIX = ".wine"
# How long a fresh hook must survive before it counts as started.
STARTUP_GRACE_SECONDS = 0.3
# Files younger than this are never swept: another process may be about to run them.
ORPHAN_MIN_AGE_SECONDS = 10.0


def build_dummy_code(game_name: str, ends_at: int, notifier: Optional[str]) -> str:
    """Python source run by a hook: sleep until ``ends_at``, then notify."""
    return f"E={ends_at!r}; N={game_name!r}; Q={notifier!r}{DUMMY_BODY}"


def parse_dummy_code(code: str) -> Optional[Tuple[int, str]]:
    """Recover (ends_at, game name) from a hook's source, if it is one."""
    header = code.split("\n", 1)[0]
    try:
        values = {
            node.targets[0].id: ast.literal_eval(node.value)  # type: ignore[attr-defined]
            for node in ast.parse(header).body
            if isinstance(node, ast.Assign)
        }
    except (SyntaxError, ValueError, AttributeError, IndexError):
        return None
    ends_at, name = values.get("E"), values.get("N")
    if isinstance(ends_at, bool) or not isinstance(ends_at, int) or not isinstance(name, str):
        return None
    return ends_at, name


@dataclass
class Hook:
    """A running dummy game process."""

    name: str
    executable: str
    pid: int
    ends_at: float
    hook_path: str
    style: str = STYLE_COPY
    # Set for hooks started by this process; None for hooks found from other runs.
    process: Optional["subprocess.Popen[bytes]"] = field(default=None, repr=False)

    @property
    def remaining_seconds(self) -> int:
        """Seconds until the hook exits on its own."""
        return max(0, int(self.ends_at - time.time()))

    @property
    def owned(self) -> bool:
        """Whether this process started the hook (and may reap it)."""
        return self.process is not None

    @property
    def is_running(self) -> bool:
        """Whether the hook is still alive (PID reuse is ruled out by its path)."""
        if self.process is not None:
            return self.process.poll() is None
        exe = read_exe(self.pid)
        if exe is not None:
            return exe in {self.hook_path, os.path.realpath(self.hook_path)}
        argv = read_argv(self.pid)
        return bool(argv) and argv[0] == self.hook_path


def windows_argv0(exe_name: str) -> str:
    """argv[0] a Wine process would show for ``exe_name``."""
    return "C:\\" + exe_name.replace("/", "\\")


def _stdlib_dir() -> Path:
    """Directory of the running interpreter's standard library."""
    return Path(sysconfig.get_paths()["stdlib"])


class HookManager:
    """Starts, finds and stops hooks inside one sandbox directory."""

    def __init__(
        self,
        sandbox: Path,
        notify: bool = True,
        interpreter: Optional[str] = None,
    ) -> None:
        self.sandbox = sandbox
        self.games_dir = sandbox / GAMES_SUBDIR
        self.notifier = shutil.which("notify-send") if notify else None
        self.interpreter = interpreter or os.path.realpath(sys.executable)
        self.active: Dict[str, Hook] = {}
        self._runtime_ready = False

    # --- the sandbox runtime ------------------------------------------------

    def _runtime_link(self) -> Path:
        libdir = getattr(sys, "platlibdir", "lib")
        return self.sandbox / libdir / f"python{sys.version_info[0]}.{sys.version_info[1]}"

    def _ensure_runtime(self) -> None:
        """Create the sandbox and the stdlib link, and check a copy can run.

        Raises:
            HookError: If a copied interpreter can't start here.
        """
        self.sandbox.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.games_dir.mkdir(exist_ok=True, mode=0o700)
        link = self._runtime_link()
        target = _stdlib_dir()
        if not (link.is_symlink() and Path(os.readlink(link)) == target):
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.is_file():
                link.unlink()
            link.symlink_to(target, target_is_directory=True)
        if self._runtime_ready:
            return
        probe = self.sandbox / ".probe" / "probe"
        probe.parent.mkdir(exist_ok=True)
        self._copy_interpreter(probe)
        try:
            for argv0, flags, env in (
                (str(probe), DUMMY_FLAGS, None),
                (windows_argv0("veskquest-probe.exe"), WINE_FLAGS, self._wine_env()),
            ):
                result = subprocess.run(
                    [argv0, *flags, "import subprocess, time"],
                    executable=str(probe),
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                    env=env,
                    cwd=str(self.sandbox),
                )
                if result.returncode != 0:
                    break
        except (OSError, subprocess.TimeoutExpired) as err:
            raise HookError(f"A copy of Python can't run in {self.sandbox}: {err}") from err
        finally:
            try:
                probe.unlink()
            except OSError:
                pass
        if result.returncode != 0:
            last_line = (result.stderr.strip().splitlines() or ["unknown error"])[-1]
            raise HookError(
                f"A copy of Python ({self.interpreter}) can't start inside the sandbox: "
                f"{last_line}. Recreate the virtualenv with your system Python "
                "(rm -rf .venv && ./run.sh)."
            )
        self._runtime_ready = True

    def _wine_env(self) -> Dict[str, str]:
        """Environment for wine-style hooks: no inherited PYTHON* settings, home = sandbox."""
        env = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
        env["PYTHONHOME"] = str(self.sandbox)
        return env

    def _copy_interpreter(self, destination: Path) -> None:
        if destination.is_symlink() or destination.is_file():
            destination.unlink()
        # A copy (not a symlink) so /proc/<pid>/exe also shows the game path.
        shutil.copy(self.interpreter, destination)
        destination.chmod(0o700)

    @staticmethod
    def _contained(root: Path, path: Path) -> bool:
        """Whether ``path``'s directory really is inside ``root`` (symlinks resolved)."""
        real_root, real_parent = root.resolve(), path.parent.resolve()
        return real_parent == real_root or real_root in real_parent.parents

    def _reserved(self, exe_name: str) -> bool:
        """Names that would collide with the sandbox's own files in the legacy layout."""
        top = exe_name.split("/", 1)[0]
        return top in {GAMES_SUBDIR, ".probe", self._runtime_link().relative_to(self.sandbox).parts[0]}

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
            ValueError: For an empty executable name, a non-positive duration
                or an unknown style.
            HookError: If the hook couldn't be created or exited at once.
        """
        exe_name = sanitize_executable_path(exe_name)
        if style not in (STYLE_COPY, STYLE_WINE):
            raise ValueError(f"Unknown hook style: {style!r}")
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
            raise ValueError("Duration must be a whole number of seconds.")
        if duration_seconds <= 0:
            raise ValueError("Duration must be a positive number of seconds.")
        try:
            extra_args = shlex.split(arguments)
        except ValueError as err:
            raise HookError(f"Can't parse the game's arguments {arguments!r}: {err}") from err

        self._ensure_runtime()
        self.discover()
        if exe_name in self.active:
            self.stop(exe_name)

        target_file = self._hook_file(exe_name, style)
        try:
            target_file.parent.mkdir(parents=True, exist_ok=True)
            self._copy_interpreter(target_file)
        except OSError as err:
            raise HookError(f"Couldn't create the hook file {target_file}: {err}") from err

        # Rounded up, so a hook never runs for less than it was asked to.
        ends_at = math.ceil(time.time()) + duration_seconds
        code = build_dummy_code(game_name, ends_at, self.notifier)
        try:
            # The hook must outlive this call; pylint wants a `with` otherwise.
            wine = style == STYLE_WINE
            argv0 = windows_argv0(exe_name) if wine else str(target_file)
            proc = subprocess.Popen(  # pylint: disable=consider-using-with
                [argv0, *(WINE_FLAGS if wine else DUMMY_FLAGS), code, *extra_args],
                executable=str(target_file),
                env=self._wine_env() if wine else None,
                cwd=str(self.sandbox),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as err:
            self._remove_hook_file(exe_name)
            raise HookError(f"Couldn't start the hook {target_file}: {err}") from err

        hook = Hook(game_name, exe_name, proc.pid, ends_at, str(target_file), style=style, process=proc)
        self._check_started(hook)
        self.active[exe_name] = hook
        return hook

    def _check_started(self, hook: Hook) -> None:
        """Fail loudly if the hook died right away instead of reporting success."""
        deadline = time.time() + STARTUP_GRACE_SECONDS
        while time.time() < deadline:
            if not hook.is_running and time.time() < hook.ends_at:
                code = hook.process.returncode if hook.process else None
                self._remove_hook_file(hook.executable)
                raise HookError(f"The hook for {hook.executable} exited at once (code {code}).")
            time.sleep(0.05)

    # --- finding ------------------------------------------------------------

    def _parse_hook_argv(self, pid: int, argv: Sequence[str]) -> Optional[Hook]:
        """A Hook for ``argv`` if it is one of this sandbox's hooks."""
        if len(argv) < 5 or list(argv[1:4]) not in (DUMMY_FLAGS, WINE_FLAGS):
            return None
        parsed = parse_dummy_code(argv[4])
        if parsed is None:
            return None
        located = self._locate(pid, argv[0])
        if located is None:
            return None
        exe_name, hook_path, style = located
        return Hook(parsed[1], exe_name, pid, parsed[0], hook_path, style=style)

    def _locate(self, pid: int, argv0: str) -> Optional[Tuple[str, str, str]]:
        """(executable name, hook binary, style) of a process if it runs from this sandbox."""
        exe = read_exe(pid)
        games_prefixes = {str(self.games_dir) + os.sep, str(self.games_dir.resolve()) + os.sep}
        if exe and Path(exe).name == WINE_LOADER and Path(exe).parent.name.endswith(WINE_SUFFIX):
            for prefix in games_prefixes:
                if exe.startswith(prefix):
                    folder = str(Path(exe).parent)[len(prefix) :]
                    return folder[: -len(WINE_SUFFIX)], exe, STYLE_WINE
        for root in (self.games_dir, self.sandbox):  # sandbox: hooks from veskquest <= 1.0
            prefix = str(root) + os.sep
            if argv0.startswith(prefix):
                exe_name = argv0[len(prefix) :]
                if root == self.sandbox and self._reserved(exe_name):
                    return None
                return exe_name, argv0, STYLE_COPY
        return None

    def discover(self) -> List[Hook]:
        """Adopt hooks still running from other runs.

        Returns:
            List[Hook]: Hooks that weren't known before this call.
        """
        tracked = {hook.pid for hook in self.active.values()}
        found: List[Hook] = []
        for pid in iter_pids():
            if pid in tracked:
                continue
            hook = self._parse_hook_argv(pid, read_argv(pid))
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
        """Delete a hook file and any parent directories it leaves empty."""
        candidates = [
            (self.games_dir, self.games_dir / (exe_name + WINE_SUFFIX) / WINE_LOADER),
            (self.games_dir, self.games_dir / exe_name),
        ]
        if not self._reserved(exe_name):
            candidates.append((self.sandbox, self.sandbox / exe_name))  # veskquest <= 1.0
        for root, hook_file in candidates:
            if not self._contained(root, hook_file):
                continue
            if hook_file.is_symlink() or hook_file.is_file():
                hook_file.unlink()
                self._prune_empty_dirs(root, hook_file.parent)

    @staticmethod
    def _prune_empty_dirs(root: Path, start: Path) -> None:
        """Remove ``start`` and its parents up to ``root`` while they are empty."""
        parent = start
        while parent != root and root in parent.parents:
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
        in_use = {hook.hook_path for hook in self.active.values()}
        for pid in iter_pids():
            argv, exe = read_argv(pid), read_exe(pid)
            if argv:
                in_use.add(argv[0])
            if exe:
                in_use.add(exe)
        removed = 0
        now = time.time()
        for path in sorted(self.games_dir.rglob("*"), reverse=True):
            try:
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()  # only succeeds once empty
                elif str(path) not in in_use and now - path.lstat().st_mtime > ORPHAN_MIN_AGE_SECONDS:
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
        else:
            self._signal_until_gone(hook)
        self._remove_hook_file(exe_name)
        return True

    @staticmethod
    def _signal_until_gone(hook: Hook) -> None:
        """Stop a hook this process didn't start: SIGTERM, then SIGKILL."""
        for sig, wait_seconds in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 1.0)):
            if not hook.is_running:
                return
            try:
                os.kill(hook.pid, sig)
            except (ProcessLookupError, PermissionError):
                return
            deadline = time.time() + wait_seconds
            while hook.is_running and time.time() < deadline:
                time.sleep(0.05)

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
        # Hooks from veskquest <= 1.0 lived directly in the sandbox.
        if self.sandbox.is_dir():
            for entry in self.sandbox.iterdir():
                if self._reserved(entry.name):
                    continue
                if entry.is_symlink() or entry.is_file():
                    entry.unlink()
                elif entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
        return stopped


def spawn_self(*args: str) -> int:
    """Start ``python -m veskquest <args>`` detached from this process.

    Used for helpers that must outlive the menu, such as the queue runner.

    Returns:
        int: The new process's PID.
    """
    package_parent = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(package_parent), env.get("PYTHONPATH")]))
    # The helper must outlive this process; pylint wants a `with` otherwise.
    proc = subprocess.Popen(  # pylint: disable=consider-using-with
        [sys.executable, "-m", "veskquest", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    return proc.pid
