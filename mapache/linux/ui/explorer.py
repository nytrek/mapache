"""Interactive disk explorer (like ncdu) over a finished scan. Read-only."""
import os
import stat
import subprocess
import sys
from dataclasses import dataclass

from ..core import privs
from ..core.paths import IS_ROOT
from ..i18n import t
from .console import BLU, CYN, GRY, MAG, REV, YEL, B, R, ago, bar, size_col, size_txt, trunc
from .selector import AltScreen, _frame, _size, read_key, tui_supported

BAR_W = 16


@dataclass
class Entry:
    name: str
    size: int  # bytes on disk; -1 = not measured
    is_dir: bool
    path: str
    kind: str = ""  # "" | "up" | "link" | "denied" | "skipped"


def _listing(sc, path: str, denied: set) -> tuple:
    """Entries of a folder: sub-folders with their scanned totals, files measured now."""
    out = []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    out.append(Entry(e.name, 0, False, e.path, "link"))
                elif stat.S_ISDIR(st.st_mode):
                    if e.path in sc.total:
                        out.append(Entry(e.name, sc.total[e.path], True, e.path,
                                         "denied" if e.path in denied else ""))
                    else:  # snapshot folder, another filesystem or created after the scan
                        out.append(Entry(e.name, -1, True, e.path, "skipped"))
                else:
                    out.append(Entry(e.name, st.st_blocks * 512, False, e.path))
    except OSError:
        kids = [Entry(os.path.basename(d), sc.total.get(d, 0), True, d) for d in sc.children.get(path, ())]
        return kids, True
    return out, False


def _row(e: Entry, dir_total: int, W: int, current: bool) -> str:
    if e.kind == "up":
        plain = f"   {'':>10}  {'':>6}  {'':<{BAR_W}}  ../"
        return f"{REV}{B}{plain[:W - 1].ljust(W - 1)}{R}" if current else f"{GRY}{plain}{R}"
    frac = max(e.size, 0) / dir_total if dir_total > 0 else 0.0
    pct = f"{frac * 100:5.1f}%" if e.size >= 0 else "     "
    name = e.name + ("/" if e.is_dir else "")
    extra = {"denied": f" ({t('exp.no_access')})", "skipped": f" ({t('exp.skipped')})",
             "link": " →"}.get(e.kind, "")
    room = max(10, W - 42)
    shown = trunc(name, room)
    if current:
        blocks = ("█" * int(round(frac * BAR_W))).ljust(BAR_W)
        plain = f" > {size_txt(e.size) if e.size >= 0 else '?':>10}  {pct}  {blocks}  {shown}{extra}"
        return f"{REV}{B}{plain[:W - 1].ljust(W - 1)}{R}"
    if e.kind in ("skipped", "link"):
        namec = f"{GRY}{shown}{extra}{R}"
    elif e.is_dir:
        namec = f"{B}{BLU}{shown}{R}" + (f"{YEL}{extra}{R}" if extra else "")
    else:
        namec = shown
    col = MAG if e.is_dir else CYN
    return f"   {size_col(e.size, 10)}  {GRY}{pct}{R}  {bar(frac, BAR_W, col)}  {namec}"


def _render(sc, path, rows, cur, off, vh, W, dir_total, sort_name, msg, unreadable) -> str:
    whole = max(sc.scanned, 1)
    count = sum(1 for r in rows if r.kind != "up")
    head = (f" {B}{CYN}{t('exp.title')}{R}  {B}{trunc(path, max(20, W - 62))}{R}  "
            f"{size_col(dir_total, 9)}  {GRY}{t('exp.of_total', pct=f'{dir_total * 100 / whole:.1f}%')}"
            f" · {t('exp.items', n=count)} · {t('exp.sort_name') if sort_name else t('exp.sort_size')}{R}")
    lines = [head, f"{GRY}{'─' * (W - 1)}{R}" if off == 0 else f"{GRY}{'─' * (W - 14)} {t('sel.more_up')}{R}"]
    for i in range(off, min(off + vh, len(rows))):
        lines.append(_row(rows[i], dir_total, W, i == cur))
    if count == 0:
        lines.append(f"   {GRY}{t('exp.empty')}{R}")
    lines += [""] * (vh - (len(lines) - 2))
    more = off + vh < len(rows)
    lines.append(f"{GRY}{'─' * (W - 14)} {t('sel.more_down')}{R}" if more else f"{GRY}{'─' * (W - 1)}{R}")
    detail = ""
    if rows and rows[cur].kind != "up":
        e = rows[cur]
        try:
            detail = t("exp.modified", ago=ago(os.stat(e.path, follow_symlinks=False).st_mtime))
        except OSError:
            pass
        detail = f"  {GRY}{trunc(e.path, max(20, W - 30))}  ·  {detail}{R}"
    lines.append(detail)
    if unreadable:
        msg = msg or t("exp.denied")
    lines.append(f"  {YEL}{msg}{R}" if msg else "")
    lines.append(f"  {B}{trunc(t('exp.help'), W - 3)}{R}")
    return _frame(lines)


