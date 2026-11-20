"""Every file and directory veskquest uses, in one place.

Locations follow the XDG base directory spec:

* runtime (``$XDG_RUNTIME_DIR``, else ``/tmp/veskquest-<uid>``): the hook
  sandbox, the queue file and client logs. Cleared at logout, which is
  right for state tied to running processes.
* cache (``$XDG_CACHE_HOME/veskquest``): Discord's games list and parsed
  copies of each client's bundled list.
* config (``$XDG_CONFIG_HOME/veskquest``): history and settings.

Passing an ``AppPaths`` around (instead of each module reading the
environment) keeps tests isolated and makes the layout easy to change.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional


@dataclass(frozen=True)
class AppPaths:
    """Resolved locations for one user."""

    runtime_root: Path
    cache_dir: Path
    config_dir: Path

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "AppPaths":
        """Build the paths from XDG environment variables (``os.environ`` by default)."""
        env = os.environ if env is None else env
        home = Path(env.get("HOME") or Path.home())
        runtime = env.get("XDG_RUNTIME_DIR")
        if runtime and Path(runtime).is_dir():
            runtime_root = Path(runtime)
            sandbox_name = "veskquest"
        else:
            runtime_root = Path(tempfile.gettempdir())
            sandbox_name = f"veskquest-{os.getuid()}"
        cache = Path(env.get("XDG_CACHE_HOME") or home / ".cache")
        config = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        return cls(
            runtime_root=runtime_root / sandbox_name,
            cache_dir=cache / "veskquest",
            config_dir=config / "veskquest",
        )

    # --- runtime -------------------------------------------------------------

    @property
    def hook_sandbox(self) -> Path:
        """Private directory holding the dummy game executables."""
        return self.runtime_root

    def _beside_sandbox(self, suffix: str) -> Path:
        # Kept next to (not inside) the sandbox, which is wiped by --stop.
        return self.runtime_root.with_name(self.runtime_root.name + suffix)

    @property
    def queue_file(self) -> Path:
        """JSON state of the background quest queue."""
        return self._beside_sandbox("-queue.json")

    @property
    def queue_log(self) -> Path:
        """What the queue runner did, including any errors it hit."""
        return self._beside_sandbox("-queue.log")

    def client_log(self, client_key: str) -> Path:
        """Output of a Discord client that veskquest started itself."""
        return self._beside_sandbox(f"-{client_key}.log")

    def client_launch_record(self, client_key: str) -> Path:
        """PID of the client veskquest started, so stale logs are ignored."""
        return self._beside_sandbox(f"-{client_key}.launch.json")

    # --- cache and config ----------------------------------------------------

    @property
    def detectable_cache(self) -> Path:
        """Discord's live detectable games list."""
        return self.cache_dir / "detectable.json"

    @property
    def history_file(self) -> Path:
        """Recent and favorite games."""
        return self.config_dir / "history.json"

    @property
    def settings_file(self) -> Path:
        """User settings such as the default duration."""
        return self.config_dir / "settings.json"
