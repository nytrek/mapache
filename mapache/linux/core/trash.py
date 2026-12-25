"""Move files to the user's trash (freedesktop.org spec), so a removal can be undone."""
import os
import time
from pathlib import Path
from urllib.parse import quote

from .paths import TRASH


def move_to_trash(p) -> Path:
    """Move `p` to ~/.local/share/Trash and return its new path. Raises OSError on failure.

    Only renames: something on another filesystem fails instead of being copied and deleted.
    """
    src = Path(os.path.abspath(str(p)))
    files, infos = TRASH / "files", TRASH / "info"
    for d in (files, infos):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    n = 1
    while True:
        name = src.name if n == 1 else f"{src.name}.{n}"
        info = infos / f"{name}.trashinfo"
        n += 1
        if os.path.lexists(files / name):
            continue
        try:
            fd = os.open(info, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        break
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        # fsencode: a name that is not valid UTF-8 must survive too
        f.write(f"[Trash Info]\nPath={quote(os.fsencode(src))}\n"
                f"DeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
    try:
        os.rename(src, files / name)
    except OSError:
        info.unlink(missing_ok=True)
        raise
    return files / name
