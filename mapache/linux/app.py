"""Entry point: arguments, elevation and the main menu."""
import argparse
import os

from . import APP_NAME, __version__, config, i18n
from .core import distro, mounts, privs
from .core.ctx import Ctx
from .core.elevate import is_admin, relaunch_admin
from .i18n import t
from .modules import cleaner, diskreport, programs
from .ui import console, screen, selector
from .ui.console import ACC, GRN, GRY, RED, YEL, B, R, ago, hs, is_yes, meter, pad, width

MODULES = {
    "clean": cleaner.run,
    "programs": programs.run,
}
# Commands that analyze a folder: they accept --path / --all.
TARGETED_MODULES = {
    "disk": diskreport.run,
    "explore": diskreport.explore,
}
TARGETED = set(TARGETED_MODULES)

# (group, key) of the main menu, and what is still to come.
MENU = [("space", "clean"), ("space", "disk"), ("space", "explore"), ("system", "programs")]
SOON = ["audit", "harden", "privacy", "optimize"]


def choose_lang():
    opts = [dict(key=code, label=name, desc="") for code, name in i18n.LANGS.items()]
    start = list(i18n.LANGS).index(i18n.get_lang())
    choice = selector.menu(t("lang.title"), opts, start=start)
    if choice:
        i18n.set_lang(choice)
        config.save(lang=choice)


# --- Main menu ---

def _disk_line(d: dict, name_w: int, W: int) -> str:
    frac = d["used"] / d["total"]
    col = RED if frac >= 0.9 else YEL if frac >= 0.75 else GRN
    info = t("home.free", free=hs(d["free"]), total=hs(d["total"]))
    name = pad(d["targets"][0], name_w)
    bar_w = max(8, min(40, W - name_w - width(info) - 16))
    return f"  {B}{name}{R} {meter(frac, bar_w, col)} {col}{B}{frac * 100:3.0f}%{R}  {GRY}{info}{R}"


def _home_top(ctx: Ctx):
    """Header of the main menu: name, session and how full the disks are."""
    disks = [d for d in mounts.disks() if d["total"] >= 8 * 1024 ** 3 or "/" in d["targets"]][:3]
    name_w = min(20, max((width(d["targets"][0]) for d in disks), default=1))
    saved = config.load()
    last = saved.get("last_clean")
    tags = [f"v{__version__}", console.safe(distro.info()["name"])]
    badge = f"{YEL}{B}root{R}" if ctx.admin else f"{GRY}{t('app.no_admin')}{R}"
    if ctx.dry:
        badge += f"  {ACC}{B}{t('app.simulation')}{R}"

    def top(W: int, H: int) -> list:
        if H >= 34 and W >= 68:
            out = ["", *(f"  {line}" for line in console.wordmark()), ""]
        else:
            out = ["", f"  {B}{ACC}{APP_NAME.upper()}{R}"]
        out += [f"  {GRY}{' · '.join(tags)}{R}  {badge}", "", *(_disk_line(d, name_w, W) for d in disks)]
        if isinstance(last, int):
            out.append(f"  {GRY}{t('home.last', ago=ago(last), size=hs(saved.get('last_freed', 0)))}{R}")
        return [*out, ""]
    return top


def main_menu(ctx: Ctx):
    last = 0
    keys = [k for _, k in MENU]
    while True:
        opts = [dict(key=k, label=t(f"menu.{k}"), hint=t(f"menu.{k}.hint"), desc=t(f"menu.{k}.desc"),
                     group=t(f"home.{g}")) for g, k in MENU]
        soon = [f"  {GRY}{t('menu.soon').upper()}{R}",
                f"      {GRY}{' · '.join(t(f'menu.{k}') for k in SOON)}{R}"]
        foot = t("keys.home") + ("" if ctx.admin else f"|a={t('home.admin')}")
        choice = selector.menu(APP_NAME.upper(), opts, f"v{__version__}", start=last, top=_home_top(ctx), after=soon,
                               keys=foot, hotkeys={"s": "simulate", "i": "lang", **({} if ctx.admin else {"a": "admin"})})
        if choice is None:
            return
        if choice == "lang":
            choose_lang()
        elif choice == "simulate":
            ctx.dry = not ctx.dry
        elif choice == "admin":
            with screen.suspended():
                _relaunch(None, ctx.dry)
            screen.message(APP_NAME.upper(), t("app.elevate_failed"), YEL)
        else:
            last = keys.index(choice)
            try:
                (MODULES.get(choice) or TARGETED_MODULES[choice])(ctx)
            except KeyboardInterrupt:  # Ctrl+C cancels the task, not Mapache
                ctx.invalidate()


# --- Root ---

def _relaunch(command, simulate: bool, where=()):
    """Reopen as root. Only returns if that failed."""
    extra = ([command] if command else []) + ["--lang", i18n.get_lang(), "--elevated", "--no-banner"]
    relaunch_admin(extra + (["--simulate"] if simulate else []) + list(where))


def _offer_root(args):
    # The cleaner touches system paths (pacman cache, journal) and a whole-system
    # analysis reads protected folders: both work better as root.
    if args.elevated or not (args.command == "clean" or args.all):
        return
    try:
        answer = input(f"  {t('app.ask_admin')} ")
    except EOFError:
        answer = ""
    if is_yes(answer, default=False):
        where = ["--all"] if args.all else ["--path", os.path.abspath(args.path)] if args.path else []
        _relaunch(args.command, args.simulate, where)
        print(f"  {YEL}{t('app.elevate_failed')}{R}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mapache", description=f"{APP_NAME} {__version__}")
    ap.add_argument("command", nargs="?", choices=sorted({*MODULES, *TARGETED}),
                    help="clean = free space · disk = what uses your disk · explore = browse folders by size "
                         "· programs = uninstall packages and their leftovers")
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--all", action="store_true", help="disk/explore: analyze the whole system (/)")
    where.add_argument("--path", metavar="DIR", help="disk/explore: analyze this folder")
    ap.add_argument("--lang", choices=sorted(i18n.LANGS), help="es | en")
    ap.add_argument("--simulate", "--simular", dest="simulate", action="store_true",
                    help="dry run: show what would happen without changing anything")
    ap.add_argument("--no-banner", dest="banner", action="store_false", help="do not print the splash banner")
    ap.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = ap.parse_args(argv)
    if (args.all or args.path) and args.command not in TARGETED:
        ap.error("--all / --path only apply to: " + ", ".join(sorted(TARGETED)))

    admin = is_admin()
    privs.drop()  # with sudo: work as the user, root only where it is needed
    i18n.set_lang(args.lang or config.load().get("lang") or i18n.detect_lang())

    try:
        if args.banner and not screen.tui_supported():
            console.banner()
        if not admin:
            _offer_root(args)
        ctx = Ctx(admin, dry=args.simulate)
        if args.command in TARGETED:
            root = "/" if args.all else (diskreport.resolve_path(args.path) if args.path else None)
            if args.path and root is None:
                return
            TARGETED_MODULES[args.command](ctx, root=root)
        elif args.command:
            MODULES[args.command](ctx)
        elif screen.tui_supported():
            with screen.AltScreen():
                main_menu(ctx)
        else:
            ap.print_help()
    except (KeyboardInterrupt, EOFError):  # Ctrl+C, or Ctrl+D / input closed at a prompt
        print(f"\n  {YEL}{t('common.cancelled')}{R}")
