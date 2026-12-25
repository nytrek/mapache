"""Free up space: run detectors, show recommendations, delete the selection."""
import os
import shutil
import time
from contextlib import nullcontext
from functools import partial

from ... import config
from ...core import mounts, privs
from ...core.log import Log, new_log_path
from ...core.paths import HOME, MB
from ...i18n import t
from ...ui import screen, selector
from ...ui.console import CYN, GRN, GRY, RED, YEL, B, R, hs, safe, section, size_col, term_width, trunc
from . import caches, downloads, dups, system

GROUPS = ["safe", "sys", "dl", "dup"]

# order matters: earlier detectors claim paths so later ones skip them
DETECTORS = [
    ("clean.step_dups", dups.detect),
    ("clean.step_caches", caches.detect),
    ("clean.step_downloads", downloads.detect),
    ("clean.step_system", system.detect),
]

CONFIRM_WORDS = {"BORRAR", "DELETE"}
ROOT = str(HOME)


class _Steps:
    """Progress of the analysis, on the full screen or as plain lines."""

    def __init__(self):
        self.done, self.now, self.last, self.n = [], "", 0.0, 0

    def tick(self, detail: str = ""):
        if screen.active() and time.monotonic() - self.last > 0.1:
            self.last = time.monotonic()
            W, _ = screen.size()
            screen.progress(t("clean.title"), [f"{B}{self.now}{R}", f"{GRY}{trunc(detail, W - 8)}{R}", "",
                                               *self.done], self.n)
            self.n += 1

    def start(self, name: str):
        self.now, self.last = name, 0.0
        if screen.active():
            self.tick()
        else:
            print(f"   · {name}...", end="", flush=True)

    def end(self, text: str, ok: bool = True):
        if screen.active():
            self.done.append(f"{GRN + '✓' if ok else YEL + '!'}{R} {self.now}  {GRY}{text}{R}")
        else:
            print(f" {GRY if ok else YEL}{text}{R}")


def analyze(ctx) -> list:
    ctx.ensure_scan()
    ctx.claimed = []
    if not screen.active():
        print(f"\n  {B}{t('clean.analyzing')}{R} {GRY}{t('clean.readonly')}{R}")
    items, steps = [], _Steps()
    ctx.tick = steps.tick
    for key, fn in DETECTORS:
        t0 = time.perf_counter()
        steps.start(t(key))
        try:
            found = fn(ctx) or []
            items += found
            steps.end(f"{t('clean.found', n=len(found))} · {time.perf_counter() - t0:.1f}s")
        except Exception as e:  # a failing detector must not stop the others
            steps.end(t("clean.detector_error", err=safe(e)), ok=False)
    items = [it for it in items if it.size < 0 or it.size >= 50 * MB]
    for it in items:
        it.selected = it.level == "rec" and not it.personal and (ctx.admin or not it.admin)
    items.sort(key=lambda it: (GROUPS.index(it.group), it.level != "rec", -max(it.size, 0)))
    return items


def _show_running(done: list, it, n: int, total: int):
    W, H = screen.size()
    lines = [f"{B}{it.title}{R}", f"{GRY}{n} / {total}{R}", "", *done[-(H - 12):]]
    screen.progress(t("clean.cleaning"), lines, n)


def _free_space(sync: bool = False) -> int:
    """Free bytes on the disks that hold the home and the system."""
    if sync:
        os.sync()  # btrfs only counts deleted files as free after this
    free = {d["src"]: d["free"] for d in map(mounts.disk_of, ("/", ROOT)) if d}
    return sum(free.values()) if free else shutil.disk_usage(ROOT).free


def execute(ctx, sel: list):
    """Run every action. Returns (freed bytes, log, [(item, freed, warnings)])."""
    quiet = screen.active()
    log = Log(new_log_path("clean"), ctx.dry, echo=not quiet)
    free0 = _free_space(sync=not ctx.dry)
    if not quiet:
        section(t("clean.cleaning"))
    results, done = [], []
    try:
        for n, it in enumerate(sorted(sel, key=lambda x: x.order), 1):
            if quiet:
                _show_running(done, it, n, len(sel))
            else:
                print(f"\n  {B}[{n}/{len(sel)}] {it.title}{R}")
            log.mark(it.title)
            before, seen, stop = _free_space(), len(log.warnings), False
            try:
                with privs.root() if it.admin else nullcontext():
                    it.action(log)
            except KeyboardInterrupt:
                log(t("clean.interrupted"), YEL)
                stop = True
            except Exception as e:
                log(t("clean.unexpected", err=str(e)), YEL)
            gained = 0 if ctx.dry else max(0, _free_space() - before)
            if gained > MB:
                log(t("clean.freed_item", size=hs(gained)), GRN)
            warnings = log.warnings[seen:]
            results.append((it, gained, warnings))
            done.append(f"{YEL + '!' if warnings else GRN + '✓'}{R} {it.title}")
            if stop:
                break
    finally:
        log.close()
    ctx.invalidate()
    return _free_space(sync=not ctx.dry) - free0, log, results


