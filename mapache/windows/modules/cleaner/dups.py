"""Large byte-identical duplicates in user folders."""
import hashlib
import os
from functools import partial
from pathlib import Path

from ...core.fs import del_files_clean_parent, disp, in_tool_dir, is_under, lp
from ...core.model import Item
from ...core.paths import MB, USERS, VM_EXT
from ...i18n import t
from ...ui.console import YEL

# Identical executables and libraries are often intentional (launchers, portable apps):
# the note says so.
PROGRAM_EXT = {".exe", ".dll", ".sys", ".so", ".jar", ".node", ".pyd"}


def in_skipped_dir(p: str) -> bool:
    """True for tool folders, where duplicates are expected and deleting one breaks the tool."""
    return in_tool_dir(p)


def _phash(p: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(lp(p), "rb") as f:
        for off in (0, size // 2, max(0, size - MB)):
            f.seek(off)
            h.update(f.read(MB))
    return h.hexdigest()


def _fhash(p: str) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(lp(p), "rb") as f:
        while True:
            chunk = f.read(8 * MB)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def find_duplicates(files: list) -> list:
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
                    by_f.setdefault(_fhash(b.path), []).append(b)
                except OSError:
                    pass
            groups += [fg for fg in by_f.values() if len(fg) > 1]
    return groups


def _same_file(a, b) -> bool:
    """Two names of one file (hard links): deleting one frees nothing."""
    try:
        return os.path.samefile(lp(a.path), lp(b.path))
    except OSError:
        return True


def _unchanged(b) -> bool:
    try:
        st = os.stat(lp(b.path))
    except OSError:
        return False
    return st.st_size == b.size and abs(st.st_mtime - b.mtime) < 2  # the MFT scanner rounds to seconds


def _delete_copies(keep, copies: list, log):
    """Delete the copies only while they, and the one that stays, are still what was compared."""
    for b in copies:
        if _unchanged(keep) and _unchanged(b) and not _same_file(b, keep):
            del_files_clean_parent([disp(b.path)], log)
        else:
            log(t("dup.changed", path=disp(b.path)), YEL)


def detect(ctx) -> list:
    if not ctx.scan:
        return []
    cands = [b for b in ctx.scan.big
             if is_under(b.path, USERS)
             and os.path.splitext(b.path)[1].lower() not in VM_EXT | {".vbox", ".sav"}
             and not in_skipped_dir(b.path)
             and not ctx.claimed_by(b.path)]
    items = []
    for g in find_duplicates(cands):
        keep = min(g, key=lambda b: (b.ctime, len(b.path)))
        copies = [b for b in g if b is not keep and not _same_file(b, keep)]
        if not copies:
            continue
        dele = [disp(b.path) for b in copies]
        level, note = "opt", t("dup.note", n=len(copies) + 1, keep=disp(keep.path), dele="; ".join(dele))
        if os.path.splitext(keep.path)[1].lower() in PROGRAM_EXT:
            note += " · " + t("dup.program")
        items.append(Item("dup", t("dup.title", name=Path(disp(keep.path)).name), keep.size * len(dele), level,
                          note, partial(_delete_copies, keep, copies), order=30))
        for d in dele:
            ctx.claim(d)
        ctx.claim(keep.path)  # the kept copy must not be offered elsewhere
    return items
