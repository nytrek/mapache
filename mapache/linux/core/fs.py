"""Filesystem helpers: sizes and dry-run aware deletion (Linux)."""
import os
import shutil
import stat
from pathlib import Path

from ..i18n import t
from ..ui.console import GRN, GRY, YEL
from .mounts import mounts
from .paths import HOME

# --- Paths ---

def disp(p) -> str:
    return str(p)


def lp(p) -> str:  # kept for parity with the Windows version (no long-path prefix here)
    return str(p)


def norm(p) -> str:
    return os.path.normpath(str(p))


def ikey(p) -> str:
    """Normalized index key without a trailing separator."""
    n = norm(p)
    return n.rstrip("/") or n


def is_under(p, parent) -> bool:
    a, b = ikey(p), ikey(parent)
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)  # rstrip: parent "/" must not become "//"


# Folders owned by a tool or package: loose files inside are never offered
# (duplicates, virtualenvs, caches, VCS internals...).
TOOL_SEGMENTS = {"node_modules", "site-packages", "venv", "__pycache__", "vendor", "flatpak"}


def in_tool_dir(p) -> bool:
    """True if the path goes through a tool or program folder.

    Every dot folder counts (~/.local, ~/.config, ~/.vscode-oss, .git, .venv...): programs
    keep their own files there, and two identical copies are often both in use, e.g. the
    same binary inside ~/.local/share/<app>/versions and inside an editor extension.
    """
    segs = [s for s in str(p).split(os.sep) if s]
    return any(s in TOOL_SEGMENTS or (s.startswith(".") and s not in (".", "..")) for s in segs)


# --- Sizes ---

def mtime(p) -> float:
    try:
        return os.stat(p).st_mtime
    except OSError:
        return 0.0


def dir_size(p) -> int:
    total, stack = 0, [str(p)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISLNK(st.st_mode):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(e.path)
                    else:
                        total += st.st_blocks * 512  # space on disk, like du
        except OSError:
            pass
    return total


def stat_size(p) -> int:
    try:
        return os.stat(p, follow_symlinks=False).st_blocks * 512
    except OSError:
        return 0


def path_size(p) -> int:
    s = str(p)
    if os.path.isdir(s) and not os.path.islink(s):
        return dir_size(s)
    return stat_size(s) if os.path.lexists(s) else 0


def exists(p) -> bool:
    return bool(p) and os.path.lexists(str(p))


# --- Deletion ---

def _unlock(top: str):
    """Give the owner full access to every folder of a tree (Go's module cache is read-only)."""
    stack = [top]
    while stack:
        d = stack.pop()
        try:
            mode = os.lstat(d).st_mode
            if not stat.S_ISDIR(mode):
                continue
            if mode & 0o700 != 0o700:
                os.chmod(d, stat.S_IMODE(mode) | 0o700)
            with os.scandir(d) as it:
                stack += [e.path for e in it if e.is_dir(follow_symlinks=False)]
        except OSError:
            pass


def _rm(p) -> bool:
    s = str(p)
    if os.path.isdir(s) and not os.path.islink(s):
        shutil.rmtree(s, ignore_errors=True)
        if os.path.lexists(s):
            _unlock(s)
            shutil.rmtree(s, ignore_errors=True)
    else:
        try:
            os.remove(s)
        except OSError:
            pass
    return not os.path.lexists(s)


def _mounted_inside(p) -> str:
    """A mountpoint at or below `p`, or ''. Deleting there would erase another disk or a remote."""
    real = os.path.realpath(str(p))
    return next((m for _, m, _, _ in mounts() if is_under(m, real)), "")


def _refuse_mount(p, log) -> bool:
    m = _mounted_inside(p)
    if m:
        log(t("fs.has_mount", path=disp(p), mount=m), YEL)
    return bool(m)


def rm(p, log) -> bool:
    if not exists(p):
        return True
    if not os.path.islink(str(p)) and _refuse_mount(p, log):
        return False
    if log.dry:
        log(t("fs.sim_delete", path=disp(p)), GRY)
        return True
    ok = _rm(p)
    log(t("fs.deleted", path=disp(p)) if ok else t("fs.partial", path=disp(p)), GRN if ok else YEL)
    return ok


def clear_contents(p, log, keep=()) -> bool:
    s = str(p)
    if os.path.islink(s):  # its contents live somewhere else, maybe among the user's documents
        log(t("fs.is_link", path=disp(p)), YEL)
        return False
    if not os.path.isdir(s):
        return rm(p, log) if os.path.lexists(s) else True
    if _refuse_mount(p, log):
        return False
    try:
        entries = [e for e in os.scandir(s) if e.name not in keep]
    except OSError as e:
        log(t("fs.cant_open", path=disp(p), err=e.strerror), YEL)
        return False
    if log.dry:
        log(t("fs.sim_empty", path=disp(p), n=len(entries)), GRY)
        return True
    fails = sum(0 if _rm(e.path) else 1 for e in entries)
    if fails:
        log(t("fs.in_use_left", path=disp(p), fails=fails, n=len(entries)), YEL)
    else:
        log(t("fs.emptied", path=disp(p)), GRN)
    return fails == 0


def clear_paths(paths, log):
    for p in paths:
        clear_contents(p, log)


def del_paths(paths, log):
    for p in paths:
        rm(p, log)


PROTECTED_NAMES = {"downloads", "descargas", "documents", "documentos", "desktop", "escritorio",
                   "videos", "música", "musica", "music", "pictures", "imágenes", "imagenes", "home"}


def remove_empty_parent(p, log):
    parent = Path(disp(p)).parent
    if parent.name.lower() in PROTECTED_NAMES or str(parent) == str(HOME) or log.dry:
        return
    try:
        os.rmdir(parent)  # only works when it is empty
        log(t("fs.empty_dir_removed", path=str(parent)), GRN)
    except OSError:
        pass


def del_files_clean_parent(paths, log):
    for p in paths:
        if rm(p, log):
            remove_empty_parent(p, log)
