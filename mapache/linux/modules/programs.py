"""Programs and packages: uninstall apps, drop orphans and tidy up what removed programs left."""
import subprocess
from contextlib import nullcontext

from ..core import distro, packages, privs
from ..core.fs import path_size
from ..core.log import Log, new_log_path
from ..core.model import Item
from ..core.paths import CONFIG, DATA, HOME, STATE
from ..core.trash import move_to_trash
from ..i18n import t
from ..ui import selector
from ..ui.console import CYN, GRN, GRY, RED, YEL, B, R, ago, hs, safe, section, size_col, term_width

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
    pkgs = packages.installed()
    chosen, orphans = packages.removable(pkgs)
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

    No timeout on purpose: killing pacman halfway would leave the package database locked.
    """
    shown = " ".join(cmd)
    if log.dry:
        log(t("proc.sim_run", cmd=shown), GRY)
        return True
    log("$ " + shown, GRY)
    try:
        with privs.root() if as_root else nullcontext():
            rc = subprocess.run(cmd, **privs.child()).returncode
    except OSError as e:
        log(t("proc.failed", err=str(e)), YEL)
        return False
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


def _show_plan(names: list, W: int):
    """Print what pacman would remove. Returns the plan, or None if it must not go ahead."""
    plan, err = packages.removal_plan(names)
    if err:
        print(f"\n  {YEL}{t('prog.plan_error')}{R}")
        for line in err.splitlines()[:10]:
            print(f"    {GRY}{safe(line)}{R}")
        return None
    blocked = [n for n, _ in plan if packages.is_protected(n)]
    if blocked:
        print(f"\n  {RED}{B}{t('prog.blocked', names=', '.join(blocked))}{R}")
        return None
    section(t("prog.plan", n=len(plan), size=hs(sum(s for _, s in plan))), W)
    picked = set(names)
    for name, size in sorted(plan, key=lambda x: (x[0] not in picked, -x[1])):
        extra = "" if name in picked else f"  {GRY}{t('prog.dependency')}{R}"
        print(f"  {size_col(size)}  {name}{extra}")
    if len(plan) > len(picked):
        print(f"\n  {YEL}{t('prog.keep_dep')}{R}")
    return plan


def run(ctx):
    W = term_width()
    if not distro.is_arch():
        print(f"\n  {YEL}{t('prog.only_arch')}{R}")
    print(f"\n  {B}{t('prog.reading')}{R}")
    items = collect()
    if not items:
        print(f"  {GRN}{t('prog.nothing')}{R}")
        return
    print(f"  {GRY}{t('prog.hint')}{R}")
    sorts = [(t("prog.sort_size"), lambda it: -max(it.size, 0)),
             (t("prog.sort_name"), lambda it: it.title.lower())]
    sel = selector.select(items, ctx.admin, t("prog.title"), group_label=lambda g: t(f"prog.g_{g}"), sorts=sorts)
    if not sel:
        print(f"\n  {GRY}{t('prog.nothing_removed')}{R}")
        return

    names = [it.key[1] for it in sel if it.key[0] == "pkg"]
    flatpaks = [it for it in sel if it.key[0] == "flatpak"]
    lefts = [it for it in sel if it.key[0] == "left"]
    if names and _show_plan(names, W) is None:
        print(f"  {GRY}{t('prog.nothing_removed')}{R}")
        return
    if flatpaks:
        section(t("prog.g_flatpak"), W)
        for it in flatpaks:
            print(f"  {size_col(it.size)}  {it.title}")
    if lefts:
        section(t("prog.to_trash"), W)
        for it in lefts:
            print(f"  {size_col(it.size)}  {it.title}")

    if not ctx.dry:
        if names:
            print(f"\n  {YEL}{t('prog.warn_pkg')}{R}")
        if input(f"\n  {t('clean.type_confirm', word=B + t('prog.confirm_word') + R)} ").strip().upper() \
                not in CONFIRM_WORDS:
            print(f"  {GRY}{t('prog.nothing_removed')}{R}")
            return

    log = Log(new_log_path("programs"), ctx.dry)
    results = []
    section(t("prog.removing"), W)
    try:
        if names:
            results.append(_run_live(packages.removal_cmd(names), log, as_root=True))
        for it in flatpaks:
            results.append(_run_live(packages.flatpak_remove_cmd(it.key[1]), log,
                                     as_root=it.key[1]["scope"] != "user"))
        for it in lefts:
            results.append(_trash(it.key[1], log))
    finally:
        log.close()
    ctx.invalidate()

    failed = results.count(False)
    if ctx.dry:
        print(f"\n  {CYN}{t('prog.sim_done')}{R}")
    elif failed:
        print(f"\n  {YEL}{t('prog.done_failed', n=failed)}{R}")
    else:
        print(f"\n  {GRN}{B}{t('prog.done')}{R}")
        if names or flatpaks:
            print(f"  {GRY}{t('prog.done_hint')}{R}")
        if lefts:
            print(f"  {GRY}{t('prog.trash_hint')}{R}")
    print(f"  {GRY}{t('clean.log_at', path=str(log.path))}{R}")
