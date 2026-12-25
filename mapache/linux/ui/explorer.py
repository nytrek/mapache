"""Interactive disk explorer (like ncdu) over a finished scan. It can send things to the trash."""
import os
import stat
import subprocess
from dataclasses import dataclass

from ..core import privs
from ..core.paths import IS_ROOT
from ..core.trash import move_to_trash, why_not
from ..i18n import t
from . import screen
from .console import ACC, BLU, CYN, GRY, YEL, B, R, ago, bar, hs, pad, size_col, size_txt, trunc
from .selector import _fold

BAR_W = 14


@dataclass
class Entry:
    name: str
    size: int  # bytes on disk; -1 = not measured
    is_dir: bool
    path: str
    kind: str = ""  # "" | "up" | "link" | "denied" | "skipped"


def _listing(sc, path: str, denied: set) -> tuple:
    """(entries, unreadable): sub-folders with their scanned totals, files measured now."""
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


def _row(e: Entry, dir_total: int, biggest: int, W: int, current: bool) -> str:
    room = max(10, W - BAR_W - 26)
    if e.kind == "up":
        return screen.highlight(f"{'':>{BAR_W + 20}}  ../", W) if current else f"  {'':>{BAR_W + 20}}  {GRY}../{R}"
    frac = max(e.size, 0) / dir_total if dir_total > 0 else 0.0
    share = max(e.size, 0) / biggest if biggest > 0 else 0.0  # the bar compares with the largest one
    pct = f"{frac * 100:5.1f}%" if e.size >= 0 else "      "
    extra = {"denied": f" ({t('exp.no_access')})", "skipped": f" ({t('exp.skipped')})",
             "link": " →"}.get(e.kind, "")
    name = trunc(e.name, room - len(extra) - 1) + ("/" if e.is_dir else "")
    if current:
        blocks = "━" * int(round(share * BAR_W))
        size = size_txt(e.size) if e.size >= 0 else "?"
        return screen.highlight(f"{size:>10}  {pct}  {pad(blocks, BAR_W)}  {name}{extra}", W)
    if e.kind in ("skipped", "link"):
        shown = f"{GRY}{name}{extra}{R}"
    elif e.is_dir:
        shown = f"{B}{BLU}{name}{R}{YEL}{extra}{R}"
    else:
        shown = name
    return f"  {size_col(e.size, 10)}  {GRY}{pct}{R}  {bar(share, BAR_W, ACC if e.is_dir else CYN)}  {shown}"


def _detail(e) -> str:
    if e is None or e.kind == "up":
        return ""
    try:
        with privs.root():
            when = t("exp.modified", ago=ago(os.stat(e.path, follow_symlinks=False).st_mtime))
    except OSError:
        when = ""
    return when


def _open_in_file_manager(path: str) -> str:
    if IS_ROOT:
        return t("exp.root_no_open")
    try:
        subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return t("exp.cant_open")
    return t("exp.opened", path=path)


def _trash(sc, e: Entry, dry: bool) -> tuple:
    """Ask and move to the trash. Returns (done, message)."""
    reason = why_not(e.path)
    if reason:
        return False, t(reason)
    lines = ["", f"  {size_col(e.size, 10)}  {B}{trunc(e.path, screen.size()[0] - 18)}{R}", "",
             *(f"  {GRY}{x}{R}" for x in screen.wrap(t("exp.trash_note"), screen.size()[0] - 6))]
    if not screen.confirm(t("exp.trash_title"), lines, t("exp.trash_ask"), danger=False):
        return False, ""
    if dry:
        return False, t("prog.sim_trash", path=e.path)
    try:
        move_to_trash(e.path)
    except OSError as err:
        return False, t("proc.failed", err=err.strerror or str(err))
    sc.forget(e.path, max(e.size, 0))
    return True, t("prog.trashed", path=e.path)


