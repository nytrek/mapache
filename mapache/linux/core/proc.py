"""Subprocess helpers: a dry-run aware command runner."""
import shutil
import subprocess

from ..i18n import t
from ..ui.console import GRN, GRY, YEL
from . import privs


def which(name: str):
    return shutil.which(name)


def run_cmd(cmd: list, log, timeout: int | None = 600) -> int:
    """Run a command, logging it. Honors dry-run (prints, does nothing).

    timeout=None for package managers: killing one halfway can leave its database broken.
    """
    shown = " ".join(cmd)
    if log.dry:
        log(t("proc.sim_run", cmd=shown), GRY)
        return 0
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **privs.child())
    except (OSError, subprocess.SubprocessError) as e:
        log(t("proc.failed", err=str(e)), YEL)
        return 1
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    if r.returncode == 0:
        for line in out.splitlines()[:6]:
            log("  " + line, GRN)
    else:
        log(t("proc.failed", err=" · ".join(err.splitlines()) or f"exit {r.returncode}"), YEL)
    return r.returncode
