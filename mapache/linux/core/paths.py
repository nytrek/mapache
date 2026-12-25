"""System paths and shared constants (Linux)."""
import os
import pwd
from pathlib import Path

ENV = os.environ.get
IS_WIN = os.name == "nt"
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def _real_user() -> tuple:
    """(uid, gid, home) of the person using Mapache, also under sudo or pkexec.

    sudo and pkexec switch HOME to /root: without this, an elevated Mapache would
    analyze and clean root's folder instead of the user's.
    """
    uid = None
    if IS_ROOT:
        for var in ("SUDO_UID", "PKEXEC_UID"):
            v = ENV(var, "")
            if v.isdigit() and int(v) != 0:
                uid = int(v)
                break
    if uid is None:
        uid = os.getuid()
    try:
        pw = pwd.getpwuid(uid)
        return pw.pw_uid, pw.pw_gid, Path(pw.pw_dir)
    except KeyError:
        return uid, os.getgid(), Path.home()


REAL_UID, REAL_GID, HOME = _real_user()
ELEVATED = IS_ROOT and REAL_UID != 0  # root, acting for a normal user


def _xdg(var: str, default: str) -> Path:
    # Under sudo the XDG variables are gone or belong to root: use the user's defaults.
    v = None if ELEVATED else ENV(var)
    return Path(v) if v else HOME / default


CACHE = _xdg("XDG_CACHE_HOME", ".cache")
CONFIG = _xdg("XDG_CONFIG_HOME", ".config")
DATA = _xdg("XDG_DATA_HOME", ".local/share")
STATE = _xdg("XDG_STATE_HOME", ".local/state")

# Where Mapache keeps its own config and logs.
APP_DIR = CONFIG / "mapache"
LOG_DIR = STATE / "mapache" / "logs"

# Freed-space checks measure this filesystem; the default disk scan starts here.
SYSROOT = "/"
SCAN_ROOT = HOME

TRASH = DATA / "Trash"

KB, MB, GB = 1024, 1024 ** 2, 1024 ** 3
DAY = 86400

# Virtual-machine disk images: the duplicate and large-file heuristics skip these.
VM_EXT = {".vdi", ".vmdk", ".vhd", ".vhdx", ".qcow2", ".raw"}

# Never walked: kernel pseudo-filesystems (also skipped by mount type, see mounts.py).
SKIP_ROOTS = {"/proc", "/sys", "/dev", "/run", "/lost+found"}
# Folder names never walked: btrfs snapshots repeat the whole disk once per snapshot.
SKIP_NAMES = {".snapshots", "timeshift-btrfs"}


def give_to_user(path):
    """When running as root for a normal user, hand what we created in their home back to them."""
    if not ELEVATED:
        return
    p = Path(path)
    for q in (p, *p.parents):
        if q == HOME or HOME not in q.parents:
            break
        try:
            os.chown(q, REAL_UID, REAL_GID)
        except OSError:
            pass


def _user_dirs() -> dict:
    out = {}
    try:
        text = (CONFIG / "user-dirs.dirs").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("XDG_") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = Path(v.strip().strip('"').replace("$HOME", str(HOME)))
    return out


def xdg_user_dir(name: str, *fallbacks: str) -> Path:
    """An XDG user folder (DOWNLOAD, DOCUMENTS, PICTURES...), from user-dirs.dirs or by its usual names."""
    p = _user_dirs().get(f"XDG_{name}_DIR")
    if p and p != HOME and p.is_dir():
        return p
    for f in fallbacks:
        q = HOME / f
        if q.is_dir():
            return q
    return HOME / fallbacks[0]


def downloads_dir() -> Path:
    return xdg_user_dir("DOWNLOAD", "Downloads", "Descargas")
