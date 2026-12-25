"""Subprocess helpers: a dry-run aware command runner and process checks."""
import shutil
import subprocess

from ..i18n import t
from ..ui.console import GRN, GRY, YEL


def which(name: str):
    return shutil.which(name)


def run_cmd(cmd: list, log, timeout: int = 600) -> int:
    """Run a command, logging it. Honors dry-run (prints, does nothing)."""
    shown = " ".join(cmd)
    if log.dry:
        log(t("proc.sim_run", cmd=shown), GRY)
        return 0
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        log(t("proc.failed", err=str(e)), YEL)
        return 1
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    if r.returncode == 0:
        for line in out.splitlines()[:6]:
            log("  " + line, GRN)
    else:
        log(t("proc.failed", err=err or f"exit {r.returncode}"), YEL)
    return r.returncode


def is_running(names) -> bool:
    """True if any of the given process names is currently running (pgrep -x)."""
    exe = shutil.which("pgrep")
    if not exe:
        return False
    for name in names:
        try:
            if subprocess.run([exe, "-x", name], capture_output=True).returncode == 0:
                return True
        except OSError:
            pass
    return False
