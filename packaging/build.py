"""Build veskquest as a single executable for this OS: ``python packaging/build.py``.

1. Builds the hook stub (stub/build.sh) when a C compiler is available,
   otherwise uses the prebuilt stubs already in veskquest/stub/.
2. Runs PyInstaller with packaging/veskquest.spec.
The result is dist/veskquest (Linux) or dist/veskquest.exe (Windows).
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    """Build and report where the executable went."""
    if sys.platform != "win32" and shutil.which("gcc"):
        subprocess.run(["sh", str(ROOT / "stub" / "build.sh")], check=True)
    stubs = sorted((ROOT / "veskquest" / "stub").glob("vq-stub-*"))
    if not stubs:
        print("No hook stub found in veskquest/stub/. Run stub/build.sh first.", file=sys.stderr)
        return 1
    print("Bundling stubs:", ", ".join(p.name for p in stubs))
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
         str(ROOT / "packaging" / "veskquest.spec")],
        check=True,
    )
    exe = ROOT / "dist" / ("veskquest.exe" if sys.platform == "win32" else "veskquest")
    print(f"\nBuilt {exe} ({exe.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