def explore(sc, start: str | None = None, dry: bool = False) -> bool:
    """Browse the scanned tree. Returns True if something was sent to the trash."""
    if not screen.tui_supported():
        return False
    denied = set(sc.denied)
    root: str = sc.root
    path: str = start if start and start in sc.total else root
    cache, cursors = {}, {}
    cur = off = 0
    by_name, msg, focus, changed = False, "", "", False
    query, searching = "", False
    with screen.AltScreen():
        while True:
            if path not in cache:
                with privs.root():
                    cache[path] = _listing(sc, path, denied)
            items, unreadable = cache[path]
            q = _fold(query)
            items = [e for e in items if not q or q in _fold(e.name)]
            if by_name:
                items.sort(key=lambda e: (not e.is_dir, e.name.casefold()))
            else:
                items.sort(key=lambda e: (-e.size, e.name.casefold()))
            rows = ([Entry("..", -2, True, os.path.dirname(path), "up")] if path != root else []) + items
            if focus:  # coming back up: keep the cursor on the folder we left
                cur = next((i for i, e in enumerate(rows) if e.path == focus), 0)
                focus = ""
            n = len(rows)
            cur = max(0, min(cur, n - 1))
            sel = rows[cur] if n else None

            W, H = screen.size()
            total = sc.total.get(path, 0)
            whole = max(sc.scanned, 1)
            info = (f"{B}{hs(total)}{R}  {GRY}{t('exp.of_total', pct=f'{total * 100 / whole:.1f}%')} · "
                    f"{t('exp.items', n=len(items))}{R}")
            head = screen.header(screen.titled(t("exp.title"), dry), W, info)
            head.insert(2, f"  {GRY}{trunc(path, W - 5)}{R}")
            if searching or query:
                head.append(f"  {ACC}/{R} {B}{query}{R}{ACC + '▏' + R if searching else ''}")
            note = msg or (t("exp.denied") if unreadable else "")
            foot = [screen.rule(W, t("exp.sort_name") if by_name else t("exp.sort_size")),
                    f"  {YEL}{trunc(note, W - 5)}{R}" if note else f"  {GRY}{_detail(sel)}{R}",
                    *screen.hints(t("keys.searching") if searching else t("keys.explore"), W)]
            vh = max(3, H - len(head) - len(foot))
            off = screen.scroll(cur, off, n, vh)
            biggest = max((e.size for e in items), default=0)
            body = [_row(rows[i], total, biggest, W, i == cur) for i in range(off, min(off + vh, n))]
            if not items:
                body.append(f"     {GRY}{t('sel.no_results') if query else t('exp.empty')}{R}")
            screen.draw(screen.compose(head, body, foot, H))

            msg = ""
            k = screen.read_key()
            up = False
            if k == "up":
                cur -= 1
            elif k == "down":
                cur += 1
            elif k == "pgup":
                cur -= max(1, vh - 1)
            elif k == "pgdn":
                cur += max(1, vh - 1)
            elif searching:
                if k in ("enter", "right"):
                    searching = False
                elif k == "esc":
                    searching, query = False, ""
                elif k == "backspace":
                    query, cur = query[:-1], 0
                elif k == "ctrl-u":
                    query, cur = "", 0
                elif k == "space":
                    query += " "
                elif len(k) == 1 and k.isprintable():
                    query, cur = query + k, 0
            elif k == "k":
                cur -= 1
            elif k == "j":
                cur += 1
            elif k in ("home", "g"):
                cur = 0
            elif k in ("end", "G"):
                cur = n - 1
            elif k == "/":
                searching = True
            elif k in ("enter", "right", "l") and sel is not None:
                if sel.kind == "up":
                    up = True
                elif sel.kind == "denied":
                    msg = t("exp.denied")
                elif sel.kind == "skipped":
                    msg = t("exp.skipped_why")
                elif sel.is_dir:
                    cursors[path] = cur
                    path, cur, off, query = sel.path, cursors.get(sel.path, 0), 0, ""
            elif k in ("left", "h", "backspace") or (k == "esc" and not query and path != root):
                up = path != root  # Esc goes back one step, as everywhere else
            elif k in ("o", "O"):
                by_name, cur = not by_name, 0
            elif k in ("a", "A"):
                msg = _open_in_file_manager(sel.path if sel and sel.is_dir and sel.kind == "" else path)
            elif k in ("d", "D", "delete") and sel is not None and sel.kind != "up":
                done, msg = _trash(sc, sel, dry)
                if done:
                    changed = True
                    cache.clear()  # the totals of every parent changed
            elif k == "esc" and query:
                query, cur = "", 0
            elif k in ("q", "Q", "esc"):
                return changed
            elif k == "?":
                screen.show_help("explore")
            else:
                msg = screen.unknown(k)
            if up:
                cursors.pop(path, None)
                focus, path, off, query = path, os.path.dirname(path), 0, ""
