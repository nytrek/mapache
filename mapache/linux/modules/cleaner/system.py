"""System-level cleanup for Arch/pacman systems: cache, orphans, journal, coredumps."""
import os
import re
import subprocess
from functools import partial

from ...core.fs import clear_contents, dir_size
from ...core.inventory import parse_size
from ...core.model import Item
from ...core.paths import MB
from ...core.proc import run_cmd, which
from ...i18n import t
from ...ui.console import hs

G = "sys"

PACMAN_CACHE = "/var/cache/pacman/pkg"
COREDUMP_DIR = "/var/lib/systemd/coredump"
JOURNAL_DIR = "/var/log/journal"
KEEP_VERSIONS = 2
JOURNAL_KEEP_MB = 200


def paccache_savings(keep: int) -> int:
    """Bytes `paccache -rk<keep>` plus `-ruk0` would free, from their dry runs. -1 if unknown."""
    total, known = 0, False
    for args in ([f"-dk{keep}"], ["-duk0"]):
        try:
            r = subprocess.run(["paccache", *args], capture_output=True, text=True, timeout=120,
                               env={**os.environ, "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError):
            continue
        out = (r.stdout or "") + (r.stderr or "")
        m = re.search(r"disk space saved:\s*([\d.,]+\s*\w+)", out)
        if m:
            total += parse_size(m.group(1))
            known = True
        elif "no candidate packages" in out.lower():
            known = True
    return total if known else -1


def _paccache_clean(keep: int, log):
    run_cmd(["paccache", f"-rk{keep}"], log)   # keep the last <keep> versions of installed pkgs
    run_cmd(["paccache", "-ruk0"], log)        # drop every cached version of uninstalled pkgs


def _remove_orphans(log):
    try:
        r = subprocess.run(["pacman", "-Qtdq"], capture_output=True, text=True)
    except OSError as e:
        log(t("proc.failed", err=str(e)))
        return
    orphans = [x for x in (r.stdout or "").split() if x]
    if not orphans:
        log(t("sys.no_orphans"))
        return
    run_cmd(["pacman", "-Rns", "--noconfirm", *orphans], log)


def _journal_vacuum(size_mb: int, log):
    run_cmd(["journalctl", f"--vacuum-size={size_mb}M"], log)


def _flatpak_unused(log):
    run_cmd(["flatpak", "uninstall", "--unused", "-y"], log)


def detect(ctx) -> list:
    items = []
    if which("paccache") and os.path.isdir(PACMAN_CACHE):
        size = paccache_savings(KEEP_VERSIONS)
        if size != 0:
            items.append(Item(G, t("sys.pacman_cache"), size, "rec",
                              t("sys.pacman_cache_note", total=hs(dir_size(PACMAN_CACHE)), keep=KEEP_VERSIONS),
                              partial(_paccache_clean, KEEP_VERSIONS), admin=True, order=50))
    if which("pacman"):
        items.append(Item(G, t("sys.orphans"), -1, "opt", t("sys.orphans_note"),
                          _remove_orphans, admin=True, order=60))
    if which("journalctl"):
        jsize = dir_size(JOURNAL_DIR) if os.path.isdir(JOURNAL_DIR) else 0
        if jsize == 0:  # not readable without root: size unknown
            items.append(Item(G, t("sys.journal"), -1, "rec", t("sys.journal_note", mb=JOURNAL_KEEP_MB),
                              partial(_journal_vacuum, JOURNAL_KEEP_MB), admin=True, order=55))
        elif jsize > (JOURNAL_KEEP_MB + 50) * MB:
            items.append(Item(G, t("sys.journal"), jsize - JOURNAL_KEEP_MB * MB, "rec",
                              t("sys.journal_note", mb=JOURNAL_KEEP_MB),
                              partial(_journal_vacuum, JOURNAL_KEEP_MB), admin=True, order=55))
    if os.path.isdir(COREDUMP_DIR):
        size = dir_size(COREDUMP_DIR)
        if size > 0:
            items.append(Item(G, t("sys.coredumps"), size, "rec", t("sys.coredumps_note"),
                              partial(clear_contents, COREDUMP_DIR), admin=True, order=52))
    if which("flatpak"):
        items.append(Item(G, t("sys.flatpak_unused"), -1, "opt", t("sys.flatpak_unused_note"),
                          _flatpak_unused, order=70))
    return items
