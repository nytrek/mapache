"""What is installed: pacman packages, Flatpak apps, Steam games, VMs and btrfs snapshots."""
import html
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import privs
from .paths import CONFIG, DATA, HOME

_UNITS = {"b": 1, "byte": 1, "bytes": 1,
          "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4,  # pacman (binary)
          "kb": 1000, "mb": 1000 ** 2, "gb": 1000 ** 3, "tb": 1000 ** 4}       # flatpak (SI)


def parse_size(text: str) -> int:
    m = re.match(r"\s*([\d.,]+)\s*([A-Za-z]+)", text or "")
    if not m:
        return 0
    try:
        num = float(m.group(1).replace(",", ""))
    except ValueError:
        return 0
    return int(num * _UNITS.get(m.group(2).lower(), 1))


def _run(cmd: list, timeout: int = 60) -> str:
    """stdout of a command in the C locale (stable number and unit formats), or ''."""
    exe = shutil.which(cmd[0])
    if not exe:
        return ""
    try:
        r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, errors="replace",
                           timeout=timeout, **privs.child_c())
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


# --- pacman ---

def pacman_packages() -> list:
    """[(installed size, name)] of every package, largest first."""
    out, name = [], None
    for line in _run(["pacman", "-Qi"]).splitlines():
        if line.startswith("Name "):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("Installed Size") and name:
            out.append((parse_size(line.split(":", 1)[1]), name))
            name = None
    return sorted(out, reverse=True)


# --- Flatpak ---

def flatpak_list(kind: str = "app") -> list:
    """[(size, name, app id)] for --app or --runtime, largest first."""
    out = []
    text = _run(["flatpak", "list", f"--{kind}", "--columns=name,application,size"])
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            out.append((parse_size(parts[2]), parts[0].strip() or parts[1].strip(), parts[1].strip()))
    return sorted(out, reverse=True)


# --- Steam ---

TOOL_NAMES = re.compile(r"^(Proton|Steam Linux Runtime|Steamworks Common|Steam Runtime)", re.I)


def steam_libraries() -> list:
    """Steam library folders (native and Flatpak installs), each once."""
    roots = [DATA / "Steam", HOME / ".steam" / "steam",
             HOME / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam"]
    libs, seen = [], set()

    def add(p: Path):
        if (p / "steamapps").is_dir():
            real = os.path.realpath(p)
            if real not in seen:
                seen.add(real)
                libs.append(Path(real))

    for r in roots:
        add(r)
    for lib in list(libs):
        for vdf in (lib / "steamapps" / "libraryfolders.vdf", lib / "config" / "libraryfolders.vdf"):
            try:
                text = vdf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                add(Path(m.group(1).replace("\\\\", "\\")))
    return libs


def _acf(text: str, key: str) -> str:
    m = re.search(rf'"{key}"\s+"([^"]*)"', text)
    return m.group(1) if m else ""


def _number(text: str) -> int:
    return int(text) if text.isascii() and text.isdigit() else 0


def steam_games() -> list:
    """[{name, size, last_played, tool, path}] of installed Steam apps, largest first."""
    games = []
    for lib in steam_libraries():
        for acf in (lib / "steamapps").glob("appmanifest_*.acf"):
            try:
                text = acf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            name = _acf(text, "name") or acf.stem
            size, last = _number(_acf(text, "SizeOnDisk")), _number(_acf(text, "LastPlayed"))
            folder = lib / "steamapps" / "common" / _acf(text, "installdir")
            games.append(dict(name=name, size=size, last_played=last,
                              tool=bool(TOOL_NAMES.match(name)), path=str(folder)))
    games.sort(key=lambda g: int(g["size"]), reverse=True)
    return games


# --- VirtualBox ---

def virtualbox_vm_dirs() -> list:
    """Folders of every VM registered in VirtualBox, wherever they live, plus its default folder."""
    out = []
    for cfg in (CONFIG / "VirtualBox" / "VirtualBox.xml", HOME / ".VirtualBox" / "VirtualBox.xml"):
        try:
            text = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found = [os.path.dirname(html.unescape(m)) for m in re.findall(r'<MachineEntry\b[^>]*\bsrc="([^"]+)"', text)]
        found += [html.unescape(m) for m in re.findall(r'\bdefaultMachineFolder="([^"]+)"', text)]
        for d in found:
            if not d:
                continue
            d = os.path.normpath(os.path.join(cfg.parent, d))  # VirtualBox allows relative paths
            if d not in out:
                out.append(d)
    return out


# --- btrfs snapshots ---

SNAPSHOT_DIRS = ("/.snapshots", "/home/.snapshots", "/timeshift-btrfs/snapshots")


def snapshots() -> list:
    """[(folder, count or None when unreadable)] of snapper/timeshift snapshot folders."""
    out = []
    for p in SNAPSHOT_DIRS:
        if not os.path.isdir(p):
            continue
        try:
            with privs.root():
                n = sum(1 for e in os.scandir(p) if e.is_dir(follow_symlinks=False))
        except OSError:
            n = None
        out.append((p, n))
    return out
