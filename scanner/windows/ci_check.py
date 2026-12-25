"""Smoke test for CI: run the built scanner on this machine's C: drive and sanity-check its output.

Proves mapache-scan reads a real NTFS volume that is not the developer's. Exit code 2 (needs admin)
is tolerated so the job does not fail on a runner without raw-volume access.
"""
import json
import os
import subprocess
import sys

EXE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "target", "release", "mapache-scan.exe")

r = subprocess.run([EXE, "C"], capture_output=True)
if r.returncode == 2:
    print("skipped: no raw-volume access (not elevated)")
    sys.exit(0)
if r.returncode != 0:
    sys.exit(f"scanner failed ({r.returncode}): {r.stderr.decode('utf-8', 'replace')[:300]}")

data = json.loads(r.stdout.decode("utf-8"))
assert data["root"].upper().startswith("C:"), data["root"]
assert data["files"] > 1000, data["files"]
assert data["bytes"] > (1 << 30), data["bytes"]
assert len(data["dirs"]) > 10 and data["dirs"][0][2] == -1
assert all(d[2] < i for i, d in enumerate(data["dirs"]) if d[2] >= 0), "parent must come before child"
print(f"ok: {data['files']:,} files, {data['bytes'] / (1 << 30):.1f} GB, {len(data['dirs']):,} folders")
