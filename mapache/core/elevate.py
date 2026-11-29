"""Administrator privileges."""
import os
import subprocess
import sys
from pathlib import Path


def is_admin() -> bool:
    if os.name != "nt":
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_frozen() -> bool:
    """True when running as a packaged executable rather than `python -m mapache`."""
    return getattr(sys, "frozen", False) or "__compiled__" in globals() \
        or not os.path.basename(sys.executable).lower().startswith("python")


def relaunch_admin(extra_args: list) -> bool:
    """Relaunch elevated (UAC prompt) in a new window."""
    root = Path(__file__).resolve().parents[2]  # folder that contains the mapache package
    if is_frozen():
        args = [*extra_args, "--elevated"]  # the exe is its own entry point
    else:
        args = ["-m", "mapache", *extra_args, "--elevated"]
    params = subprocess.list2cmdline(args)
    try:
        import ctypes
        r = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, str(root), 1)
    except Exception:
        return False
    return r > 32
