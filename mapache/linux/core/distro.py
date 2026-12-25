"""Distro and package-manager detection."""
import shutil

_INFO = None


def os_release() -> dict:
    data = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    k, _, v = line.partition("=")
                    data[k.strip()] = v.strip().strip('"')
    except OSError:
        pass
    return data


# Package managers we know how to drive, most specific first.
_MANAGERS = [
    ("pacman", "pacman"),
    ("apt", "apt-get"),
    ("dnf", "dnf"),
    ("zypper", "zypper"),
]


def pkg_manager():
    for name, exe in _MANAGERS:
        if shutil.which(exe):
            return name
    return None


def info() -> dict:
    global _INFO
    if _INFO is None:
        rel = os_release()
        _INFO = {
            "id": rel.get("ID", "linux"),
            "name": rel.get("PRETTY_NAME") or rel.get("NAME") or "Linux",
            "like": rel.get("ID_LIKE", ""),
            "pkg": pkg_manager(),
        }
    return _INFO


def is_arch() -> bool:
    i = info()
    return (i["pkg"] == "pacman"
            or i["id"] in ("arch", "cachyos", "manjaro", "endeavouros", "garuda")
            or "arch" in i["like"])
