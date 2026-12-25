"""Menus and the checkbox list, full screen or as numbered questions without a terminal."""
import re
import textwrap
import unicodedata

from ..i18n import t
from . import screen
from .console import (
    ACC,
    CYN,
    GRN,
    GRY,
    YEL,
    B,
    R,
    clip,
    hs,
    pad,
    size_col,
    size_txt,
    term_width,
    trunc,
    width,
)
from .screen import AltScreen, compose, draw, header, highlight, hints, read_key, rule, scroll, tui_supported

# --- Checkbox list ---

def _fold(s: str) -> str:
    """Lowercase without accents, for search."""
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def _view(items: list, query: str, sort) -> list:
    """Visible items: filtered by the search and sorted within each group."""
    q = _fold(query.strip())
    view = [it for it in items if not q or q in _fold(f"{it.title} {it.tag} {it.note}")]
    if sort:
        gorder = {}
        for it in items:
            gorder.setdefault(it.group, len(gorder))
        # stable sort: by key, then by group
        view = sorted(sorted(view, key=sort[1]), key=lambda it: gorder[it.group])
    return view


def _build_rows(items: list) -> list:
    rows, group = [], None
    for i, it in enumerate(items):
        if it.group != group:
            if rows:
                rows.append(("b", None))
            rows.append(("g", it.group))
            group = it.group
        rows.append(("i", i))
    return rows


def _total(items) -> int:
    return sum(max(it.size, 0) for it in items)


def _tag_width(items) -> int:
    tags = [width(it.tag) for it in items if it.tag]
    return min(20, max(tags)) if tags else max(width(t("sel.rec")), width(t("sel.opt")))


def _tag(it) -> tuple:
    if it.tag:
        return it.tag, GRY
    return (t("sel.rec"), GRN) if it.level == "rec" else (t("sel.opt"), GRY)


def _row(it, admin: bool, W: int, current: bool, tagw: int) -> str:
    locked = it.admin and not admin
    mark = "-" if locked else "●" if it.selected else "○"
    tw = max(15, W - 20 - tagw)
    tag, tagcol = _tag(it)
    if locked:
        tag, tagcol = t("sel.admin_tag"), YEL
    tag = pad(tag, tagw)
    if current:
        return highlight(f"{mark} {size_txt(it.size) if it.size >= 0 else '?':>9}  {pad(it.title, tw)}  {tag}", W)
    markc = f"{GRN}{B}●{R}" if it.selected and not locked else f"{GRY}{mark}{R}"
    title = pad(it.title, tw)
    return f"  {markc} {size_col(it.size)}  {B + title + R if it.selected else title}  {tagcol}{tag}{R}"


def _group_row(group, items, label: str, W: int) -> str:
    mine = [it for it in items if it.group == group]
    size = _total(mine)
    info = t("sel.group_info", n=sum(it.selected for it in mine), m=len(mine)) + (f" · {hs(size)}" if size else "")
    gap = max(1, W - 5 - width(label) - width(info))
    return f" {B}{CYN}▌ {label}{R}{' ' * gap}{GRY}{info}{R}"


def _bulk(items, admin, mode) -> str:
    for it in items:
        it.selected = (admin or not it.admin) and (mode == "t" or (mode == "r" and it.level == "rec"))
    n = sum(it.selected for it in items)
    return {"r": t("sel.marked_rec", n=n), "t": t("sel.marked_all", n=n), "n": t("sel.marked_none")}[mode]


