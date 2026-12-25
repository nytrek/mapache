"""Large byte-identical duplicates in the home folder."""
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor, wait
from functools import partial
from pathlib import Path

from ...core.fs import del_files_clean_parent, in_tool_dir, is_under, stat_size
from ...core.model import Item
from ...core.paths import HOME, MB, VM_EXT
from ...i18n import t
from ...ui.console import YEL, hs

# Identical binaries are often both needed.
PROGRAM_EXT = {".so", ".a", ".o", ".appimage", ".bin", ".jar", ".node", ".pyd"}


def _phash(p: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(p, "rb") as f:
        for off in (0, size // 2, max(0, size - MB)):
            f.seek(off)
            h.update(f.read(MB))
    return h.hexdigest()


class _Hasher:
    """Hashes whole files in a few threads, while the caller's thread keeps the screen alive."""

    def __init__(self):
        self.done = 0  # bytes; only for the progress line, so a lost update does not matter
        self.stop = False

    def one(self, p: str) -> str | None:
        h = hashlib.blake2b(digest_size=20)
        try:
            with open(p, "rb") as f:
                while chunk := f.read(8 * MB):
                    if self.stop:
                        return None
                    h.update(chunk)
                    self.done += len(chunk)
        except OSError:
            return None
        return h.hexdigest()

    def run(self, files: list, tick) -> list:
        """The hash of each file, or None where it could not be read."""
        total = sum(b.size for b in files)
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(self.one, b.path) for b in files]
            try:
                while wait(jobs, timeout=0.1).not_done:
                    tick(t("dup.progress", done=hs(self.done), total=hs(total)))
            except BaseException:  # Ctrl+C: do not wait for gigabytes to be read
                self.stop = True
                raise
        return [j.result() for j in jobs]


def find_duplicates(files: list, tick=lambda detail: None) -> list:
    """Group identical files: size, then partial hash, then full hash."""
    by_size, by_part = {}, {}
    for b in files:
        by_size.setdefault(b.size, []).append(b)
    for size, g in by_size.items():
        for b in g if len(g) > 1 else ():
            tick("")
            try:
                by_part.setdefault((size, _phash(b.path, size)), []).append(b)
            except OSError:
                pass
    likely = [b for g in by_part.values() if len(g) > 1 for b in g]
    by_full = {}
    for b, digest in zip(likely, _Hasher().run(likely, tick), strict=True):
        if digest:
            by_full.setdefault((b.size, digest), []).append(b)
    return [g for g in by_full.values() if len(g) > 1]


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


def _same_file(a, b) -> bool:
    """One file seen through two mounts of the same folder: deleting the "copy" would delete it."""
    try:
        return os.path.samefile(a.path, b.path)
    except OSError:
        return True


def _delete_copies(keep, copies: list, log):
    """Delete the copies only while they, and the one that stays, are still what was compared."""
    if not _unchanged(keep):
        log(t("dup.changed", path=keep.path), YEL)
        return
    for b in copies:
        if _unchanged(b) and not _same_file(b, keep):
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
        copies = [b for b in g if b is not keep and not _same_file(b, keep)]
        if not copies:
            continue
        dele = [b.path for b in copies]
        # Never preselected: two equal files in the user's folders may both be there for a reason.
        note = t("dup.note", n=len(copies) + 1, keep=keep.path, dele="; ".join(dele))
        if os.path.splitext(keep.path)[1].lower() in PROGRAM_EXT or _executable(keep.path):
            note += " · " + t("dup.program")
        items.append(Item("dup", t("dup.title", name=Path(keep.path).name), sum(map(stat_size, dele)), "opt",
                          note, partial(_delete_copies, keep, copies), order=30))
        for d in dele:
            ctx.claim(d)
        ctx.claim(keep.path)  # the kept copy must not be offered elsewhere
    return items
