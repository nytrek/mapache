"""Large files and folders in the user's Downloads."""
import os
from functools import partial
from pathlib import Path

from ...core.fs import del_paths, is_under, mtime
from ...core.inventory import virtualbox_vm_dirs
from ...core.model import Item
from ...core.paths import GB, downloads_dir
from ...i18n import t
from ...ui.console import ago

ARCHIVES = {".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".xz", ".bz2", ".zst"}
INSTALLERS = {".iso", ".img", ".appimage", ".deb", ".rpm", ".pkg", ".exe", ".msi"} | ARCHIVES


def detect(ctx) -> list:
    items = []
    dl = downloads_dir()
    try:
        entries = list(os.scandir(str(dl)))
    except OSError:
        return items
    # A VM registered in VirtualBox is never offered here: deleting its folder by hand would
    # leave a broken VM in VirtualBox (it has to be removed from VirtualBox itself).
    vms = virtualbox_vm_dirs()
    for e in entries:
        p = Path(e.path)
        if ctx.claimed_by(p) or ctx.contains_claimed(p):
            continue
        if any(is_under(vm, p) or is_under(p, vm) for vm in vms):
            continue
        size = ctx.size(p)
        if size < GB:
            continue
        is_dir = e.is_dir(follow_symlinks=False)
        ext = "" if is_dir else p.suffix.lower()
        level = "opt"
        note = t("dl.note_dir" if is_dir else "dl.note_file", ago=ago(mtime(p)))
        stem = p.name[: -len(ext)] if ext else p.name
        # Same name is not enough (an empty or half-extracted folder): it must hold at least as much.
        if ext in ARCHIVES and (dl / stem).is_dir() and ctx.size(dl / stem) >= size:
            level, note = "rec", note + " · " + t("dl.extracted")
        elif ext in INSTALLERS:
            note += " · " + t("dl.installer")
        items.append(Item("dl", p.name, size, level, note, partial(del_paths, [p]), order=40))
    return items
