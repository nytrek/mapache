"""Entry point: arguments, elevation and the main menu."""
import argparse
import os

from . import APP_NAME, __version__, config, i18n
from .core import distro, privs
from .core.ctx import Ctx
from .core.elevate import is_admin, relaunch_admin
from .i18n import t
from .modules import cleaner, diskreport, programs
from .ui import console, selector
from .ui.console import GRY, YEL, R, is_yes, pause

MODULES = {
    "clean": cleaner.run,
    "programs": programs.run,
}
# Commands that take a target folder (--all / --path).
TARGETED_MODULES = {
    "disk": diskreport.run,
    "explore": diskreport.explore,
}
# Commands that analyze a folder: they accept --path / --all.
TARGETED = set(TARGETED_MODULES)

# (key, enabled). Disabled entries are shown as "coming soon".
MENU = [
    ("clean", True),
    ("disk", True),
    ("explore", True),
    ("programs", True),
    ("audit", False),
    ("harden", False),
    ("privacy", False),
    ("optimize", False),
    ("lang", True),
    ("exit", True),
]


def choose_lang():
    opts = [dict(key=code, label=name, desc="", enabled=True) for code, name in i18n.LANGS.items()]
    start = list(i18n.LANGS).index(i18n.get_lang())
    choice = selector.menu(t("lang.title"), opts, start=start)
    if choice:
        i18n.set_lang(choice)
        config.save(lang=choice)


def main_menu(ctx: Ctx):
    last = 0
    while True:
        opts = [dict(key=k, label=t(f"menu.{k}"), desc=t(f"menu.{k}.desc"), enabled=en) for k, en in MENU]
        d = distro.info()
        sub = f"v{__version__} · {d['name']} · " + (t("app.admin") if ctx.admin else t("app.no_admin"))
        if ctx.dry:
            sub += " · " + t("app.simulation")
        choice = selector.menu(APP_NAME.upper(), opts, sub, start=last)
        if choice in (None, "exit"):
            return
        last = [k for k, _ in MENU].index(choice)
        if choice == "lang":
            choose_lang()
            continue
        (MODULES.get(choice) or TARGETED_MODULES[choice])(ctx)
        pause()


def _needs_admin_prompt(args) -> bool:
    # The cleaner touches system paths (pacman cache, journal) and a whole-system
    # analysis reads protected folders: both work better as root.
    return args.command in (None, "clean") or bool(args.all)


def _elevate(args):
    try:
        answer = input(f"  {t('app.ask_admin')} ")
    except EOFError:
        answer = ""
    if not is_yes(answer, default=False):
        return
    extra = ([args.command] if args.command else []) + ["--lang", i18n.get_lang(), "--elevated", "--no-banner"]
    if args.simulate:
        extra.append("--simulate")
    if args.all:
        extra.append("--all")
    elif args.path:
        extra += ["--path", os.path.abspath(args.path)]
    relaunch_admin(extra)  # on success this replaces the process and never returns
    print(f"  {YEL}{t('app.elevate_failed')}{R}")
    if os.environ.get("MAPACHE_ELEVATE_ERR"):
        print(f"  {GRY}({os.environ['MAPACHE_ELEVATE_ERR']}){R}")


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
    args = ap.parse_args(argv)
    admin = is_admin()
    privs.drop()  # with sudo: work as the user, root only where it is needed
    if (args.all or args.path) and args.command not in TARGETED:
        ap.error("--all / --path only apply to: " + ", ".join(sorted(TARGETED)))

    i18n.set_lang(args.lang or config.load().get("lang") or i18n.detect_lang())

    if args.banner:
        console.banner()
    if not admin and not args.elevated and _needs_admin_prompt(args):
        _elevate(args)

    ctx = Ctx(admin, dry=args.simulate)
    try:
        if args.command in TARGETED:
            root = "/" if args.all else (diskreport.resolve_path(args.path) if args.path else None)
            if args.path and root is None:
                return
            TARGETED_MODULES[args.command](ctx, root=root)
        elif args.command:
            MODULES[args.command](ctx)
        else:
            main_menu(ctx)
    except (KeyboardInterrupt, EOFError):  # Ctrl+C, or Ctrl+D / input closed at a prompt
        print(f"\n  {YEL}{t('common.cancelled')}{R}")
