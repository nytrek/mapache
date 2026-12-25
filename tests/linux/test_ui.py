"""Whole flows driven by keys, on temporary folders: what gets deleted and what does not."""
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from unittest import mock

from mapache.linux import app, config, i18n
from mapache.linux.core import fs, log, scan, trash
from mapache.linux.core.ctx import Ctx
from mapache.linux.core.model import Item
from mapache.linux.i18n import t
from mapache.linux.modules import cleaner, programs
from mapache.linux.modules.cleaner import dups
from mapache.linux.ui import console, explorer, screen, selector


class Flow(unittest.TestCase):
    """Fake terminal: self.keys is what the user types, self.shown every frame painted."""

    def setUp(self):
        self.keys, self.shown = [], []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        for target, name, value in (
                (screen, "tui_supported", lambda: True), (selector, "tui_supported", lambda: True),
                (screen, "_enter", lambda: None), (screen, "_leave", lambda: None),
                (screen, "size", lambda: (90, 30)), (screen, "read_key", self.key), (selector, "read_key", self.key),
                (screen, "draw", self.draw), (selector, "draw", self.draw),
                (config, "CFG", self.home / "cfg.json"), (config, "APP_DIR", self.home),
                (cleaner, "new_log_path", self.log_path), (programs, "new_log_path", self.log_path),
                (cleaner, "ROOT", str(self.home)), (trash, "HOME", self.home),
                (trash, "TRASH", self.home / ".local/share/Trash"), (trash, "_KEEP", (self.home / ".config",)),
                (trash, "_user_dirs", lambda: {"D": self.home / "Downloads"}),
                (trash, "virtualbox_vm_dirs", lambda: [str(self.home / "vms/kali")])):
            stack.enter_context(mock.patch.object(target, name, value))

    def log_path(self, prefix):
        return self.home / "logs" / f"{prefix}.log"

    def key(self):
        if not self.keys:
            raise AssertionError("waiting for a key on:\n" + "\n".join(map(console.strip_ansi, self.shown[-1])))
        return self.keys.pop(0)

    def draw(self, lines):
        for line in lines:
            self.assertLess(console.width(line), 200)
        self.shown.append(lines)

    def file(self, name, size=5000):
        p = self.home / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        return p


class Clean(Flow):
    def run_with(self, keys, dry=False):
        cache, own = self.file("cache/a"), self.file("Downloads/iso")
        items = [Item("safe", "cache", 100, "rec", "note", partial(fs.clear_contents, cache.parent), selected=True),
                 Item("dl", "iso", 100, "opt", "note", partial(fs.del_paths, [own]))]
        self.keys = list(keys)
        with mock.patch.object(cleaner, "analyze", return_value=items):
            cleaner.run(Ctx(False, dry=dry))
        self.assertEqual(self.keys, [])
        return cache.exists(), own.exists()

    def test_caches_take_one_key(self):
        self.assertEqual(self.run_with(["enter", "s", "q"]), (False, True))
        self.assertIn("last_clean", config.load())

    def test_saying_no_goes_back_to_the_list(self):
        self.assertEqual(self.run_with(["enter", "n", "q"]), (True, True))

    def test_own_files_need_the_word(self):
        self.assertEqual(self.run_with(["t", "enter", *"si", "enter", "s", "esc", "q"]), (True, True))
        self.assertEqual(self.run_with(["t", "enter", *"borrar", "enter", "q"]), (False, False))

    def test_personal_files_are_never_preselected(self):
        items = [Item(g, g, 10 ** 9, "rec", "", None, personal=p)
                 for g, p in (("safe", False), ("safe", True), ("dl", False), ("dup", False))]
        with mock.patch.object(cleaner, "DETECTORS", [("x", lambda ctx: items)]), \
                mock.patch.object(Ctx, "ensure_scan"), mock.patch("builtins.print"):
            cleaner.analyze(Ctx(True))
        self.assertEqual([it.selected for it in items], [True, False, False, False])

    def test_simulation(self):
        self.assertEqual(self.run_with(["t", "enter", "q"], dry=True), (True, True))
        self.assertEqual(config.load(), {})

    def test_nothing_marked(self):
        self.assertEqual(self.run_with(["n", "enter", "esc"]), (True, True))