def _open_in_file_manager(path: str) -> str:
    if IS_ROOT:
        return t("exp.root_no_open")
    try:
        subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return t("exp.cant_open")
    return t("exp.opened", path=path)


def explore(sc, start: str | None = None):
    """Browse the scanned tree. Never changes anything on disk."""
    if not tui_supported():
        return
    denied = set(sc.denied)
    root: str = sc.root
    path: str = start if start and start in sc.total else root
    cache, cursors = {}, {}
    cur = off = 0
    sort_name, msg, focus = False, "", None
    with AltScreen():
        while True:
            if path not in cache:
                with privs.root():
                    cache[path] = _listing(sc, path, denied)
            items, unreadable = cache[path]
            if sort_name:
                items = sorted(items, key=lambda e: (not e.is_dir, e.name.casefold()))
            else:
                items = sorted(items, key=lambda e: (-e.size, e.name.casefold()))
            rows = ([Entry("..", -2, True, os.path.dirname(path), "up")] if path != root else []) + items
            if focus is not None:  # coming back up: keep the cursor on the folder we left
                cur = next((i for i, e in enumerate(rows) if e.path == focus), 0)
                focus = None
            n = len(rows)
            W, H = _size()
            vh = max(5, H - 7)
            cur = max(0, min(cur, n - 1))
            if cur < off:
                off = cur
            if cur >= off + vh:
                off = cur - vh + 1
            off = max(0, min(off, max(0, n - vh)))
            dir_total = sc.total.get(path, sum(max(e.size, 0) for e in items))
            sys.stdout.write(_render(sc, path, rows, cur, off, vh, W, dir_total, sort_name, msg, unreadable))
            sys.stdout.flush()
            msg = ""
            k = read_key()
            page = max(1, vh // 2)
            sel = rows[cur] if n else None

            def go_up():
                nonlocal path, focus, off
                cursors.pop(path, None)
                focus, path, off = path, os.path.dirname(path), 0

            if k in ("up", "k"):
                cur = max(0, cur - 1)
            elif k in ("down", "j"):
                cur = min(n - 1, cur + 1)
            elif k == "pgup":
                cur = max(0, cur - page)
            elif k == "pgdn":
                cur = min(n - 1, cur + page)
            elif k in ("home", "g"):
                cur = 0
            elif k in ("end", "G"):
                cur = n - 1
            elif k in ("enter", "right", "l") and sel is not None:
                if sel.kind == "up":
                    go_up()
                elif sel.is_dir and sel.kind == "denied":
                    msg = t("exp.denied")
                elif sel.is_dir and sel.kind == "skipped":
                    msg = t("exp.skipped_why")
                elif sel.is_dir:
                    cursors[path] = cur
                    path, cur, off = sel.path, cursors.get(sel.path, 0), 0
            elif k in ("left", "h", "backspace") and path != root:
                go_up()
            elif k in ("o", "O"):
                sort_name, cur, off = not sort_name, 0, 0
            elif k in ("a", "A"):
                target = sel.path if sel is not None and sel.is_dir and sel.kind == "" else path
                msg = _open_in_file_manager(target)
            elif k in ("q", "Q", "esc"):
                return