def _summary(ctx, total: int, freed: int, log, results: list) -> list:
    du = shutil.disk_usage(ROOT)
    out = [""]
    if ctx.dry:
        out.append(f"  {CYN}{B}{t('clean.sim_done', size=hs(total))}{R}")
    else:
        out.append("  " + t("clean.summary", freed=f"{GRN}{B}{hs(max(freed, 0))}{R}",
                            free=f"{B}{hs(du.free)}{R}", total=hs(du.total)))
        if freed < total // 2:
            out += [f"  {GRY}{x}{R}" for x in screen.wrap(t("clean.less_freed"), term_width() - 4)]
    out.append("")
    for it, _, warnings in results:
        out.append(f"  {YEL + '!' if warnings else GRN + '✓'}{R} {size_col(it.size)}  {it.title}")
        out += [f"                {YEL}{trunc(w, term_width() - 18)}{R}" for w in warnings[:4]]
    return [*out, "", *next_steps(t("clean.next_sim") if ctx.dry else t("clean.next")), *log_line(log)]


def next_steps(text: str) -> list:
    W = term_width()
    return [f"  {B}{t('home.next')}{R}", *(f"  {x}" for x in screen.wrap(text, W - 4)), ""]


def log_line(log) -> list:
    """Where the log is, on its own line so that it is never cut."""
    return [f"  {GRY}{t('clean.log_at')}{R}", f"  {GRY}{str(log.path).replace(str(HOME), '~', 1)}{R}"]


def _confirm(ctx, sel: list, total: int) -> bool:
    if ctx.dry:
        return True
    personal = [it for it in sel if it.personal]
    if screen.active():
        lines = [""]
        for g in GROUPS:
            mine = [it for it in sel if it.group == g]
            if mine:
                lines += [f"  {B}{CYN}{t('group.' + g)}{R}", *(f"  {size_col(it.size)}  {it.title}" for it in mine), ""]
        # Caches rebuild themselves: one key is enough. The user's own files need the word.
        return screen.confirm(t("clean.will_delete", size=hs(total)), lines,
                              t("clean.permanent_own", n=len(personal)) if personal else t("clean.ask_caches"),
                              word=t("clean.confirm_word") if personal else "", accept=CONFIRM_WORDS,
                              danger=bool(personal), guide=t("clean.step2"))
    section(t("clean.will_delete", size=hs(total)), term_width())
    for it in sel:
        print(f"  {size_col(it.size)}  {it.title}")
    print(f"\n  {RED}{B}{t('clean.permanent')}{R}")
    return input(f"  {t('clean.type_confirm', word=B + t('clean.confirm_word') + R)} ").strip().upper() \
        in CONFIRM_WORDS


def run(ctx):
    with screen.AltScreen() if screen.tui_supported() else nullcontext():
        _run(ctx)


def _run(ctx):
    tui = screen.active()
    items = analyze(ctx)
    if not items:
        if tui:
            screen.message(t("clean.title"), t("clean.nothing"), GRN)
        else:
            print(f"\n  {GRN}{t('clean.nothing')}{R}")
        return
    sorts = [(t("sort.recommended"), lambda it: (it.level != "rec", -max(it.size, 0))),
             (t("prog.sort_size"), lambda it: -max(it.size, 0)),
             (t("prog.sort_name"), lambda it: it.title.lower())]
    while True:
        sel = selector.select(items, ctx.admin, screen.titled(t("clean.title"), ctx.dry),
                              group_label=lambda g: t(f"group.{g}"), sorts=sorts,
                              guide=t("clean.step1"), topic="clean",
                              on_root=ctx.reopen_as_root and partial(ctx.reopen_as_root, "clean"))
        if not sel:
            if not tui:
                print(f"\n  {GRY}{t('clean.nothing_deleted')}{R}")
            return
        total = sum(max(it.size, 0) for it in sel)
        if _confirm(ctx, sel, total):
            break
        if not tui:
            print(f"  {GRY}{t('clean.cancelled')}{R}")
            return
        # full screen: back to the list, with the selection as it was

    freed, log, results = execute(ctx, sel)
    if not ctx.dry:
        config.save(last_clean=int(time.time()), last_freed=max(freed, 0))
    lines = _summary(ctx, total, freed, log, results)
    if tui:
        screen.view(screen.titled(t("clean.done"), ctx.dry), lines)
    else:
        print("\n".join(lines))
