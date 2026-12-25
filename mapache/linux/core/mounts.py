"""Mounted filesystems: real disks versus virtual, network and FUSE ones."""
import os

# Filesystems that live on a local disk. Everything else (proc, tmpfs, overlay,
# nfs, cifs, fuse.sshfs, the flatpak portal...) is never walked by the disk scan.
REAL_FS = {"ext2", "ext3", "ext4", "btrfs", "xfs", "f2fs", "zfs", "bcachefs", "jfs", "nilfs2",
           "reiserfs", "vfat", "exfat", "ntfs", "ntfs3", "fuseblk"}


def _unescape(s: str) -> str:
    return s.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def mounts() -> list:
    """[(source, target, fstype, options)] from /proc/self/mounts."""
    out = []
    try:
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.rstrip("\n").split(" ")
                if len(parts) >= 4:
                    out.append((_unescape(parts[0]), _unescape(parts[1]), parts[2], parts[3]))
    except OSError:
        pass
    return out


def skip_mountpoints() -> set:
    """Mountpoints a disk scan must not enter (virtual, network and FUSE filesystems)."""
    return {target for _, target, fs, _ in mounts() if fs not in REAL_FS and target != "/"}


def disks() -> list:
    """One entry per real filesystem; btrfs subvolumes of the same device are merged."""
    seen: dict[str, dict] = {}
    for src, target, fs, opts in mounts():
        if fs not in REAL_FS:
            continue
        if src in seen:
            seen[src]["targets"].append(target)
            continue
        try:
            st = os.statvfs(target)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        if total == 0:
            continue
        seen[src] = dict(
            src=src, fs=fs, targets=[target], total=total,
            used=(st.f_blocks - st.f_bfree) * st.f_frsize,
            free=st.f_bavail * st.f_frsize,
            compressed="compress" in opts,
            encrypted=src.startswith("/dev/mapper/luks") or "crypt" in src,
        )
    # the filesystem holding "/" first, then by size
    return sorted(seen.values(), key=lambda d: ("/" not in d["targets"], -d["total"]))


def disk_of(path: str):
    """The disks() entry whose filesystem contains `path` (longest matching mountpoint)."""
    best, best_len = None, -1
    path = os.path.abspath(path)
    for d in disks():
        for target in d["targets"]:
            if (path == target or path.startswith(target.rstrip("/") + "/")) and len(target) > best_len:
                best, best_len = d, len(target)
    return best
