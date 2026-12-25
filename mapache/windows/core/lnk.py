"""Resolve the target of a .lnk file (MS-SHLLINK) without COM.

Only the LinkInfo local path is used; advertised MSI shortcuts return None.
"""
import struct

from .fs import lp

HAS_ID_LIST, HAS_LINK_INFO, HAS_ARGUMENTS, IS_UNICODE = 0x1, 0x2, 0x20, 0x80
LNK_CLSID = bytes.fromhex("0114020000000000c000000000000046")


def _cstr(data: bytes, off: int, wide: bool) -> str:
    if wide:
        end = off
        while end + 1 < len(data) and data[end:end + 2] != b"\0\0":
            end += 2
        return data[off:end].decode("utf-16-le", errors="replace")
    end = data.find(b"\0", off)
    raw = data[off:end if end >= 0 else len(data)]
    try:
        return raw.decode("mbcs")
    except (LookupError, UnicodeDecodeError):  # "mbcs" only exists on Windows
        return raw.decode("latin-1")


def _target(data: bytes, off: int):
    if off + 28 > len(data):
        return None
    size, hsize, liflags, _vol, base_off, _net, suffix_off = struct.unpack_from("<7I", data, off)
    if not liflags & 1 or off + size > len(data):  # VolumeIDAndLocalBasePath
        return None
    if hsize >= 0x24:
        base_u, suffix_u = struct.unpack_from("<2I", data, off + 28)
        if base_u:
            return _cstr(data, off + base_u, True) + (_cstr(data, off + suffix_u, True) if suffix_u else "")
    return _cstr(data, off + base_off, False) + (_cstr(data, off + suffix_off, False) if suffix_off else "")


def _arguments(data: bytes, off: int, flags: int) -> str:
    """Command line arguments, the fourth of the optional strings after LinkInfo."""
    char = 2 if flags & IS_UNICODE else 1
    for flag in (0x4, 0x8, 0x10, HAS_ARGUMENTS):  # name, relative path, working folder, arguments
        if not flags & flag:
            continue
        n = struct.unpack_from("<H", data, off)[0] * char
        if flag == HAS_ARGUMENTS:
            return data[off + 2:off + 2 + n].decode("utf-16-le" if char == 2 else "latin-1", errors="replace")
        off += 2 + n
    return ""


def parse_lnk(data: bytes):
    """(target or None, arguments). (None, "") for a damaged file."""
    if len(data) < 0x4C or data[:4] != b"\x4c\0\0\0" or data[4:20] != LNK_CLSID:
        return None, ""
    try:
        flags = struct.unpack_from("<I", data, 0x14)[0]
        off = 0x4C
        if flags & HAS_ID_LIST:
            off += 2 + struct.unpack_from("<H", data, off)[0]
        target = None
        if flags & HAS_LINK_INFO:
            target = _target(data, off)
            off += struct.unpack_from("<I", data, off)[0]
        return target, _arguments(data, off, flags)
    except struct.error:
        return None, ""


def read_lnk(path) -> tuple:
    try:
        with open(lp(path), "rb") as f:
            return parse_lnk(f.read(1024 * 1024))
    except OSError:
        return None, ""


def lnk_target(path):
    return read_lnk(path)[0]
