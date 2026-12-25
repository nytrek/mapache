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


def leave_current_dir():
    """Windows looks for programs in the current folder first: move to System32 so nothing planted there runs."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260):
            os.chdir(buf.value)
    except (AttributeError, OSError):
        pass


def exe_target() -> str:
    """The real executable to relaunch. A Nuitka onefile unpacks to a temp copy, so sys.executable
    points there; NUITKA_ONEFILE_BINARY holds the path the user actually launched."""
    return os.environ.get("NUITKA_ONEFILE_BINARY") or sys.executable


def is_frozen() -> bool:
    """True when running as a packaged executable rather than `python -m mapache`."""
    return bool(os.environ.get("NUITKA_ONEFILE_BINARY")) or getattr(sys, "frozen", False) \
        or "__compiled__" in globals() \
        or not os.path.basename(sys.executable).lower().startswith("python")


def relaunch_admin(extra_args: list) -> bool:
    """Relaunch elevated (UAC prompt) in a new window."""
    target = exe_target()
    if is_frozen():
        args = [*extra_args, "--elevated"]  # the exe is its own entry point
        cwd = os.path.dirname(target) or None
    else:
        args = ["-m", "mapache", *extra_args, "--elevated"]
        cwd = str(Path(__file__).resolve().parents[3])  # folder that contains the mapache package
    params = subprocess.list2cmdline(args)
    try:
        import ctypes
        se = ctypes.windll.shell32.ShellExecuteW
        se.restype = ctypes.c_ssize_t
        r = se(None, "runas", target, params, cwd, 1)
    except Exception as e:
        os.environ["MAPACHE_ELEVATE_ERR"] = f"exception: {e}"
        return False
    if r <= 32:
        os.environ["MAPACHE_ELEVATE_ERR"] = f"ShellExecute={r} target={target}"
    return r > 32
