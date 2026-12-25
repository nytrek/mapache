"""The Rust scanner and its Python fallback must give the same answer."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mapache.linux.core import scan
from mapache.linux.modules import diskreport


def facts(sc):
    return dict(total=sc.total, denied=sorted(sc.denied), skipped=sorted(sc.skipped), files=sc.files_count,
                exts=dict(sc.ext_totals()), top=[s for s, _ in sc.top_files(10)],
                big=sorted((b.path, b.size, round(b.mtime, 3), round(b.ctime, 3)) for b in sc.big))


def build(root: Path):
    for i in range(20):
        d = root / f"d{i}" / "sub"
        d.mkdir(parents=True)
        (d / f"f{i}.TXT").write_bytes(b"x" * (i * 5000))
    (root / ".snapshots" / "1").mkdir(parents=True)
    (root / "mounted").mkdir()
    (root / "link").symlink_to("/usr")
    odd = os.path.join(os.fsencode(root), b"raro\xff\n\"\\ \xc3\xb1")  # not UTF-8, newline, quotes
    os.mkdir(odd)
    with open(os.path.join(odd, b"\xfe.\xc3\x91"), "wb") as f:
        f.write(b"y" * 9000)
    with open(root / "sparse.img", "wb") as f:
        f.truncate(50_000_000)
    (root / "closed").mkdir(mode=0)


class Engines(unittest.TestCase):
    def test_same_result(self):
        if not scan.scanner_exe():
            self.assertNotIn("CI", os.environ, "CI must test the Rust scanner")
            self.skipTest("scanner not built")
        with tempfile.TemporaryDirectory() as d:
            build(Path(d))
            with mock.patch.object(scan, "skip_mountpoints", return_value={os.path.join(d, "mounted")}):
                py = scan.DriveScan(d, big_min=40_000).run(progress=False)
                rs = scan.RustScan(d, big_min=40_000).run(progress=False)
            os.chmod(os.path.join(d, "closed"), 0o700)
        self.assertEqual(facts(rs), facts(py))
        self.assertEqual(len(rs.skipped), 2)
        self.assertEqual(rs.denied, [os.path.join(d, "closed")])

    def test_rust_is_the_one_used(self):
        if not scan.scanner_exe():
            self.skipTest("scanner not built")
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(scan.DriveScan, "_worker", side_effect=AssertionError("Python walked")):
            sc = scan.scan_drive(d, progress=False)
        self.assertEqual((sc.engine, sc.fallback), ("Rust", ""))

    def test_falls_back_when_the_scanner_fails(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            for broken in ("/usr/bin/false", "/usr/bin/true", "/usr/bin/echo"):
                with mock.patch.object(scan, "scanner_exe", return_value=broken):
                    sc = scan.scan_drive(d, progress=False)
                    self.assertEqual(sc.engine, "Python")
                    self.assertTrue(sc.fallback)


class Places(unittest.TestCase):
    def test_home_behind_a_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp, "var/home/u/.cache")
            cache.mkdir(parents=True)
            (cache / "f").write_bytes(b"x" * 100_000)
            Path(tmp, "home").symlink_to("var/home")
            home = Path(tmp, "home/u")
            with mock.patch.object(diskreport, "HOME", home), mock.patch.object(diskreport, "CACHE", home / ".cache"):
                places = {pid: size for pid, size, _ in diskreport.compute_places(scan.scan_drive(str(home), False))}
            self.assertGreaterEqual(places["app_cache"], 100_000)
            self.assertEqual(places["home"], 0)


if __name__ == "__main__":
    unittest.main()
