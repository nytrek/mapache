"""Large byte-identical duplicates in the home folder."""
import hashlib
import os
from functools import partial
from pathlib import Path

from ...core.fs import del_files_clean_parent, disp, in_tool_dir, is_under, stat_size
from ...core.model import Item
from ...core.paths import HOME, MB, VM_EXT
from ...i18n import t
from ...ui.console import YEL

# Identical binaries are often intentional (portable apps, bundled libs):
# offered as optional, never recommended.
PROGRAM_EXT = {".so", ".a", ".o", ".appimage", ".bin", ".jar", ".node", ".pyd"}


def _phash(p: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(p, "rb") as f:
        for off in (0, size // 2, max(0, size - MB)):
            f.seek(off)
            h.update(f.read(MB))
    return h.hexdigest()


def _fhash(p: str, tick=lambda detail: None) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(p, "rb") as f:
        while True:
            tick(p)
            chunk = f.read(8 * MB)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def find_duplicates(files: list, tick=lambda detail: None) -> list:
    """Group identical files: size, then partial hash, then full hash."""
    by_size = {}
    for b in files:
        by_size.setdefault(b.size, []).append(b)
    groups = []
    for size, g in by_size.items():
        if len(g) < 2:
            continue
        by_p = {}
        for b in g:
            try:
                by_p.setdefault(_phash(b.path, size), []).append(b)
            except OSError:
                pass
        for pg in by_p.values():
            if len(pg) < 2:
                continue
            by_f = {}
            for b in pg:
                try:
                    by_f.setdefault(_fhash(b.path, tick), []).append(b)
                except OSError:
                    pass
            groups += [fg for fg in by_f.values() if len(fg) > 1]
    return groups


def _executable(p: str) -> bool:
    """Linux programs usually have no extension: the executable bit is what marks them."""
    try:
        return bool(os.stat(p).st_mode & 0o111)
    except OSError:
        return True  # unknown: treat it as a program, never recommend deleting it


def _unchanged(b) -> bool:
    try:
        st = os.lstat(b.path)
    except OSError:
        return False
    return st.st_size == b.size and abs(st.st_mtime - b.mtime) < 0.001


def _delete_copies(keep, copies: list, log):
    """Delete the copies only while they, and the one that stays, are still what was compared."""
    if not _unchanged(keep):
        log(t("dup.changed", path=keep.path), YEL)
        return
    for b in copies:
        if _unchanged(b):
            del_files_clean_parent([b.path], log)
        else:
            log(t("dup.changed", path=b.path), YEL)


def detect(ctx) -> list:
    if not ctx.scan:
        return []
    cands = [b for b in ctx.scan.big
             if is_under(b.path, HOME)
             and os.path.splitext(b.path)[1].lower() not in VM_EXT | {".sav"}
             and not in_tool_dir(b.path)
             and not ctx.claimed_by(b.path)]
    items = []
    for g in find_duplicates(cands, ctx.tick):
        keep = min(g, key=lambda b: (b.ctime, len(b.path)))
        copies = [b for b in g if b is not keep]
        dele = [disp(b.path) for b in copies]
        # Never preselected: two equal files in the user's folders may both be there for a reason.
        note = t("dup.note", n=len(g), keep=disp(keep.path), dele="; ".join(dele))
        if os.path.splitext(keep.path)[1].lower() in PROGRAM_EXT or _executable(keep.path):
            note += " · " + t("dup.program")
        items.append(Item("dup", t("dup.title", name=Path(disp(keep.path)).name), sum(map(stat_size, dele)), "opt",
                          note, partial(_delete_copies, keep, copies), order=30))
        for d in dele:
            ctx.claim(d)
        ctx.claim(keep.path)  # the kept copy must not be offered elsewhere
    return items
