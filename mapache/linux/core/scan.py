"""Single multithreaded directory scan, shared by every module.

RustScan runs the compiled scanner in scanner/; DriveScan is the same walk in Python, used when
the scanner was not built. Both follow the same rules (tests/test_scan.py compares them).
"""
import heapq
import json
import os
import queue
import stat
import subprocess
import sys
import threading
import time
from collections import defaultdict
from typing import IO, cast

from ..i18n import t
from ..ui import screen
from ..ui.console import COLOR, CYN, GRY, B, R, hs, safe
from . import privs
from .fs import ikey
from .model import BigFile
from .mounts import skip_mountpoints
from .paths import MB, SKIP_NAMES, SKIP_ROOTS


class DriveScan:
    """Walks a folder tree once and keeps, per folder, the space its contents use on disk.

    Sizes are allocated bytes (st_blocks, like `du`), not the apparent length: sparse
    VM images and files that share blocks count for what they really take. A file with
    several hard links counts once. Snapshot folders and virtual filesystems are skipped.
    """

    engine = "Python"

    def __init__(self, root, threads: int | None = None, big_min: int = 200 * MB, topn: int = 60):
        self.root = os.path.abspath(str(root))
        self.n = max(1, threads or min(48, (os.cpu_count() or 4) * 4))
        self.big_min, self.topn = big_min, topn
        self.q = queue.Queue()
        self.own = {}  # folder -> bytes of its direct files
        self.parent = {self.root: None}
        self.denied, self.big = [], []
        self.skipped = []  # folders deliberately not walked (snapshots, other filesystems)
        self.skip_paths = (SKIP_ROOTS | skip_mountpoints()) - {self.root}
        self.inodes = set()  # (dev, ino) of files with several hard links, counted once
        self.lock = threading.Lock()
        self.files = [0] * self.n
        self.bytes = [0] * self.n
        self.heaps = [[] for _ in range(self.n)]
        self.exts = [defaultdict(int) for _ in range(self.n)]
        self.total, self.children, self.index = {}, defaultdict(list), {}
        self.elapsed, self.scanned = 0.0, 0

    def _worker(self, i: int):
        q, own, parent = self.q, self.own, self.parent
        heap, ext, topn, big_min = self.heaps[i], self.exts[i], self.topn, self.big_min
        skip_paths, inodes, lock = self.skip_paths, self.inodes, self.lock
        S_ISDIR, S_ISLNK = stat.S_ISDIR, stat.S_ISLNK
        push, replace = heapq.heappush, heapq.heapreplace
        while True:
            d = q.get()
            if d is None:
                q.task_done()
                return
            total = nfiles = 0
            try:
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            st = e.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        mode = st.st_mode
                        if S_ISLNK(mode):
                            continue
                        if S_ISDIR(mode):
                            if e.path in skip_paths or e.name in SKIP_NAMES:
                                with lock:
                                    self.skipped.append(e.path)
                                continue
                            parent[e.path] = d
                            q.put(e.path)
                            continue
                        if st.st_nlink > 1:
                            key = (st.st_dev, st.st_ino)
                            with lock:
                                if key in inodes:
                                    continue
                                inodes.add(key)
                        size = st.st_blocks * 512  # space on disk, like du
                        total += size
                        nfiles += 1
                        if len(heap) < topn:
                            push(heap, (size, e.path))
                        elif size > heap[0][0]:
                            replace(heap, (size, e.path))
                        if st.st_size >= big_min:
                            # apparent size: identical files must have the same one (duplicates)
                            bf = BigFile(e.path, st.st_size, st.st_mtime, st.st_ctime)
                            with lock:
                                self.big.append(bf)
                        name = e.name
                        dot = name.rfind(".")
                        ext[name[dot + 1:].lower() if dot > 0 else ""] += size
            except Exception:  # a dead worker would leave run() waiting forever
                with self.lock:
                    self.denied.append(d)
            own[d] = total
            self.bytes[i] += total
            self.files[i] += nfiles
            q.task_done()

    _frame = 0

    def _show(self, files: int, size: int, secs: float):
        spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        k, self._frame = self._frame, self._frame + 1
        if screen.active():
            screen.progress(t("scan.scanning"), [
                f"{B}{safe(self.root)}{R}", "",
                f"{B}{files:>12,}{R} {GRY}{t('scan.files')}{R}", f"{B}{hs(size):>12}{R} {GRY}{t('scan.found')}{R}",
                f"{GRY}{secs:>11.1f}s{R}"], k)
        elif COLOR or k % 25 == 0:
            sys.stdout.write(
                f"\r  {CYN}{spin[k % len(spin)]}{R} {t('scan.scanning')} {B}{safe(self.root)}{R}  "
                f"{files:>12,} {t('scan.files')}  {hs(size):>10}  {GRY}{secs:5.1f}s{R}   ")
            sys.stdout.flush()

    def _clear(self):
        if screen.active():
            return
        sys.stdout.write("\r" + " " * 110 + "\r")

    def run(self, progress: bool = True):
        self.q.put(self.root)
        ts = [threading.Thread(target=self._worker, args=(i,), daemon=True) for i in range(self.n)]
        for th in ts:
            th.start()
        t0 = time.perf_counter()
        while self.q.unfinished_tasks:
            if progress:
                self._show(sum(self.files), sum(self.bytes), time.perf_counter() - t0)
            time.sleep(0.08)
        for _ in ts:
            self.q.put(None)
        for th in ts:
            th.join()
        if progress:
            self._clear()
        self.elapsed = time.perf_counter() - t0
        self._aggregate()
        return self

    def _aggregate(self):
        total = dict(self.own)
        parent = self.parent
        sep = os.sep
        for p in sorted(total, key=lambda x: x.count(sep), reverse=True):
            par = parent.get(p)
            if par is not None:
                total[par] = total.get(par, 0) + total[p]
        for p, par in parent.items():
            if par is not None and p in total:
                self.children[par].append(p)
        self.total = total
        self.scanned = total.get(self.root, 0)
        self.index = {ikey(p): p for p in total}

    def forget(self, path: str, size: int):
        """Take a deleted file or folder out of the totals."""
        if path in self.total:
            inside = path.rstrip(os.sep) + os.sep
            for p in [p for p in self.total if p == path or p.startswith(inside)]:
                del self.total[p]
                self.children.pop(p, None)
                self.index.pop(ikey(p), None)
        up = os.path.dirname(path)
        if path in self.children.get(up, ()):
            self.children[up].remove(path)
        while up in self.total:
            self.total[up] = max(0, self.total[up] - size)
            if up == self.root:
                break
            up = os.path.dirname(up)
        self.scanned = self.total.get(self.root, 0)

    # --- Queries ---
    @property
    def files_count(self) -> int:
        return sum(self.files)

    @property
    def dirs_count(self) -> int:
        return len(self.own)

    def key(self, p):
        return self.index.get(ikey(p))

    def size(self, p):
        """Size of a scanned folder, or None if it is not indexed."""
        k = self.key(p)
        return self.total.get(k) if k else None

    def top_files(self, n: int) -> list:
        return heapq.nlargest(n, [x for h in self.heaps for x in h])

    def ext_totals(self) -> dict:
        merged = defaultdict(int)
        for e in self.exts:
            for k, v in e.items():
                merged[k] += v
        return merged

    def dirs_named(self, name: str) -> list:
        """Folders with this name, excluding ones nested inside another match."""
        out = []
        for k, p in self.index.items():
            base = k.rsplit(os.sep, 1)[-1]
            if base == name and (os.sep + name + os.sep) not in k:
                out.append(p)
        return out