def _select_tui(items, admin, title, group_label, sorts, guide, topic, on_root) -> list:
    cur, off, msg = 0, 0, ""
    query, searching, sort_i = "", False, 0
    tagw = max(_tag_width(items), width(t("sel.admin_tag")) if any(it.admin for it in items) and not admin else 0)
    keys = t("keys.select")
    if any(it.level == "rec" for it in items):
        keys += f"|r={t('sel.k_rec')}"
    if on_root and any(it.admin for it in items):
        keys += f"|a={t('home.admin')}"
    keys += f"|?={t('keys.help')}"
    with AltScreen():
        while True:
            sort = sorts[sort_i] if sorts else None
            view = _view(items, query, sort)
            rows = _build_rows(view)
            at = [r for r, (k, _) in enumerate(rows) if k == "i"]
            n = len(at)
            W, H = screen.size()
            cur = max(0, min(cur, n - 1))
            it = view[cur] if n else None

            sel = [x for x in items if x.selected]
            info = f"{GRN}{B}{t('sel.chosen', n=len(sel))}{R}" if sel else f"{GRY}{t('sel.none_chosen')}{R}"
            if _total(sel):
                info += f"  {B}{hs(_total(sel))}{R}"
            head = header(title, W, info) + (screen.intro(guide, W) if H >= 24 else [])
            if searching or query:
                head.append(f"  {ACC}/{R} {B}{query}{R}{ACC + '▏' + R if searching else ''}  "
                            f"{GRY}{t('sel.matches', n=n)}{R}")
            note = textwrap.wrap(it.note, max(30, W - 6)) if it else []
            room = 3 if H < 36 else 5
            if len(note) > room:
                note = [*note[:room - 1], trunc(note[room - 1] + " …", W - 6)]
            detail = [f"  {B}{trunc(it.title, W - 6)}{R}" if it else "", *(f"  {GRY}{x}{R}" for x in note)]
            detail += [""] * (room + 1 - len(detail))
            detail.append(f"  {YEL}{msg}{R}" if msg else "")
            foot_keys = hints(t("keys.searching") if searching else keys, W)
            vh = max(4, H - len(head) - len(detail) - len(foot_keys) - 1)
            if n:
                row = at[cur]
                top = row - 1 if row > 0 and rows[row - 1][0] == "g" else row
                off = scroll(top, off, len(rows), vh)
                off = scroll(row, off, len(rows), vh)
            else:
                off = 0
            body = []
            for r in range(off, min(off + vh, len(rows))):
                kind, val = rows[r]
                if kind == "g":
                    body.append(_group_row(val, items, group_label(val), W))
                elif kind == "b":
                    body.append("")
                else:
                    body.append(_row(view[val], admin, W, val == cur, tagw))
            if not rows:
                body.append(f"   {GRY}{t('sel.no_results')}{R}")
            more = t("sel.more_down") if off + vh < len(rows) else ""
            by = t("sel.sorted_by", by=sort[0]) if sort else ""
            line = rule(W, "  ·  ".join(x for x in (by, more) if x))
            draw(compose(head, body, [line, *detail, *foot_keys], H))

            msg = ""
            k = read_key()
            page = max(1, vh - 2)
            if k == "up":
                cur -= 1
            elif k == "down":
                cur += 1
            elif k == "pgup":
                cur -= page
            elif k == "pgdn":
                cur += page
            elif searching:  # while typing, letters go to the search box
                if k == "enter":
                    searching = False
                elif k == "esc":
                    searching, query, cur = False, "", 0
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
            elif k == "home":
                cur = 0
            elif k == "end":
                cur = n - 1
            elif k in ("tab", "backtab") and n:  # next / previous group
                starts = [i for i in range(n) if i == 0 or view[i].group != view[i - 1].group]
                if k == "tab":
                    cur = next((i for i in starts if i > cur), 0)
                else:
                    cur = next((i for i in reversed(starts) if i < cur), starts[-1])
            elif k == "/":
                searching = True
            elif k in ("o", "O") and sorts:
                sort_i = (sort_i + 1) % len(sorts)
                cur = 0
            elif k in ("x", "X", "space") and it:
                if it.admin and not admin:
                    msg = t("sel.needs_admin", title=it.title)
                else:
                    it.selected = not it.selected
                    if k == "space":
                        cur += 1
            elif k in ("g", "G") and it:
                mine = [x for x in view if x.group == it.group and (admin or not x.admin)]
                on = not all(x.selected for x in mine)
                for x in mine:
                    x.selected = on
            elif k in ("r", "R", "t", "T", "n", "N"):
                msg = _bulk(view, admin, k.lower())
            elif k == "enter":
                if sel:
                    return sel
                msg = t("sel.pick_first")
            elif k == "esc" and query:
                query, cur = "", 0
            elif k in ("esc", "q", "Q"):
                return []
            elif k == "?":
                screen.show_help(topic)
            elif k in ("a", "A") and on_root:
                on_root()  # only comes back if it failed
                msg = t("app.elevate_failed")
            else:
                msg = screen.unknown(k)


def _parse_sel(s: str, n: int):
    out = set()
    for tok in re.split(r"[,\s]+", s.strip()):
        if not tok:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", tok)
        if m:
            a, b = sorted(map(int, m.groups()))
            out |= set(range(max(a, 1), min(b, n) + 1))
        elif tok.isdigit():
            out.add(int(tok))
        else:
            return None
    return {i for i in out if 1 <= i <= n}


def _select_numbers(items, admin, title, group_label, sorts) -> list:
    msg, query, sort_i = "", "", 0
    tagw = _tag_width(items)
    while True:
        W = term_width()
        sort = sorts[sort_i] if sorts else None
        view = _view(items, query, sort)
        print(f"\n {B}{CYN}{title}{R}" + (f"   {YEL}{t('sel.search')}: {query}{R}" if query else "")
              + (f"   {GRY}{t('sel.sorted_by', by=sort[0])}{R}" if sort else ""))
        group = None
        for i, it in enumerate(view, 1):
            if it.group != group:
                group = it.group
                print("\n" + _group_row(group, items, group_label(group), W))
            print(f"  {i:>3}" + _row(it, admin, W - 5, False, tagw))
            for line in textwrap.wrap(it.note, max(30, W - 22))[:3]:
                print(f"{' ' * 20}{GRY}{line}{R}")
        if not view:
            print(f"   {GRY}{t('sel.no_results')}{R}")
        sel = [it for it in items if it.selected]
        print(f"\n  {t('sel.chosen', n=len(sel))}  {hs(_total(sel))}")
        if msg:
            print(f"  {YEL}{msg}{R}")
        print(f"  {GRY}{t('sel.num_help')}{R}")
        print(f"  {GRY}{t('sel.num_help_search')}" + (f" · {t('sel.num_help_sort')}" if sorts else "") + R)
        s = input(f"  {CYN}>{R} ").strip()
        msg = ""
        if s == "":
            return sel
        if s.startswith("/"):
            query = s[1:]
            continue
        s = s.lower()
        if s == "q":
            return []
        if s == "o" and sorts:
            sort_i = (sort_i + 1) % len(sorts)
            continue
        if s in ("r", "t", "n"):
            msg = _bulk(view, admin, s)
            continue
        nums = _parse_sel(s, len(view))
        if nums is None:
            msg = t("sel.bad_input")
            continue
        for k in nums:
            it = view[k - 1]
            if it.admin and not admin:
                msg = t("sel.needs_admin", title=it.title)
            else:
                it.selected = not it.selected


