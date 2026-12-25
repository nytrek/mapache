"""Whole flows driven by keys, on temporary folders: what gets deleted and what does not."""
import os
import tempfile
import unittest
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from unittest import mock

from mapache import config
from mapache.core import fs, log, scan, trash
from mapache.core.ctx import Ctx
from mapache.core.model import Item
from mapache.modules import cleaner, programs
from mapache.ui import console, explorer, screen, selector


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
