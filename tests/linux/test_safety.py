"""Deleting must stay inside what was offered, and file names must not control the terminal."""
import contextlib
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from mapache.linux.core import elevate, fs, log, mounts, paths, trash
from mapache.linux.core.ctx import Ctx
from mapache.linux.core.model import BigFile, Item
from mapache.linux.modules import diskreport
from mapache.linux.modules.cleaner import caches, dups
from mapache.linux.ui import console


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)
        self.log = log.Log(self.d / "logs" / "t.log", False)
        self.addCleanup(self.log.close)


class Delete(Base):
    def test_symlinked_cache_is_not_followed(self):
        (self.d / "docs").mkdir()
        (self.d / "docs" / "tesis").touch()
        (self.d / "cache").symlink_to(self.d / "docs")
        self.assertFalse(fs.clear_contents(self.d / "cache", self.log))
        self.assertTrue((self.d / "docs" / "tesis").exists())

    def test_link_inside_is_removed_but_not_its_target(self):
        (self.d / "docs").mkdir()
        (self.d / "docs" / "tesis").touch()
        (self.d / "cache").mkdir()
        (self.d / "cache" / "l").symlink_to(self.d / "docs")
        self.assertTrue(fs.clear_contents(self.d / "cache", self.log))
        self.assertTrue((self.d / "docs" / "tesis").exists())

    def test_mounted_disk_inside(self):
        m = self.d / "cache" / "remote" / "files"
        m.mkdir(parents=True)
        with mock.patch.object(fs, "mounts", return_value=[("srv:", str(m), "fuse.sshfs", "")]):
            self.assertFalse(fs.clear_contents(self.d / "cache", self.log))
            self.assertFalse(fs.rm(self.d / "cache" / "remote", self.log))
        self.assertTrue(m.exists())

    def test_read_only_and_closed_folders(self):
        for name, mode in (("ro", 0o500), ("closed", 0)):
            p = self.d / name / "sub"
            p.mkdir(parents=True)
            (p / "f").touch()
            os.chmod(p, mode)
            self.assertTrue(fs.rm(self.d / name, self.log), name)

    def test_duplicates_changed_after_the_scan(self):
        files = []
        for n in "abc":
            (self.d / n).write_text("igual")
            st = os.stat(self.d / n)
            files.append(BigFile(str(self.d / n), st.st_size, st.st_mtime, st.st_ctime))
        keep, b, c = files
        (self.d / "b").write_text("editado")
        dups._delete_copies(keep, [b, c], self.log)
        self.assertEqual([(self.d / n).exists() for n in "abc"], [True, True, False])
        (self.d / "a").unlink()  # the copy that had to stay is gone
        dups._delete_copies(keep, [b], self.log)
        self.assertTrue((self.d / "b").exists())

    def test_duplicates_are_never_preselected_and_disk_images_are_left_alone(self):
        big = []
        for n in ("a.dat", "b.dat", "a.img", "b.img"):
            (self.d / n).write_bytes(b"z" * 9000)
            st = os.stat(self.d / n)
            big.append(BigFile(str(self.d / n), st.st_size, st.st_mtime, st.st_ctime))
        ctx = Ctx(False)
        ctx.scan = mock.Mock(big=big)
        with mock.patch.object(dups, "HOME", self.d):
            items = dups.detect(ctx)
        self.assertEqual([(i.level, i.size) for i in items], [("opt", 12288)])


class Duplicates(Base):
    def group(self, *paths):
        files = []
        for path in paths:
            st = path.stat()
            files.append(BigFile(str(path), st.st_size, st.st_mtime, st.st_ctime))
        ctx = mock.Mock(scan=mock.Mock(big=files), claimed_by=lambda p: False, tick=lambda d="": None)
        with mock.patch.object(dups, "HOME", self.d), mock.patch.object(dups, "in_tool_dir", return_value=False):
            return dups.detect(ctx)

    def test_one_file_seen_twice_is_not_a_duplicate(self):
        a, b, c = (self.d / x / "video" for x in "abc")
        for x in (a, b, c):
            x.parent.mkdir()
        a.write_bytes(b"x" * 5000)
        os.link(a, b)  # like a folder mounted in two places
        self.assertEqual(self.group(a, b), [])
        c.write_bytes(b"x" * 5000)
        (item,) = self.group(a, b, c)
        item.action(self.log)
        self.assertEqual([a.exists(), b.exists(), c.exists()], [True, True, False])


