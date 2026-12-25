"""Programs and packages: uninstall apps, drop orphans and tidy up what removed programs left."""
import signal
import subprocess
from contextlib import nullcontext

from ..core import distro, packages, privs
from ..core.fs import path_size
from ..core.log import Log, new_log_path
from ..core.model import Item
from ..core.paths import CONFIG, DATA, HOME, STATE
from ..core.trash import move_to_trash
from ..i18n import t
from ..ui import screen, selector
from ..ui.console import (
    CYN,
    GRN,
    GRY,
    RED,
    YEL,
    B,
    R,
    ago,
    hs,
    pause,
    safe,
    section,
    size_col,
    term_width,
    trunc,
)
from .cleaner import log_line

CONFIRM_WORDS = {"QUITAR", "REMOVE"}


def _pkg_item(group: str, p) -> Item:
    note = f"{p.name} {p.version} · {p.desc} · {t('prog.updated', ago=ago(p.installed))}"
    if group == "orphans":
        note += " · " + t("prog.orphan_note")
    return Item(group, p.name, p.size, "opt", note, None, tag="AUR" if p.foreign else "pacman", key=("pkg", p.name))


def _left_item(path: str, why: str) -> Item:
    shown = path.replace(str(HOME), "~", 1)
    return Item("leftovers", shown, path_size(path), "opt", why + " " + t("prog.left_note"), None,
                tag=t("prog.tag_left"), key=("left", path))


def collect() -> list:
    pkgs, chosen, orphans = packages.read_all()
    flatpaks = packages.flatpak_apps()
    items = [_pkg_item("apps" if p.desktop else "tools", p) for p in chosen]
    items += [Item("flatpak", a["name"], a["size"], "opt",
                   f"{a['id']} {a['version']} · {t('prog.flatpak_note')}", None, tag="flatpak", key=("flatpak", a))
              for a in flatpaks or []]
    items += [_pkg_item("orphans", p) for p in orphans]
    # Without a trustworthy list of what is installed, nothing can be called a leftover.
    if pkgs and flatpaks is not None:
        items += [_left_item(path, t("prog.left_pkg", pkg=pkg, date=date))
                  for path, pkg, date in packages.config_leftovers(pkgs, flatpaks, [CONFIG, DATA, STATE])]
        items += [_left_item(path, t("prog.left_flatpak")) for path in packages.flatpak_leftovers(flatpaks)]
    order = ["apps", "tools", "flatpak", "orphans", "leftovers"]
    items.sort(key=lambda it: (order.index(it.group), -it.size))
    return items


def _run_live(cmd: list, log, as_root: bool = False) -> bool:
    """Run a package manager on the user's terminal: password prompts and progress stay visible.

    No timeout, and Ctrl+C is left to the package manager: killing pacman halfway would leave the
    package database locked.
    """
    shown = " ".join(cmd)
    if log.dry:
        log(t("proc.sim_run", cmd=shown), GRY)
        return True
    log("$ " + shown, GRY)
    # a handler, not SIG_IGN: that one would be inherited and pacman could not be stopped at all
    old = signal.signal(signal.SIGINT, lambda *_: None)
    try:
        with privs.root() if as_root else nullcontext():
            rc = subprocess.run(cmd, **privs.child()).returncode
    except OSError as e:
        log(t("proc.failed", err=str(e)), YEL)
        return False
    finally:
        signal.signal(signal.SIGINT, old)
    if rc:
        log(t("proc.failed", err=f"exit {rc}"), YEL)
    return rc == 0


def _trash(path: str, log) -> bool:
    if log.dry:
        log(t("prog.sim_trash", path=path), GRY)
        return True
    try:
        move_to_trash(path)
    except OSError as e:
        log(t("proc.failed", err=str(e)), YEL)
        return False
    log(t("prog.trashed", path=path), GRN)
    return True


def _plan_lines(names: list) -> tuple:
    """(lines describing what pacman would remove, whether it can go ahead)."""
    plan, err = packages.removal_plan(names)
    if err:
        return ["", f"  {YEL}{t('prog.plan_error')}{R}", "",
                *(f"    {GRY}{safe(line)}{R}" for line in err.splitlines()[:20])], False
    blocked = [n for n, _ in plan if packages.is_protected(n)]
    if blocked:
        text = t("prog.blocked", names=", ".join(blocked))
        return ["", *(f"  {RED}{B}{x}{R}" for x in screen.wrap(text, term_width() - 4))], False
    picked = set(names)
    out = ["", f"  {B}{CYN}{t('prog.plan', n=len(plan), size=hs(sum(s for _, s in plan)))}{R}"]
    for name, size in sorted(plan, key=lambda x: (x[0] not in picked, -x[1])):
        extra = "" if name in picked else f"  {GRY}{t('prog.dependency')}{R}"
        out.append(f"  {size_col(size)}  {name}{extra}")
    if len(plan) > len(picked):
        out += ["", *(f"  {YEL}{x}{R}" for x in screen.wrap(t("prog.keep_dep"), term_width() - 4))]
    return out, True


