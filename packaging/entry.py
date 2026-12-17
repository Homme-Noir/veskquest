"""Entry point for the bundled executable (PyInstaller).

Kept outside the package so the package folder never lands on sys.path,
where its modules could shadow the standard library.
"""

from veskquest.cli import main

if __name__ == "__main__":
    main()