def select(items: list, admin: bool, title: str, group_label=lambda g: g, sorts=None, guide: str = "",
           topic: str = "select", on_root=None) -> list:
    """Show the list and return the items the user selected.

    sorts: [(label, key function)], cycled with `o`. guide: what to do here, in one sentence.
    on_root: reopens Mapache as root, offered when some item needs it.
    """
    if tui_supported():
        return _select_tui(items, admin, title, group_label, sorts, guide, topic, None if admin else on_root)
    return _select_numbers(items, admin, title, group_label, sorts)


# --- Menu ---

def _menu_rows(options: list, W: int, cur: int, roomy: bool) -> tuple:
    """(lines, index of the chosen one)."""
    out, group, here = [], None, 0
    lw = max(width(o["label"]) for o in options)
    for i, o in enumerate(options):
        if o.get("group") and o["group"] != group:
            group = o["group"]
            out += ([""] if out and roomy else []) + [f"  {GRY}{group.upper()}{R}"]
        hint = o.get("hint", "")
        if i == cur:
            here = len(out)
            out.append(highlight(f" {i + 1}  {pad(o['label'], lw)}   {hint}", W))
        else:
            out.append(clip(f"   {ACC}{i + 1}{R}  {pad(o['label'], lw)}   {GRY}{hint}{R}", W - 1))
    return out, here


def _menu_numbers(title, options, subtitle):
    print(f"\n {B}{CYN}{title}{R}  {GRY}{subtitle}{R}")
    for i, o in enumerate(options, 1):
        print(f"  {i:>2}. {o['label']}")
    while True:
        s = input(f"  {CYN}>{R} ").strip()
        if not s:
            return None
        if s.isdigit() and 1 <= int(s) <= len(options):
            return options[int(s) - 1]["key"]


def menu(title: str, options: list, subtitle: str = "", start: int = 0, top=None, after=(), keys: str = "",
         hotkeys=None, topic: str = "menu", home: bool = False, note: str = ""):
    """options: [{key, label, desc, hint?, group?}]. Return the chosen key, or None.

    top(W, H): lines that replace the plain header. after: lines below the options.
    hotkeys: {key pressed: value returned}. home: the first screen, where Esc must not close everything.
    note: message shown until the next key.
    """
    if not tui_supported():
        return _menu_numbers(title, options, subtitle)
    cur, msg = min(start, len(options) - 1), note
    with AltScreen():
        while True:
            W, H = screen.size()
            W = min(W, 110)
            foot = [rule(W), *(f"  {x}" for x in textwrap.wrap(options[cur].get("desc", ""), W - 6)[:3 if H >= 26 else 2])]
            foot += [""] * ((4 if H >= 26 else 3) - len(foot)) + [f"  {YEL}{msg}{R}" if msg else ""]
            foot += hints(keys or f"{t('keys.menu')}|?={t('keys.help')}", W)
            msg = ""
            head = top(W, H)[:max(2, H - len(foot) - 3)] if top else [*header(title, W, f"{GRY}{subtitle}{R}"), ""]
            body, here = _menu_rows(options, W, cur, H - len(head) - len(foot) > len(options) + 8)
            room = H - len(head) - len(foot)
            if len(body) > room:  # tiny window: keep the chosen option in sight
                room = max(1, room)
                off = max(0, min(here - room // 2, len(body) - room))
                body = body[off:off + room]
            draw(compose(head, [*body, "", *after], foot, H))
            k = read_key()
            if hotkeys and k in hotkeys:
                return hotkeys[k]
            if k in ("up", "k", "backtab"):
                cur = (cur - 1) % len(options)
            elif k in ("down", "j", "tab"):
                cur = (cur + 1) % len(options)
            elif k == "home":
                cur = 0
            elif k == "end":
                cur = len(options) - 1
            elif k.isdigit() and 1 <= int(k) <= len(options):
                return options[int(k) - 1]["key"]
            elif k in ("enter", "right", "space"):
                return options[cur]["key"]
            elif k == "esc" and home:
                msg = t("home.esc")
            elif k in ("esc", "q", "Q", "left", "backspace") and not (home and k in ("left", "backspace")):
                return None
            elif k == "?":
                screen.show_help(topic)
            else:
                msg = screen.unknown(k)