# --- Rust scanner ---

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Only next to this code: never from PATH or the current folder, since it may run as root.
SCANNER_PATHS = (
    os.path.join(_PKG_DIR, "bin", "mapache-scan"),
    os.path.join(os.path.dirname(_PKG_DIR), "scanner", "target", "release", "mapache-scan"),
)


def scanner_exe():
    return next((p for p in SCANNER_PATHS if os.access(p, os.X_OK) and os.path.isfile(p)), None)


class ScannerError(Exception):
    pass


class RustScan(DriveScan):
    """Same result as DriveScan, walked by the compiled scanner."""

    engine = "Rust"

    def run(self, progress: bool = True):
        exe = scanner_exe()
        if not exe:
            raise ScannerError("not built")
        cmd: list[str] = [exe, "--big-min", str(self.big_min), "--top", str(self.topn)]
        for p in sorted(self.skip_paths):
            cmd += ["--skip", p]
        for n in sorted(SKIP_NAMES):
            cmd += ["--skip-name", n]
        t0 = time.perf_counter()
        result = b""
        try:
            with subprocess.Popen([*cmd, "--", self.root], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  stdin=subprocess.DEVNULL, **privs.child()) as p:
                pipe = cast(IO[bytes], p.stdout)
                try:
                    for line in pipe:
                        if line.startswith(b"P "):
                            if progress:
                                _, files, size = line.split()
                                self._show(int(files), int(size), time.perf_counter() - t0)
                        else:
                            result = line
                except BaseException:
                    p.kill()
                    raise
            if p.returncode != 0:
                raise ScannerError(f"exit {p.returncode}")
            self._load(json.loads(result))
        except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
            raise ScannerError(str(e)) from e
        finally:
            if progress:
                self._clear()
        self.elapsed = time.perf_counter() - t0
        return self

    def _load(self, data: dict):
        paths = []
        for parent, own, denied, name in data["dirs"]:  # parents come before their children
            up = paths[parent] if parent >= 0 else None
            path = self.root if up is None else os.path.join(up, name)
            paths.append(path)
            self.own[path], self.parent[path] = own, up
            if denied:
                self.denied.append(path)
        self.skipped = [os.path.join(paths[d], name) for d, name in data["skipped"]]
        self.big = [BigFile(os.path.join(paths[d], name), size, ms + mn / 1e9, cs + cn / 1e9)
                    for d, size, ms, mn, cs, cn, name in data["big"]]
        self.heaps = [[(size, os.path.join(paths[d], name)) for d, size, name in data["top"]]]
        self.exts = [defaultdict(int, {ext: size for size, ext in data["exts"]})]
        self.files, self.bytes = [data["files"]], [data["bytes"]]
        self._aggregate()


def scan_drive(root, progress: bool = True) -> DriveScan:
    """Scan with the Rust scanner, or in Python when it is missing or fails."""
    if scanner_exe():
        try:
            return RustScan(root).run(progress)
        except ScannerError as e:
            print(f"  {GRY}{t('scan.rust_failed', err=safe(e))}{R}")
    return DriveScan(root).run(progress)
