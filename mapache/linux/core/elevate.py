"""Privilege checks and re-launching as root with sudo or pkexec."""
import os
import shutil
import subprocess
import sys

# Lets the root copy import this same code from any working directory.
_PKG_PARENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def is_admin() -> bool:
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def relaunch_admin(extra=None) -> bool:
    """Re-exec Mapache as root in this terminal. Returns False if it could not."""
    extra = list(extra or [])
    # -I: never import modules from the current folder as root.
    code = f"import sys; sys.path.append({_PKG_PARENT!r}); from mapache.app import main; main()"
    cmd = [sys.executable, "-I", "-c", code, *extra]
    for runner in ("sudo", "pkexec"):
        exe = shutil.which(runner)
        if not exe:
            continue
        args = [exe, *cmd]
        env_exe = shutil.which("env")
        term = os.environ.get("TERM")
        if runner == "pkexec" and env_exe and term:
            args = [exe, env_exe, f"TERM={term}", *cmd]  # pkexec drops TERM: keep the colors
        # A wrong password must bring the user back here, not close Mapache.
        if runner == "sudo" and subprocess.call([exe, "-v"]) != 0:
            return False
        try:
            os.execv(exe, args)  # replaces this process on success
        except OSError as e:
            os.environ["MAPACHE_ELEVATE_ERR"] = str(e)
    return False
