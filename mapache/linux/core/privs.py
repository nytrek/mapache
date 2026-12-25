"""Under sudo, work as the user and take root back only for system operations.

The home is writable by any program, so root must never delete or write there.
"""
import os
import pwd
from contextlib import contextmanager

from .paths import ELEVATED, HOME, REAL_GID, REAL_UID

# sudo may keep the user's PATH: root must not find its commands in a folder the user can write.
TRUSTED_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def drop():
    """Work as the real user from now on. Call once, before touching any file."""
    if not ELEVATED:
        return
    try:
        name = pwd.getpwuid(REAL_UID).pw_name
        os.initgroups(name, REAL_GID)
    except KeyError:
        name = str(REAL_UID)
        os.setgroups([REAL_GID])
    os.environ.update(PATH=TRUSTED_PATH, HOME=str(HOME), USER=name, LOGNAME=name)
    os.setegid(REAL_GID)
    os.seteuid(REAL_UID)


@contextmanager
def root():
    """Root again inside the block, when there is root to take back. Never for paths in the home."""
    if not ELEVATED or os.geteuid() == 0:
        yield
        return
    os.seteuid(0)
    os.setegid(0)
    try:
        yield
    finally:
        os.setegid(REAL_GID)
        os.seteuid(REAL_UID)


def child() -> dict:
    """subprocess arguments that run a command fully as the current identity."""
    if not ELEVATED:
        return {}
    if os.geteuid() == 0:
        return {"env": {**os.environ, "HOME": "/root", "USER": "root", "LOGNAME": "root"}}
    return {"env": dict(os.environ), "user": REAL_UID, "group": REAL_GID}


def child_c() -> dict:
    """Like child(), in the C locale: stable output to parse."""
    kw = child()
    return {**kw, "env": {**kw.get("env", os.environ), "LC_ALL": "C"}}
