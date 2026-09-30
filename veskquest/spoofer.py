"""Process spoofer module for creating lightweight dummy game processes."""

import os
import shutil
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List


@dataclass
class ActiveProcess:
    """Represents a running spoofed game process."""

    name: str
    executable: str
    pid: int
    process: subprocess.Popen  # type: ignore[type-arg]


class ProcessSpoofer:
    """Manages spawning, tracking, and stopping spoofed game processes."""

    def __init__(self, run_dir: Path = Path("/tmp/veskquest_sandbox")) -> None:
        self.run_dir = run_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.active_processes: Dict[str, ActiveProcess] = {}

    def extract_executables(self, app_data: Dict[str, object]) -> List[str]:
        """Extract valid executable names from Discord application metadata.

        Args:
            app_data: Raw JSON payload of an application.

        Returns:
            List[str]: Sanitized binary names.
        """
        executables: List[str] = []
        raw_list = app_data.get("executables")
        if not isinstance(raw_list, list):
            return executables

        for item in raw_list:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if isinstance(name, str):
                base_name = Path(name).name
                if base_name and base_name not in executables:
                    executables.append(base_name)
        return executables

    def start_game(
        self,
        game_name: str,
        exe_name: str,
        duration_seconds: int = 1800,
    ) -> ActiveProcess:
        """Create and launch a dummy executable linked to sleep.

        Args:
            game_name (str): Label of the game.
            exe_name (str): Executable name Discord watches.
            duration_seconds (int): Runtime before dummy self-terminates.

        Returns:
            ActiveProcess: The spawned process tracker.
        """
        sleep_bin = shutil.which("sleep")
        if not sleep_bin:
            raise FileNotFoundError("System binary 'sleep' was not found in PATH.")

        target_file = self.run_dir / exe_name

        if target_file.is_symlink() or target_file.is_file():
            target_file.unlink()

        os.symlink(sleep_bin, target_file)

        # Process must persist outside scope; pylint requires a suppression here
        proc = subprocess.Popen(  # pylint: disable=consider-using-with
            [str(target_file), str(duration_seconds)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        record = ActiveProcess(
            name=game_name,
            executable=exe_name,
            pid=proc.pid,
            process=proc,
        )
        self.active_processes[exe_name] = record
        return record

    def stop_game(self, exe_name: str) -> bool:
        """Stop a running spoofed process by executable name.

        Args:
            exe_name (str): The executable name to stop.

        Returns:
            bool: True if stopped, False if not found.
        """
        record = self.active_processes.get(exe_name)
        if not record:
            return False

        try:
            os.kill(record.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

        self.active_processes.pop(exe_name, None)
        symlink_path = self.run_dir / exe_name
        if symlink_path.is_symlink():
            symlink_path.unlink()
        return True

    def stop_all(self) -> None:
        """Stop all running spoofed processes and clean sandbox."""
        for exe_name in list(self.active_processes.keys()):
            self.stop_game(exe_name)

        if self.run_dir.exists():
            shutil.rmtree(self.run_dir, ignore_errors=True)