class OldProjects(Base):
    def test_a_file_edited_deep_inside_counts(self):
        deep = self.d / "web/src/app/ui/button"
        deep.mkdir(parents=True)
        (self.d / "web/node_modules").mkdir()
        (deep / "b.ts").touch()
        limit = time.time() - 90 * 86400
        for f in (self.d / "web").rglob("*"):
            os.utime(f, (limit - 9e6, limit - 9e6))
        os.utime(self.d / "web/node_modules")
        self.assertFalse(caches._changed_since(self.d / "web", limit))
        os.utime(deep / "b.ts")
        self.assertTrue(caches._changed_since(self.d / "web", limit))


class Names(Base):
    def test_terminal_codes(self):
        evil = "a\x1b]52;c;eA==\x07\u202egpj.exe\n\udcff"
        for s in (console.safe(evil), console.trunc(evil, 80), Item("g", evil, 1, "opt", evil, None).title):
            self.assertFalse(set(s) & set("\x1b\x07\u202e\n\udcff"), repr(s))
        self.log(evil)
        self.assertEqual(len((self.d / "logs" / "t.log").read_text().splitlines()), 3)

    def test_trash_accepts_any_name(self):
        p = os.fsdecode(os.fsencode(self.d) + b"/x\xff")
        os.mkdir(p)
        with mock.patch.object(trash, "TRASH", self.d / "Trash"):
            trash.move_to_trash(p)
        self.assertFalse(os.path.exists(p))


class Environment(unittest.TestCase):
    def test_xdg_that_would_offer_the_home(self):
        for bad in (".", "relative", str(paths.HOME), "/", str(paths.HOME.parent)):
            with mock.patch.object(paths, "ENV", return_value=bad):
                self.assertEqual(paths._xdg("XDG_CACHE_HOME", ".cache"), paths.HOME / ".cache", bad)

    def test_elevated_copy_ignores_the_current_folder(self):
        with mock.patch.object(os, "execv") as ex, mock.patch.object(elevate.shutil, "which", return_value="/x"), \
                mock.patch.object(elevate.subprocess, "call", return_value=0) as sudo:
            elevate.relaunch_admin([])
            self.assertIn("-I", ex.call_args_list[0].args[1])
            ex.reset_mock()
            sudo.return_value = 1  # wrong password: Mapache must stay open as the user
            self.assertFalse(elevate.relaunch_admin([]))
            ex.assert_not_called()


class Untrusted(unittest.TestCase):
    def test_extension_cannot_send_terminal_codes(self):
        out = io.StringIO()
        sc = mock.Mock(scanned=10 ** 9)
        sc.ext_totals.return_value = {"\x1b]52;c;evil\x07": 10 ** 9}
        with contextlib.redirect_stdout(out):
            diskreport.report_types(sc, 80)
        self.assertNotIn("\x1b]", out.getvalue())
        self.assertNotIn("\x07", out.getvalue())

    def test_mount_with_a_non_utf8_name_is_seen(self):
        line = b"/dev/sdb1 /mnt/a\xff ext4 rw 0 0\n"
        with tempfile.NamedTemporaryFile() as f:
            f.write(line)
            f.flush()
            real = open
            with mock.patch("builtins.open", lambda p, *a, **k: real(f.name, *a, **k)):
                self.assertEqual(mounts.mounts()[0][1], os.fsdecode(b"/mnt/a\xff"))

    def test_user_folders_survive_when_left_empty(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            dirs = {n: home / n for n in ("T\u00e9l\u00e9chargements", "a/Bilder", "a/b/c")}
            for p in dirs.values():
                p.mkdir(parents=True)
            with mock.patch.object(fs, "HOME", home), \
                    mock.patch.object(fs, "_user_dirs", lambda: {"X": home / "a/Bilder"}):
                for p in dirs.values():
                    fs.remove_empty_parent(p / "f", mock.Mock(dry=False))
            self.assertEqual([p.exists() for p in dirs.values()], [True, True, False])


if __name__ == "__main__":
    unittest.main()