class Explore(Flow):
    def explore(self, keys, dry=False):
        self.keys = list(keys)
        self.sc = scan.DriveScan(self.home).run(progress=False)
        changed = explorer.explore(self.sc, dry=dry)
        self.assertEqual(self.keys, [])
        return changed

    def test_trash_updates_the_totals(self):
        self.file("proj/big/x", 900_000)
        small = self.file("proj/small", 9000)
        self.assertTrue(self.explore(["enter", "down", "d", "s", "q"]))  # proj/, first entry: big/
        self.assertFalse((self.home / "proj/big").exists())
        self.assertTrue((self.home / ".local/share/Trash/files/big/x").exists())
        self.assertEqual(self.sc.scanned, fs.stat_size(small))
        self.assertNotIn(str(self.home / "proj/big"), self.sc.total)

    def test_no_and_simulation_keep_it(self):
        self.file("proj/x", 900_000)
        self.assertFalse(self.explore(["d", "n", "q"]))
        self.assertFalse(self.explore(["d", "s", "q"], dry=True))
        self.assertTrue((self.home / "proj/x").exists())

    def test_protected(self):
        for name in (".config/app/x", "Downloads/x", "vms/kali/disk.vdi"):
            self.file(name)
        for p, why in ((".config", "protected"), ("Downloads", "protected"), ("vms", "vm"), ("vms/kali/disk.vdi", "vm"),
                       (".", "outside"), ("..", "outside"), (".config/app", ""), ("Downloads/x", "")):
            self.assertEqual(trash.why_not(self.home / p), "trash." + why if why else "", p)
        self.assertEqual(trash.why_not("/etc"), "trash.outside")

    def test_filter(self):
        self.file("ñandú", 100)
        self.file("otro", 100)
        self.explore(["/", *"nandu", "enter", "q"])
        text = console.strip_ansi("\n".join(self.shown[-1]))
        self.assertIn("ñandú", text)
        self.assertNotIn("otro", text)


