# PyInstaller spec: one self-contained executable, no Python needed on the target.
# Build with:  python packaging/build.py   (or: pyinstaller packaging/veskquest.spec)
import sys
from pathlib import Path

root = Path(SPECPATH).parent  # noqa: F821  (SPECPATH is defined by PyInstaller)
stubs = [(str(p), "veskquest/stub") for p in (root / "veskquest" / "stub").glob("vq-stub-*")]
name = "veskquest"

a = Analysis(  # noqa: F821
    [str(root / "packaging" / "entry.py")],
    pathex=[str(root)],
    datas=stubs,
    hiddenimports=["tkinter"],
    # Optional extras of rich/requests that veskquest never uses; keeps the file small.
    excludes=["pytest", "pylint", "mypy", "black", "numpy", "PIL", "cryptography", "yaml", "IPython", "jupyter"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name=name,
    console=True,  # the menu runs in a terminal window
    upx=False,
    icon=None,
)
