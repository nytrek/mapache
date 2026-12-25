"""pacman and Flatpak packages: what can be removed, what must not, and what a removal takes along."""
import glob
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import privs
from .inventory import _run, parse_size
from .paths import HOME, IS_ROOT

PACMAN_LOG = "/var/log/pacman.log"

# Never offered, and a removal that would take one of these along is refused: without them the
# system may not boot, log in, show a desktop, reach the network or install packages again.
PROTECTED = re.compile(r"""^(
    base | base-devel | filesystem | glibc | coreutils | util-linux | shadow | pam | sudo | opendoas | polkit.*
  | systemd.* | dbus.* | pacman.* | .*-keyring | .*-mirrorlist | archlinux-.* | cachyos-.* | chwd
  | linux | linux-(cachyos|lts|zen|hardened|rt|firmware|headers|api).* | .*-ucode | (sof|alsa)-firmware
  | mkinitcpio.* | dracut.* | booster | grub.* | refind.* | limine.* | efibootmgr | efitools | plymouth.*
  | btrfs-progs | cryptsetup | lvm2 | mdadm | dmraid | device-mapper | e2fsprogs | xfsprogs | f2fs-tools
  | dosfstools | jfsutils | nilfs-utils | snapper.* | snap-pac
  | networkmanager.* | modemmanager | wpa_supplicant | iwd | dhcpcd | netctl | wireless-regdb | bluez.*
  | mesa | mesa-git | .*nvidia.* | vulkan-(radeon|intel|nouveau|icd-loader).* | xf86-.* | libva-.*
  | xorg-(server|xwayland|xinit).* | wayland | uwsm | xdg-desktop-portal.*
  | hyprland.* | caelestia-.* | quickshell.* | sway | niri.* | plasma-(desktop|workspace) | kwin.*
  | gnome-(shell|session) | mutter | cinnamon | xfce4-session | cosmic-(session|comp)
  | sddm.* | gdm.* | lightdm.* | greetd.* | ly
  | pipewire.* | wireplumber | alsa-.* | bash | fish | zsh | python | openssl | ca-certificates.*
)$""", re.X)


