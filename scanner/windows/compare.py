"""Compare the Rust MFT scanner with the Python scanner on the same drive (run as administrator).

    python scanner/windows/compare.py [drive]

Prints timings, totals and the folders whose sizes differ the most.
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from mapache.windows.core.fs import disp  # noqa: E402
from mapache.windows.core.scan import DriveScan  # noqa: E402

GB = 1 << 30


def rust_scan(drive):
    exe = os.path.join(ROOT, "scanner", "windows", "target", "release", "mapache-scan.exe")
    t0 = time.perf_counter()
    r = subprocess.run([exe, drive], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(r.stderr.strip())
    data = json.loads(r.stdout)
    data["wall"] = time.perf_counter() - t0
    return data


def rust_totals(data):
    dirs = data["dirs"]
    totals = [d[1] for d in dirs]
    for i in range(len(dirs) - 1, 0, -1):
        totals[dirs[i][2]] += totals[i]
    return {dirs[i][0].lower().rstrip("\\"): totals[i] for i in range(len(dirs))}


def main():
    drive = (sys.argv[1] if len(sys.argv) > 1 else "C").rstrip(":\\").upper()
    print("Rust (MFT)...")
    rs = rust_scan(drive)
    print("Python (directory walk)...")
    py = DriveScan(drive + ":\\").run(progress=False)

    print(f"\n{'':12}{'Rust':>14}{'Python':>14}")
    print(f"{'time (s)':12}{rs['wall']:>14.2f}{py.elapsed:>14.2f}")
    print(f"{'files':12}{rs['files']:>14,}{py.files_count:>14,}")
    print(f"{'folders':12}{len(rs['dirs']):>14,}{py.dirs_count:>14,}")
    print(f"{'GB':12}{rs['bytes'] / GB:>14.2f}{py.scanned / GB:>14.2f}")
    print(f"{'cloud GB':12}{rs['cloud'] / GB:>14.2f}{py.cloud_bytes / GB:>14.2f}")
    print(f"{'denied':12}{'-':>14}{len(py.denied):>14,}")

    rt = rust_totals(rs)
    pt = {disp(p).lower().rstrip("\\"): v for p, v in py.total.items()}
    diffs = []
    for k, v in pt.items():
        if k in rt and k.count("\\") <= 3:
            diffs.append((abs(rt[k] - v), k, rt[k], v))
    diffs.sort(reverse=True)
    print("\nLargest differences (folders up to 3 levels deep):")
    for d, k, r, p in diffs[:15]:
        if d < 64 << 20:
            break
        print(f"  {r / GB:9.2f} GB vs {p / GB:9.2f} GB  {k}")
    missing = [k for k in pt if k not in rt]
    print(f"\nFolders seen by Python but not by Rust: {len(missing):,}")
    for k in sorted(missing, key=lambda k: -pt[k])[:5]:
        print(f"  {pt[k] / GB:9.2f} GB  {k}")


if __name__ == "__main__":
    main()