def _describe(names: list, flatpaks: list, lefts: list) -> tuple:
    lines, ok = _plan_lines(names) if names else ([], True)
    for title, group in ((t("prog.g_flatpak"), flatpaks), (t("prog.to_trash"), lefts)):
        if group and ok:
            lines += ["", f"  {B}{CYN}{title}{R}", *(f"  {size_col(it.size)}  {it.title}" for it in group)]
    return lines, ok


def _execute(ctx, names: list, flatpaks: list, lefts: list) -> list:
    """Do it. Returns the lines of the final summary."""
    live = bool(names or flatpaks) and not ctx.dry
    log = Log(new_log_path("programs"), ctx.dry, echo=live or not screen.active())
    results = []
    try:
        # pacman and sudo talk to the user directly, on the normal terminal
        with screen.suspended() if live else nullcontext():
            if live:
                section(t("prog.removing"))
            if names:
                results.append((" ".join(names), _run_live(packages.removal_cmd(names), log, as_root=True)))
            for it in flatpaks:
                results.append((it.title, _run_live(packages.flatpak_remove_cmd(it.key[1]), log,
                                                    as_root=it.key[1]["scope"] != "user")))
            if live and screen.active():
                pause()
        for it in lefts:
            results.append((it.title, _trash(it.key[1], log)))
    finally:
        log.close()
    ctx.invalidate()

    failed = sum(not ok for _, ok in results)
    out = ["", f"  {CYN}{B}{t('prog.sim_done')}{R}" if ctx.dry else
           f"  {YEL}{B}{t('prog.done_failed', n=failed)}{R}" if failed else f"  {GRN}{B}{t('prog.done')}{R}", ""]
    out += [f"  {GRN + '✓' if ok else YEL + '!'}{R} {trunc(name, term_width() - 6)}" for name, ok in results]
    out += [f"      {YEL}{trunc(w, term_width() - 8)}{R}" for w in log.warnings]
    out.append("")
    if not ctx.dry and (names or flatpaks):
        out.append(f"  {GRY}{t('prog.done_hint')}{R}")
    if not ctx.dry and lefts:
        out.append(f"  {GRY}{t('prog.trash_hint')}{R}")
    return [*out, "", *log_line(log)]


def run(ctx):
    with screen.AltScreen() if screen.tui_supported() else nullcontext():
        _run(ctx)


def _run(ctx):
    tui, title = screen.active(), screen.titled(t("prog.title"), ctx.dry)
    if tui:
        screen.progress(title, [t("prog.reading")])
    else:
        if not distro.is_arch():
            print(f"\n  {YEL}{t('prog.only_arch')}{R}")
        print(f"\n  {B}{t('prog.reading')}{R}")
    items = collect()
    if not items:
        if tui:
            screen.message(title, t("prog.nothing"), GRN)
        else:
            print(f"  {GRN}{t('prog.nothing')}{R}")
        return
    sorts = [(t("prog.sort_size"), lambda it: -max(it.size, 0)),
             (t("prog.sort_name"), lambda it: it.title.lower())]
    while True:
        sel = selector.select(items, ctx.admin, title, group_label=lambda g: t(f"prog.g_{g}"), sorts=sorts,
                              guide=t("prog.step1"), topic="programs")
        if not sel:
            if not tui:
                print(f"\n  {GRY}{t('prog.nothing_removed')}{R}")
            return
        names = [it.key[1] for it in sel if it.key[0] == "pkg"]
        flatpaks = [it for it in sel if it.key[0] == "flatpak"]
        lefts = [it for it in sel if it.key[0] == "left"]
        lines, ok = _describe(names, flatpaks, lefts)
        if tui:
            if not ok:
                screen.view(title, lines)
                continue
            # A simulation shows the same screen: seeing the exact list is the point of it.
            ask = t("prog.ask_sim") if ctx.dry else t("prog.warn_pkg") if names else t("prog.ask_other")
            if screen.confirm(title, lines, ask, word="" if ctx.dry or not (names or flatpaks) else
                              t("prog.confirm_word"), accept=CONFIRM_WORDS, danger=not ctx.dry,
                              guide=t("clean.step2")):
                break
            continue
        print("\n".join(lines))
        if not ok:
            print(f"  {GRY}{t('prog.nothing_removed')}{R}")
            return
        if not ctx.dry:
            if names:
                print(f"\n  {YEL}{t('prog.warn_pkg')}{R}")
            if input(f"\n  {t('clean.type_confirm', word=B + t('prog.confirm_word') + R)} ").strip().upper() \
                    not in CONFIRM_WORDS:
                print(f"  {GRY}{t('prog.nothing_removed')}{R}")
                return
        break
    out = _execute(ctx, names, flatpaks, lefts)
    if tui:
        screen.view(title, out)
    else:
        print("\n".join(out))