class Guidance(Flow):
    def text(self, frame=-1):
        return console.strip_ansi("\n".join(self.shown[frame]))

    def start(self, keys, **cfg):
        config.save(**cfg)
        self.keys = list(keys)
        ctx = Ctx(False)
        with mock.patch.object(app.mounts, "disks", return_value=[]):
            app.main_menu(ctx)
        self.assertEqual(self.keys, [])
        return ctx

    def test_first_time_offers_practice(self):
        self.assertTrue(self.start(["enter", "q"]).dry)
        self.assertFalse(self.start(["q"]).dry)  # the welcome is shown only once

    def test_a_key_that_is_a_digit_but_not_a_number(self):
        self.start(["²", "q"], welcomed=True)
        self.assertIsNone(selector._parse_sel("²", 5))

    def test_first_time_start(self):
        self.assertFalse(self.start(["down", "enter", "q"]).dry)

    def test_esc_at_home_explains_instead_of_closing(self):
        self.start(["esc", "x", "?", "esc", "q"], welcomed=True)
        self.assertIn(t("home.esc"), self.text(1))
        self.assertIn("«x»", self.text(2))
        self.assertIn(t("help.keys"), self.text(3))

    def test_root_copy_does_the_task_and_ends_in_the_menu(self):
        config.save(welcomed=True)
        done = []
        with mock.patch.object(app, "relaunch_admin") as again, mock.patch("builtins.print"):
            app._reopen_as_root(Ctx(False, dry=True), "audit")
        self.keys = ["q"]
        with mock.patch.dict(app.MODULES, audit=lambda ctx: done.append(ctx.dry)), \
                mock.patch.object(app.mounts, "disks", return_value=[]):
            app.main(again.call_args.args[0])
        self.assertEqual((done, self.keys), ([True], []))  # still a simulation, and the menu was shown

    def test_ctrl_c_at_home_just_quits(self):
        with mock.patch.object(selector, "read_key", side_effect=KeyboardInterrupt):
            self.start([], welcomed=True)

    def test_toggling_simulation_says_so(self):
        self.assertFalse(self.start(["s", "s", "q"], welcomed=True).dry)
        self.assertIn(t("home.sim_on"), self.text(1))
        self.assertIn(t("home.sim_off"), self.text(2))

    def test_tiny_window_shows_the_chosen_option(self):
        for rows in (20, 14):
            with mock.patch.object(screen, "size", lambda rows=rows: (60, rows)):
                self.start(["down", "down", "down", "down", "q"], welcomed=True)
            self.assertIn(t("menu.audit"), self.text())

    def test_duplicates(self):
        for n, data in (("a", b"1" * 9000), ("b", b"1" * 9000), ("c", b"2" * 9000), ("d", b"1" * 8999)):
            (self.home / n).write_bytes(data)
        files = [mock.Mock(path=str(self.home / n), size=(self.home / n).stat().st_size) for n in "abcd"]
        gone = mock.Mock(path=str(self.home / "gone"), size=9000)
        groups = dups.find_duplicates([*files, gone])
        self.assertEqual([[os.path.basename(b.path) for b in g] for g in groups], [["a", "b"]])

    def test_only_useful_keys_are_offered(self):
        self.keys = ["q"]
        screen.view("x", ["short"])
        self.assertNotIn("Tab", self.text())
        self.assertNotIn("↑↓", self.text())
        self.keys = ["q"]
        screen.view("x", ["▌ a", *["line"] * 60, "▌ b"])
        self.assertIn("Tab", self.text())

    def test_tab_moves_from_the_first_section(self):
        self.keys = ["tab", "q"]
        screen.view("x", ["", "▌ a", *["line"] * 60, "▌ b", *["end"] * 60])
        body = self.text().rsplit("▌ b", 1)
        self.assertEqual(len(body), 2, "Tab did not reach the second section")

    def test_freed_space_is_measured_after_a_sync(self):
        order = []
        disk = {"src": "/dev/x", "free": 5}
        with mock.patch("os.sync", lambda: order.append("sync")), \
                mock.patch.object(cleaner.mounts, "disk_of", lambda p: order.append("read") or disk):
            self.assertEqual(cleaner._free_space(sync=True), 5)  # one disk counts once
        self.assertEqual(order[0], "sync")

    def test_every_screen_has_help_in_every_language(self):
        for lang in i18n.LANGS:
            texts = json.loads((Path(i18n.__file__).parent / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
            for topic in ("home", "menu", "clean", "programs", "explore", "report", "audit"):
                self.assertIn(f"help.{topic}", texts)
                self.assertTrue(all("=" in p for p in texts[f"help.{topic}.keys"].split("|")))


class Remove(Flow):
    def test_word_and_blocked_plan(self):
        items = [Item("tools", "foo", 10, "opt", "n", None, key=("pkg", "foo"))]
        calls = []
        with mock.patch.object(programs, "collect", return_value=items), \
                mock.patch.object(programs, "pause"), mock.patch("builtins.print"), \
                mock.patch.object(programs, "_run_live", side_effect=lambda cmd, *a, **k: calls.append(cmd) or True):
            for plan, keys, ran in (([("foo", 1), ("systemd", 1)], ["space", "enter", "q", "q"], 0),
                                    ([("foo", 1)], ["enter", "y", "enter", "esc", "q"], 0),
                                    ([("foo", 1)], ["enter", *"quitar", "enter", "q"], 1)):
                self.keys = keys
                with mock.patch.object(programs.packages, "removal_plan", return_value=(plan, "")):
                    programs.run(Ctx(False))
                self.assertEqual((self.keys, len(calls)), ([], ran))


class Text(unittest.TestCase):
    def test_widths(self):
        for s in ("abc", "ñandú", "日本語のファイル名", "🦝 mapache", "e\u0301"):
            for w in (4, 7, 12):
                self.assertEqual(console.width(console.pad(s, w)), w, (s, w))
        red = "\x1b[91m"
        self.assertEqual(console.strip_ansi(console.clip(f"{red}日本語abc", 5)), "日本")

    def test_warnings_are_kept_when_quiet(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(log, "YEL", "Y"):
            lg = log.Log(Path(d) / "x", False, echo=False)
            lg("mal", "Y")
            lg("bien")
            lg.close()
        self.assertEqual(lg.warnings, ["mal"])


if __name__ == "__main__":
    os.environ["LANG"] = "C"
    unittest.main()
