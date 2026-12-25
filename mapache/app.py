"""Entry point: starts the version for this system."""
import sys


def main(argv=None):
    if sys.platform == "win32":
        from .windows.app import main as run
    elif sys.platform.startswith("linux"):
        from .linux.app import main as run
    else:
        sys.exit("Mapache runs on Windows and Linux.")
    run(argv)
