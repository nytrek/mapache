"""Safety rules of the programs module and the command line. Run: uv run python -m unittest"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mapache import app
from mapache.core import packages, trash


class Protected(unittest.TestCase):
    def test_critical_packages(self):
        for n in ("base", "linux-cachyos", "linux-cachyos-lts-headers", "pacman", "limine-mkinitcpio-hook", "sudo",
                  "networkmanager", "hyprland", "sddm-silent-theme", "amd-ucode", "cryptsetup", "cachyos-keyring"):
            self.assertTrue(packages.is_protected(n), n)

    def test_ordinary_packages(self):
        for n in ("firefox", "xmind", "linuxqq", "basemark", "baobab", "sway-launcher", "lyx", "qemu-system-x86-firmware", "python-scapy"):
            self.assertFalse(packages.is_protected(n), n)


class Leftovers(unittest.TestCase):
    removed = {"vscodium-bin": "2026-12-08", "git": "2026-01-01", "brave": "2026-01-01"}

    def test_needs_proof_of_removal(self):
        got = packages.match_leftovers(["VSCodium", "proxmox"], self.removed, set())
        self.assertEqual(got, [("VSCodium", "vscodium-bin", "2026-12-08")])

    def test_reinstalled_under_another_name(self):
        present = {packages.base_name("brave-bin")}
        self.assertEqual(packages.match_leftovers(["brave"], self.removed, present), [])

    def test_shared_folders(self):
        self.assertEqual(packages.match_leftovers(["git"], self.removed, set()), [])


class Plan(unittest.TestCase):
    def test_unreadable_plan_is_an_error(self):
        done = mock.Mock(returncode=0, stdout="something else\n", stderr="")
        with mock.patch.object(packages.subprocess, "run", return_value=done):
            plan, err = packages.removal_plan(["xmind"])
        self.assertEqual(plan, [])
        self.assertTrue(err)


class Trash(unittest.TestCase):
    def test_moves_and_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(trash, "TRASH", Path(d) / "Trash"):
            for text in ("uno", "dos"):
                src = Path(d) / "mi config"
                src.mkdir()
                (src / "f").write_text(text)
                trash.move_to_trash(src)
                self.assertFalse(src.exists())
            files = Path(d) / "Trash" / "files"
            self.assertEqual((files / "mi config" / "f").read_text(), "uno")
            self.assertEqual((files / "mi config.2" / "f").read_text(), "dos")
            info = (Path(d) / "Trash" / "info" / "mi config.trashinfo").read_text()
            self.assertIn("mi%20config", info)


class CommandLine(unittest.TestCase):
    def test_every_menu_entry_is_a_command(self):
        """`disk` and `explore` once worked from the menu but not as commands."""
        for name in [k for k, on in app.MENU if on and k not in ("lang", "exit")]:
            fn = mock.Mock()
            table = app.TARGETED_MODULES if name in app.TARGETED else app.MODULES
            with mock.patch.dict(table, {name: fn}), mock.patch("builtins.input", return_value="n"), \
                    contextlib.redirect_stdout(io.StringIO()):
                app.main([name, "--no-banner", "--lang", "es"])
            fn.assert_called_once()


if __name__ == "__main__":
    os.environ.setdefault("LANG", "C")
    unittest.main()