def running_kernel() -> str:
    try:
        with open(f"/usr/lib/modules/{os.uname().release}/pkgbase", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def is_protected(name: str) -> bool:
    return bool(PROTECTED.match(name)) or (bool(name) and name == running_kernel())


# --- pacman ---

@dataclass
class Package:
    name: str
    version: str = ""
    desc: str = ""
    size: int = 0
    installed: float = 0.0  # last install or upgrade
    provides: list = field(default_factory=list)
    foreign: bool = False  # AUR or local
    desktop: bool = False  # ships a launcher


def _date(text: str) -> float:
    try:
        return time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return 0.0


def parse_qi(text: str) -> list:
    """Packages from `LC_ALL=C pacman -Qi`."""
    out, p = [], None
    for line in text.splitlines():
        if not line or line[0].isspace() or " : " not in line:
            continue  # continuation lines (optional dependencies)
        k, _, v = line.partition(" : ")
        k, v = k.strip(), v.strip()
        # The field order changes between pacman versions: "Name" is not always the first one.
        if k == "Name":
            p = Package(v)
            out.append(p)
        elif p is None:
            continue
        elif k == "Version":
            p.version = v
        elif k == "Description":
            p.desc = v
        elif k == "Provides" and v != "None":
            p.provides = [re.split(r"[<>=]", x)[0] for x in v.split()]
        elif k == "Installed Size":
            p.size = parse_size(v)
        elif k == "Install Date":
            p.installed = _date(v)
    return out


def read_all() -> tuple:
    """({name: Package}, chosen, orphans): everything installed, and what nothing else needs.

    The queries are independent and each one takes a while, so they run at the same time.
    """
    launchers = glob.glob("/usr/share/applications/*.desktop")
    queries = [["pacman", "-Qi"], ["pacman", "-Qmq"], ["pacman", "-Qettq"], ["pacman", "-Qdtq"]]
    with ThreadPoolExecutor(5) as pool:
        owners = pool.submit(_owners, launchers)
        info, foreign, chosen, orphans = pool.map(_run, queries)
    pkgs = {p.name: p for p in parse_qi(info)}
    for n in foreign.split():
        if n in pkgs:
            pkgs[n].foreign = True
    for n in owners.result():
        if n in pkgs:
            pkgs[n].desktop = True

    def pick(names: str) -> list:
        return [pkgs[n] for n in names.split() if n in pkgs and not is_protected(n)]
    return pkgs, pick(chosen), pick(orphans)


def _owners(files: list) -> set:
    """Packages owning these files. pacman fails if some file has no owner, but still lists the rest."""
    if not files:
        return set()
    try:
        r = subprocess.run(["pacman", "-Qqo", "--", *files], capture_output=True, text=True, timeout=60,
                           **privs.child_c())
    except (OSError, subprocess.SubprocessError):
        return set()
    return set(r.stdout.split())


def removal_plan(names: list) -> tuple:
    """([(name, size)], error): everything `pacman -Rns names` would remove. Changes nothing."""
    try:
        # -n and --print cannot go together; -Rs takes exactly the same packages.
        r = subprocess.run(["pacman", "-Rs", "--print", "--print-format", "%n %s", "--", *names],
                           capture_output=True, text=True, timeout=60, **privs.child_c())
    except (OSError, subprocess.SubprocessError) as e:
        return [], str(e)
    if r.returncode != 0:
        return [], (r.stderr or r.stdout).strip() or f"exit {r.returncode}"
    plan = []
    for line in r.stdout.splitlines():
        name, _, size = line.rpartition(" ")
        if name and size.isdigit():
            plan.append((name, int(size)))
    missing = set(names) - {n for n, _ in plan}
    if missing:  # never go ahead with a plan that was not understood
        return [], "pacman --print: " + ", ".join(sorted(missing))
    return plan, ""


def removal_cmd(names: list) -> list:
    return ([] if IS_ROOT else ["sudo"]) + ["pacman", "-Rns", "--noconfirm", "--", *names]


def removed_packages() -> dict:
    """{name: "YYYY-MM-DD"} of the last removal of each package in pacman's log."""
    out = {}
    try:
        with open(PACMAN_LOG, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"\[(\d{4}-\d\d-\d\d)[^\]]*\] \[ALPM\] removed (\S+) \(", line)
                if m:
                    out[m.group(2)] = m.group(1)
    except OSError:
        pass
    return out


# --- Flatpak ---

def flatpak_apps() -> list | None:
    """[{id, name, version, size, scope}], or None when Flatpak cannot be asked."""
    if not shutil.which("flatpak"):
        return []
    try:
        r = subprocess.run(["flatpak", "list", "--app",
                            "--columns=application,name,version,size,installation"],
                           capture_output=True, text=True, timeout=60, **privs.child_c())
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    out = []
    for line in r.stdout.splitlines():
        c = line.split("\t")
        if len(c) == 5:
            out.append(dict(id=c[0], name=c[1] or c[0], version=c[2], size=parse_size(c[3]), scope=c[4]))
    return out


def flatpak_remove_cmd(app: dict) -> list:
    where = "--user" if app["scope"] == "user" else \
        "--system" if app["scope"] == "system" else f"--installation={app['scope']}"
    return ["flatpak", "uninstall", "-y", where, app["id"]]


# --- Leftovers of removed programs ---

_SUFFIX = re.compile(r"-(bin|git|appimage|stable|beta|nightly|desktop|electron|marketplace)$")


def base_name(name: str) -> str:
    """Comparable name of a package or folder: 'vscodium-bin' and 'VSCodium' are the same."""
    s = name.lower()
    while _SUFFIX.search(s):
        s = _SUFFIX.sub("", s)
    return re.sub(r"[^a-z0-9]", "", s)


# Shared by many programs, or not tied to the package of the same name.
SHARED_DIRS = {"applications", "autostart", "fonts", "icons", "themes", "systemd", "dconf", "gtk30", "gtk40",
               "pulse", "pipewire", "trash", "keyrings", "containers", "flatpak", "mime", "menus", "mozilla",
               "mapache", "git", "environmentd", "fontconfig", "nvidia", "python", "sounds", "backgrounds"}


def _still_there(base: str, folder: str) -> bool:
    """True if a command with that name exists: the program may be installed some other way."""
    path = os.pathsep.join([os.environ.get("PATH", ""), "/usr/local/bin", "/opt/bin",
                            str(HOME / ".local/bin"), str(HOME / ".cargo/bin"), str(HOME / "go/bin")])
    return any(shutil.which(n, path=path) for n in {base, folder.lower(), folder})


def match_leftovers(folders: list, removed: dict, present: set) -> list:
    """[(folder, package, date)]: folders named like a package that was removed and is not back.

    The proof is pacman's own log. A folder that merely looks unknown is never offered.
    """
    gone = {}
    for pkg, date in removed.items():
        b = base_name(pkg)
        if len(b) >= 3 and b not in present and b not in SHARED_DIRS:
            if b not in gone or date > gone[b][1]:
                gone[b] = (pkg, date)
    return [(f, *gone[base_name(f)]) for f in folders if base_name(f) in gone]


def config_leftovers(pkgs: dict, flatpaks: list, roots: list) -> list:
    """[(path, package, date)] of settings and data of programs removed with pacman."""
    present = {base_name(n) for p in pkgs.values() for n in (p.name, *p.provides)}
    for a in flatpaks:
        present |= {base_name(a["name"]), base_name(a["id"].rsplit(".", 1)[-1])}
    removed, out = removed_packages(), []
    for root in roots:
        try:
            names = [e.name for e in os.scandir(root) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for name, pkg, date in match_leftovers(sorted(names), removed, present):
            if not _still_there(base_name(name), name):
                out.append((os.path.join(root, name), pkg, date))
    return out


def flatpak_leftovers(flatpaks: list) -> list:
    """Data folders in ~/.var/app whose app is not installed."""
    ids = {a["id"] for a in flatpaks}
    root = HOME / ".var" / "app"
    try:
        return sorted(e.path for e in os.scandir(root)
                      if e.is_dir(follow_symlinks=False) and e.name.count(".") >= 2 and e.name not in ids)
    except OSError:
        return []
