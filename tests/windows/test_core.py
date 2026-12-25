"""Windows tests: python tests/windows/test_core.py. Two need Windows paths and are skipped elsewhere."""
import atexit
import json
import os
import re
import string
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mapache.windows import i18n  # noqa: E402
from mapache.windows.core.ctx import Ctx  # noqa: E402
from mapache.windows.core.log import Log  # noqa: E402
from mapache.windows.core.model import BigFile, Item  # noqa: E402
from mapache.windows.core.scan import DriveScan  # noqa: E402
from mapache.windows.i18n import t  # noqa: E402
from mapache.windows.modules.cleaner import GROUPS  # noqa: E402
from mapache.windows.modules.cleaner.dups import find_duplicates, in_skipped_dir  # noqa: E402
from mapache.windows.modules.cleaner.vms import VBox, family  # noqa: E402
from mapache.windows.modules.diskreport import CATEGORIES  # noqa: E402
from mapache.windows.ui import selector  # noqa: E402

LOC = ROOT / "mapache" / "windows" / "locales"
PKG = ROOT / "mapache" / "windows"
_TMP = []


def _tmpdir() -> Path:
    """Temporary directory removed at exit."""
    d = Path(tempfile.mkdtemp(prefix="mapache_test_"))
    _TMP.append(d)
    return d


@atexit.register
def _cleanup():
    import shutil
    for d in _TMP:
        shutil.rmtree(d, ignore_errors=True)


def _load(lang):
    return json.loads((LOC / f"{lang}.json").read_text(encoding="utf-8"))


def _fields(s):
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


def used_keys() -> set:
    keys = set()
    for py in PKG.rglob("*.py"):
        src = py.read_text(encoding="utf-8")
        keys |= set(re.findall(r"\bt\(\s*[\"']([a-z_]+\.[a-z_.]+)[\"']", src))
        keys |= set(re.findall(r"[\"']((?:clean\.step|dl\.note)_[a-z]+)[\"']", src))
    from mapache.windows.app import MENU
    for k, _ in MENU:
        keys |= {f"menu.{k}", f"menu.{k}.desc"}
    keys |= {f"group.{g}" for g in GROUPS}
    keys |= {f"cat.{c}" for c, _, _ in CATEGORIES} | {"cat.other"}
    return keys


def test_locales_same_keys():
    es, en = _load("es"), _load("en")
    assert set(es) == set(en), set(es) ^ set(en)


def test_locales_same_placeholders():
    es, en = _load("es"), _load("en")
    bad = [k for k in es if _fields(es[k]) != _fields(en[k])]
    assert not bad, bad


def test_all_used_keys_exist():
    es = _load("es")
    missing = sorted(k for k in used_keys() if k not in es)
    assert not missing, missing


def test_translate_and_fallback():
    i18n.set_lang("en")
    assert i18n.t("ago.days", n=3) == "3 days ago"
    i18n.set_lang("es")
    assert i18n.t("ago.days", n=3) == "hace 3 días"
    assert i18n.t("does.not.exist") == "does.not.exist"


def test_scan_and_ctx():
    d = _tmpdir()
    (d / "a" / "b").mkdir(parents=True)
    (d / "a" / "b" / "f.bin").write_bytes(b"x" * 5000)
    (d / "a" / "g.txt").write_bytes(b"y" * 1000)
    (d / "p" / "node_modules" / "x" / "node_modules").mkdir(parents=True)
    sc = DriveScan(d, threads=4, big_min=4000).run(progress=False)
    assert sc.scanned == 6000
    assert sc.size(d / "a" / "b") == 5000
    assert len(sc.big) == 1
    assert [Path(p).name for p in sc.dirs_named("node_modules")] == ["node_modules"]
    ctx = Ctx(admin=False)
    ctx.scan = sc
    assert ctx.size(d / "a") == 6000
    ctx.claim(d / "a" / "b")
    assert ctx.claimed_by(d / "a" / "b" / "f.bin") and ctx.contains_claimed(d / "a")
    assert not ctx.claimed_by(d / "a")


def test_duplicates():
    d = _tmpdir()
    data = os.urandom(3 * 1024 * 1024)
    for name, content in [("a", data), ("b", data), ("c", data[:-1] + b"Z")]:
        (d / name).write_bytes(content)
    files = [BigFile(str(d / n), (d / n).stat().st_size, 0, i) for i, n in enumerate("abc")]
    groups = find_duplicates(files)
    assert [[Path(b.path).name for b in g] for g in groups] == [["a", "b"]]
    assert in_skipped_dir(r"C:\Users\x\.gradle\caches\lib.so")
    assert not in_skipped_dir(r"C:\Users\x\Downloads\game.nsp")
    # A launcher that is a byte-identical copy of a versioned binary is not a duplicate to delete
    assert in_skipped_dir(r"C:\Users\x\.local\bin\claude.exe")
    assert in_skipped_dir(r"C:\Program Files\App\big.dll")


def test_node_modules_only_user_projects():
    # node_modules under Program Files or editor extensions belong to installed programs
    from mapache.windows.core.fs import in_tool_dir
    assert in_tool_dir(r"C:\Program Files\nodejs")
    assert in_tool_dir(r"C:\Program Files (x86)\Microsoft Visual Studio\x\Webviews")
    assert in_tool_dir(r"C:\Users\x\.vscode\extensions\ext")
    assert in_tool_dir(r"C:\Users\x\AppData\Local\Programs\cursor\resources\app")
    assert not in_tool_dir(r"C:\Users\x\Documents\proyectos\web")


def test_old_project_with_a_deep_change():
    from mapache.windows.modules.cleaner.caches import _changed_since
    d = _tmpdir()
    deep = d / "src" / "app" / "ui" / "button"
    deep.mkdir(parents=True)
    (deep / "b.ts").write_text("x")
    limit = time.time() - 90 * 86400
    for f in d.rglob("*"):
        os.utime(f, (limit - 9e6, limit - 9e6))
    assert not _changed_since(d, limit)
    os.utime(deep / "b.ts")
    assert _changed_since(d, limit)


def test_temp_folder_must_look_like_one():
    from mapache.windows.modules.cleaner.caches import is_temp
    for ok in ("C:\\Users\\x\\AppData\\Local\\Temp", "D:\\Temp\\", "C:\\Users\\x\\AppData\\Local\\Temp\\2", "E:\\tmp"):
        assert is_temp(ok), ok
    for bad in ("D:\\", "C:\\Users\\x\\Documents", "C:\\Temp\\a\\b", "C:\\Templates"):
        assert not is_temp(bad), bad


def _orphan_disks(ok=True, users=None):
    from types import SimpleNamespace as NS

    from mapache.windows.modules.cleaner import vms
    d = _tmpdir()
    disks, cfg = d / "disks", d / "vm" / "work.vbox"
    for f in (disks / "work.vdi", disks / "loose.vdi", cfg):
        f.parent.mkdir(exist_ok=True)
        f.write_text("x")
    vm = dict(name="Work", uuid="1", cfg=str(cfg), disks=[str(disks / "work.vdi")], last=1.0, folder=str(cfg.parent), state="")
    ctx = Ctx(admin=False)
    ctx.scan = NS(big=[NS(path=str(f), mtime=1.0) for f in disks.iterdir()], size=lambda p: None)
    old, vms.VBox = vms.VBox, lambda: NS(exe="x", ok=ok, disks={}, vms=[vm])
    old_users = vms.USERS
    vms.USERS = users(d) if users else d / "nobody"
    try:
        return ctx, disks, [i.action.args[0][0] for i in vms.detect(ctx) if i.action.func is vms.del_paths]
    finally:
        vms.VBox, vms.USERS = old, old_users


def test_orphan_disk_next_to_one_in_use():
    ctx, disks, found = _orphan_disks()
    assert found == [disks / "loose.vdi"], found  # never the folder: it holds the disk of a registered VM
    assert ctx.contains_claimed(disks)


def test_disks_that_may_belong_to_someone_are_not_orphans():
    assert _orphan_disks(ok=False)[2] == []  # VirtualBox did not answer
    ctx, disks, found = _orphan_disks(users=lambda d: d)  # another account
    assert found == [] and ctx.contains_claimed(disks)


def test_nothing_precious_is_recommended():
    from mapache.windows.modules.cleaner import caches, system
    d = _tmpdir()
    (d / "Windows.old").mkdir()
    (d / "steamapps" / "downloading").mkdir(parents=True)
    old = system.SD, system.os.path.isdir, caches.steam_libs
    system.SD, caches.steam_libs = str(d), lambda: [d]
    system.os.path.isdir = lambda p: True if "Windows.old" in str(p) else old[1](p)
    try:
        items = system.detect(Ctx(admin=True)) + caches.steam_items(Ctx(admin=True))
    finally:
        system.SD, system.os.path.isdir, caches.steam_libs = old
    levels = {i.title: i.level for i in items}
    assert levels[t("sys.wold")] == "opt" and levels[t("cache.steam_junk")] == "opt", levels


def test_vbox_parsing():
    hdds = "UUID: 1\nLocation:  C:\\VMs\\k.vdi\nIn use by VMs: kali (UUID: 9)\n\nUUID: 2\nLocation: C:\\x\\o.vdi\n"
    disks = VBox.parse_hdds(hdds)
    assert len(disks) == 2
    vms = VBox.parse_vms('"kali 2025" {11111111-2222-3333-4444-555555555555}\n')
    assert vms == [("kali 2025", "11111111-2222-3333-4444-555555555555")]
    info = VBox.parse_machinereadable('CfgFile="C:\\VMs\\k.vbox"\nVMState="poweroff"\n'
                                      'VMStateChangeTime="2025-10-01T12:00:00.000000000"\n"SATA-0-0"="C:\\VMs\\k.vdi"\n')
    vm = VBox.make_vm("kali", "1", info)
    assert vm["disks"] == ["C:\\VMs\\k.vdi"] and vm["last"] > 0
    assert family("kali-linux-2025.3") == "kali" and family("Win11 Lab") == "windows"
    # --machinereadable escapes backslashes and quotes
    info = VBox.parse_machinereadable(r'CfgFile="C:\\VMs\\k k\\k.vbox"' + "\n" + r'name="a \"b\""' + "\n")
    assert info["CfgFile"] == r"C:\VMs\k k\k.vbox", info
    assert info["name"] == 'a "b"', info


def test_selector_render():
    i18n.set_lang("es")
    items = [Item("safe", "Papelera", 20 * 1024 ** 3, "rec", "nota", None, selected=True),
             Item("apps", "Unreal Engine 5.7", 26 * 1024 ** 3, "opt", "motor", None, admin=True)]
    rows = selector._build_rows(items)
    ir = [r for r, (k, _) in enumerate(rows) if k == "i"]
    frame = selector._render_list(items, items, rows, ir, 1, 0, 8, 100, False, "", "TEST", lambda g: g)
    plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", frame)
    assert "Unreal Engine 5.7" in plain and "motor" in plain
    # accent-insensitive search, sorting within each group
    more = items + [Item("safe", "Música vieja", 5, "opt", "", None), Item("safe", "Zeta", 50, "opt", "", None)]
    assert [i.title for i in selector._view(more, "musica", None)] == ["Música vieja"]
    by_size = selector._view(more, "", ("s", lambda it: -it.size))
    assert [i.title for i in by_size] == ["Papelera", "Zeta", "Música vieja", "Unreal Engine 5.7"]
    empty = selector._render_list(more, [], [], [], 0, 0, 8, 100, False, "", "T", lambda g: g, query="zzz")
    assert "zzz" in empty
    assert selector._parse_sel("1 3-4", 5) == {1, 3, 4} and selector._parse_sel("x", 5) is None
    menu = selector._render_menu("MAPACHE", "v", [dict(key="a", label="Uno", desc="d", enabled=True)], 0, 80, "")
    assert "Uno" in re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", menu)


def test_log_dry_run_does_not_delete():
    d = _tmpdir()
    f = d / "keep.txt"
    f.write_text("x")
    from mapache.windows.core.fs import rm
    log = Log(d / "t.log", dry=True)
    rm(f, log)
    log.close()
    assert f.exists()


# --- Programs ---

def test_uninstaller_plan():
    from mapache.windows.core.uninstaller import exe_from, plan, split_cmd
    assert split_cmd(r"C:\Program Files\App X\uninst.exe /S") == (r"C:\Program Files\App X\uninst.exe", "/S")
    assert split_cmd(r'"C:\A B\u.exe" --x') == (r"C:\A B\u.exe", "--x")
    assert exe_from(r'"C:\A\app.exe",0') == r"C:\A\app.exe"
    d = _tmpdir()
    (d / "My App").mkdir()
    inno, nsis, other = d / "My App" / "unins000.exe", d / "uninst.exe", d / "remove.exe"
    inno.write_bytes(b"MZ" + b"\0" * 100 + b"Inno Setup Setup Data")
    nsis.write_bytes(b"MZ" + b"\0" * 100 + b"Nullsoft.NSIS.exehead")
    other.write_bytes(b"MZ" + b"\0" * 100)
    m, cmd = plan({"UninstallString": str(inno)})  # path with spaces and no quotes
    assert m == "inno" and cmd.startswith(f'"{inno}"') and "/VERYSILENT" in cmd, cmd
    assert plan({"UninstallString": f'"{nsis}"'}) == ("nsis", f'"{nsis}" /S')
    assert plan({"UninstallString": str(other)})[0] == "interactive"
    assert plan({"UninstallString": str(other), "QuietUninstallString": f'"{other}" /quiet'}) == \
        ("quiet", f'"{other}" /quiet')
    assert plan({"UninstallString": "MsiExec.exe /I{1B257839-6CC3-4882-B2C2-E4C0E70B97EF}"}) == \
        ("msi", ["msiexec.exe", "/x", "{1B257839-6CC3-4882-B2C2-E4C0E70B97EF}", "/qn", "/norestart"])
    assert plan({"UninstallString": str(d / "gone.exe")})[0] == "missing"
    assert plan({})[0] == "none"


def test_userassist_and_prefetch_parsing():
    import codecs
    import struct

    from mapache.windows.modules.programs import lastuse
    ft = int((1_700_000_000 + lastuse.EPOCH_DIFF) * 1e7)
    data = bytearray(72)
    struct.pack_into("<I", data, 4, 7)
    struct.pack_into("<Q", data, 60, ft)
    path, last, count = lastuse.decode_userassist(codecs.encode(r"C:\Apps\x.exe", "rot13"), bytes(data))
    assert path == r"C:\Apps\x.exe" and count == 7 and abs(last - 1_700_000_000) < 1
    assert lastuse.expand_known(r"{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}\Steam\steam.exe").endswith(r"\Steam\steam.exe")
    # synthetic v30 (variant 2) .pf
    pf = bytearray(0x200)
    struct.pack_into("<I", pf, 0, 30)
    pf[4:8] = b"SCCA"
    pf[0x10:0x10 + 14] = "APP.EXE".encode("utf-16-le")
    struct.pack_into("<I", pf, 0x54, 0x12C)
    struct.pack_into("<2Q", pf, 0x80, ft, ft - 10 ** 7)
    struct.pack_into("<I", pf, 0xC8, 42)
    names = "\\VOLUME{01D9-ABC}\\WINDOWS\\SYSTEM32\\NTDLL.DLL\0\\VOLUME{01D9-ABC}\\PROGRAM FILES\\APP\\APP.EXE\0"
    raw = names.encode("utf-16-le")
    struct.pack_into("<2I", pf, 0x64, 0x100, len(raw))
    pf[0x100:0x100 + len(raw)] = raw
    info = lastuse.parse_prefetch(bytes(pf))
    assert info["exe"] == "APP.EXE" and info["count"] == 42 and len(info["runs"]) == 2
    assert info["path"] == r"\PROGRAM FILES\APP\APP.EXE", info["path"]
    if os.name == "nt":  # real round trip through ntdll: compress with Xpress Huffman, decompress as MAM
        import ctypes
        ntdll = ctypes.WinDLL("ntdll")
        src = bytes(pf) * 20
        ws, frag = ctypes.c_ulong(), ctypes.c_ulong()
        assert ntdll.RtlGetCompressionWorkSpaceSize(ctypes.c_ushort(4), ctypes.byref(ws), ctypes.byref(frag)) == 0
        work = ctypes.create_string_buffer(ws.value)
        out = ctypes.create_string_buffer(len(src) * 2)
        size = ctypes.c_ulong()
        assert ntdll.RtlCompressBuffer(ctypes.c_ushort(4), src, ctypes.c_ulong(len(src)), out,
                                       ctypes.c_ulong(len(out)), ctypes.c_ulong(4096), ctypes.byref(size), work) == 0
        mam = b"MAM\x04" + struct.pack("<I", len(src)) + out.raw[:size.value]
        assert lastuse.mam_decompress(mam) == src


def test_lnk_parsing():
    import struct

    from mapache.windows.core.lnk import LNK_CLSID, parse_lnk
    target = "C:\\Program Files\\App\\app.exe"
    base = target.encode("latin-1") + b"\0"
    li = struct.pack("<7I", 28 + len(base) + 1, 0x1C, 1, 0, 28, 0, 28 + len(base)) + base + b"\0"
    hdr = bytearray(0x4C)
    struct.pack_into("<I", hdr, 0, 0x4C)
    hdr[4:20] = LNK_CLSID
    struct.pack_into("<I", hdr, 0x14, 0x2)
    assert parse_lnk(bytes(hdr) + li) == (target, "")
    assert parse_lnk(b"garbage") == (None, "")
    args = "-ec SQBFAFgA"
    strings = b"".join(struct.pack("<H", len(x)) + x.encode("utf-16-le") for x in ("a name", args))
    struct.pack_into("<I", hdr, 0x14, 0x2 | 0x4 | 0x20 | 0x80)
    full = bytes(hdr) + li + strings
    assert parse_lnk(full) == (target, args)
    struct.pack_into("<I", hdr, 0x14, 0xFF)
    for n in range(len(full)):  # cut anywhere: never an exception
        parse_lnk(full[:n])
        parse_lnk((bytes(hdr) + li + strings)[:n])


def test_program_filters_and_leftover_names():
    from types import SimpleNamespace as NS

    from mapache.windows.modules.programs.inventory import critical_kind, is_system_entry
    from mapache.windows.modules.programs.leftovers import Context, norm
    assert is_system_entry({"DisplayName": "Security Update for Windows (KB5034441)"})
    assert is_system_entry({"DisplayName": "x", "SystemComponent": "1"})
    assert not is_system_entry({"DisplayName": "Discord"})
    assert critical_kind("Microsoft Visual C++ 2015-2022 Redistributable (x64)") == "runtime"
    assert critical_kind("Easy Anti-Cheat") == "anticheat" and critical_kind("Discord") == ""
    assert norm("Mozilla Firefox (x64 es-MX) 128.0.1") == "mozillafirefox"
    assert norm("Python 3.12.8 (64-bit)") == "python"

    def prog(i, name, pub="", loc=""):
        return NS(id=i, name=name, publisher=pub, location=loc)
    ff = prog("1", "Mozilla Firefox (x64 es-MX)", "Mozilla", r"C:\Program Files\Mozilla Firefox")
    py12, py14 = prog("2", "Python 3.12.8 (64-bit)"), prog("3", "Python 3.14.3 (64-bit)")
    c = Context(ff, [ff, py12, py14])
    assert c.is_mine("Firefox") and c.is_mine("Mozilla Firefox") and not c.is_mine("Mozilla")
    # Roaming\Python is shared by every Python version
    assert not Context(py12, [py12, py14]).is_mine("Python")
    # A folder named after the publisher (e.g. Program Files\Epic Games, which holds all Epic games)
    # is not a leftover of the launcher
    epic = prog("4", "Epic Games Launcher", "Epic Games, Inc.", r"C:\Program Files (x86)\Epic Games")
    ce = Context(epic, [epic], protected=[r"C:\Program Files\Epic Games\Fortnite"])
    assert not ce.is_mine("Epic Games") and ce.is_mine("EpicGamesLauncher")
    assert not ce.safe_folder(r"C:\Program Files\Epic Games")
    # A generic install subfolder ("Apps") must not match unrelated folders such as AppData\Local\Apps
    cap = prog("5", "CapCut", "Bytedance Pte. Ltd.", r"C:\Users\x\AppData\Local\CapCut\Apps")
    cc = Context(cap, [cap], protected=[])
    assert not cc.is_mine("Apps") and cc.is_mine("CapCut")
    assert not cc.safe_folder(r"C:\Users\x\AppData\Local\Apps")
    assert not cc.safe_folder(r"C:\Users\x\AppData\Local\Packages")
    # Programs installed inside another program's folder
    apo = prog("6", "Equalizer APO", "", r"C:\Program Files\EqualizerAPO")
    peace = prog("7", "Peace", "", r"C:\Program Files\EqualizerAPO\config")
    ca = Context(apo, [apo, peace], protected=[])
    assert ca.points_here(r"C:\Program Files\EqualizerAPO\Editor.exe")
    assert not ca.points_here(r"C:\Program Files\EqualizerAPO\config\Peace.exe")
    assert Context(peace, [apo, peace], protected=[]).inside_other
    eos = prog("8", "Epic Online Services", "Epic Games, Inc.")
    ce2 = Context(epic, [epic, eos], protected=[])
    assert ce2.points_here(r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\EpicGamesLauncher.exe")
    assert not ce2.points_here(r"C:\Program Files (x86)\Epic Games\Epic Online Services\service\EOS.exe")
    # A program named like its publisher still recognizes its own folder
    notion = prog("9", "Notion 4.18.0", "Notion Labs, Inc", r"C:\Users\x\AppData\Local\Programs\Notion")
    assert Context(notion, [notion], protected=[]).is_mine("Notion")
    assert c.points_here(r"C:\Program Files\Mozilla Firefox\firefox.exe")
    assert not c.points_here(r"C:\Program Files\Mozilla Maintenance Service\x.exe")


# --- Audit ---

def _audit(ps=None, reg=None, **kw):
    from mapache.windows.modules.audit.checks import run_all
    from mapache.windows.modules.audit.facts import Facts
    f = Facts(admin=kw.pop("admin", True), ps=ps or {}, reg=reg or {}, files=kw.pop("files", {}), dma=kw.pop("dma", None))
    f.hiber_size, f.dumps, f.startup_files, f.recent = kw.pop("hiber", 0), kw.pop("dumps", []), [], []
    return {r.id: r for r in run_all(f)}


def test_audit_runs_on_empty_facts():
    from mapache.windows.modules.audit.checks import CATEGORIES, score
    i18n.set_lang("es")
    res = _audit()
    assert len(res) >= 45 and all(r.status in ("pass", "warn", "fail", "info", "unknown") for r in res.values())
    assert {r.cat for r in res.values()} <= set(CATEGORIES)
    total, per = score(list(res.values()))
    assert total is None or 0 <= total <= 100
    for r in res.values():  # every check has title, why and fix in both languages
        for lang in ("es", "en"):
            for part in ("title", "why", "fix"):
                assert f"audit.{r.id}.{part}" in _load(lang), (lang, r.id, part)


def test_audit_rules():
    from mapache.windows.core.paths import WIN
    lsa =r"HKLM\SYSTEM\CurrentControlSet\Control\Lsa"
    res = _audit(ps={"blshell": 2}, reg={
        r"HKLM\SOFTWARE\Policies\Microsoft\Windows NT\DNSClient": {"EnableMulticast": 0},
        r"HKLM\SYSTEM\CurrentControlSet\Control\SecurityProviders\WDigest": {"UseLogonCredential": 1},
        lsa: {"RunAsPPL": 1},
        r"HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management": {"ClearPageFileAtShutdown": 0},
        r"HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\sethc.exe":
            {"Debugger": r"C:\Windows\System32\cmd.exe"},
        r"HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\DeviceCensus.exe":
            {"Debugger": r"%windir%\System32\taskkill.exe"},
        r"HKLM\SYSTEM\CurrentControlSet\Services\BadSvc": {"ImagePath": r"C:\Program Files\Bad App\svc.exe",
                                                            "Type": 16, "Start": 2},
    }, files={str(WIN / "System32" / "drivers" / "etc" / "hosts"): "0.0.0.0 vortex.data.microsoft.com\n"
                                                                   "127.0.0.1 definitionupdates.microsoft.com\n"},
        dumps=[(r"C:\Windows\LiveKernelReports\WATCHDOG.dmp", 5 * 1024 ** 3)])
    assert res["bitlocker"].status == "fail"
    assert res["llmnr"].status == "pass" and res["wdigest"].status == "fail" and res["lsa_ppl"].status == "pass"
    # without BitLocker, memory artifacts weigh more
    assert res["dumps_present"].status == "fail" and res["dumps_present"].weight > 1
    assert res["ifeo"].status == "fail" and len(res["ifeo"].items) == 2  # sethc debugger = classic backdoor
    assert res["unquoted"].status == "warn"
    assert res["hosts"].status == "fail"  # blocks Defender updates


def test_audit_helpers():
    from mapache.windows.modules.audit.checks.defender import classify_exclusions
    from mapache.windows.modules.audit.checks.persistence import LOLBIN, is_unquoted, parse_hosts
    sus, every = classify_exclusions([r"C:\Users\x\AppData\Roaming\game", r"D:\Tools\burp"], ["powershell.exe"], [".exe"])
    assert len(every) == 4 and len(sus) == 3
    assert LOLBIN.search("powershell -w hidden -enc SQBFAFgA")
    assert LOLBIN.search(r"mshta.exe http://x/a.hta") and LOLBIN.search(r"regsvr32 /s /i:http://x/a.sct scrobj.dll")
    assert not LOLBIN.search(r'"C:\Program Files (x86)\Steam\steam.exe" -silent')
    assert is_unquoted(r"C:\Program Files\ExitLag\ExitLagPmService.exe")
    assert not is_unquoted(r'"C:\Program Files\A B\x.exe"') and not is_unquoted(r"C:\Windows\system32\svchost.exe -k x")
    assert parse_hosts("# c\n127.0.0.1 a b\n") == [("127.0.0.1", "a"), ("127.0.0.1", "b")]


def test_audit_is_not_fooled():
    import struct

    from mapache.windows.core.lnk import LNK_CLSID
    from mapache.windows.core.paths import USERS
    from mapache.windows.modules.audit.checks import crypto, network, persistence
    from mapache.windows.modules.audit.facts import Facts, batches
    for cmd in ("powershell -ec SQBFAFgA", "powershell -win hidden -f a.ps1", "pwsh /enco AAAA",
                '"C:\\Windows\\System32\\cmd.exe" /c powershell -f x.ps1'):
        assert persistence.LOLBIN.search(cmd), cmd
    assert not persistence.LOLBIN.search(r"powershell -ExecutionPolicy Bypass -File C:\x.ps1")
    assert persistence.resolve_exe("\\??\\" + str(USERS / "evil.exe")) == str(USERS / "evil.exe")
    assert not persistence.SECURITY_DOMAINS.search("www.reset.example")
    assert persistence.SECURITY_DOMAINS.search("update.eset.com")
    # a startup shortcut that hides the command in its arguments
    base, args = b"C:\\Windows\\System32\\powershell.exe\0", "-enc SQBFAFgA"
    hdr = bytearray(0x4C)
    struct.pack_into("<I", hdr, 0, 0x4C)
    hdr[4:20] = LNK_CLSID
    struct.pack_into("<I", hdr, 0x14, 0x2 | 0x20 | 0x80)
    info = struct.pack("<7I", 28 + len(base) + 1, 0x1C, 1, 0, 28, 0, 28 + len(base)) + base + b"\0"
    lnk = _tmpdir() / "a.lnk"
    lnk.write_bytes(bytes(hdr) + info + struct.pack("<H", len(args)) + args.encode("utf-16-le"))
    f = Facts(admin=True, reg={})
    f.startup_files = [str(lnk)]
    assert persistence.run_entries(f).status == "fail"
    # an empty list is an answer; a missing or failed one is not
    empty = Facts(admin=True, ps={"tpm": None, "rootcerts": None, "wmi": None}, reg={})
    assert [crypto.tpm(empty).status, persistence.rootcerts(empty).status, persistence.wmi(empty).status] == \
        ["fail", "pass", "pass"]
    empty.admin = False
    assert persistence.wmi(empty).status == "unknown" and crypto.tpm(Facts(True, reg={})).status == "unknown"
    ts = r"HKLM\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
    local = r"HKLM\SYSTEM\CurrentControlSet\Control\Terminal Server"
    assert network.rdp(Facts(True, reg={local: {"fDenyTSConnections": 1}})).status == "pass"
    assert network.rdp(Facts(True, reg={local: {"fDenyTSConnections": 1}, ts: {"fDenyTSConnections": 0}})).status == "fail"
    paths = [f"C:\\folder\\{i}.dll" for i in range(500)]
    parts = batches(paths, 2000)
    assert [x for part in parts for x in part] == paths and all(len(json.dumps(x)) <= 2000 for x in parts)


def test_odd_input_does_not_crash():
    from mapache.windows import config
    from mapache.windows.modules.harden.engine import FirewallOn
    from mapache.windows.modules.optimize.rules import PROTECT
    from mapache.windows.ui.selector import _parse_sel
    assert _parse_sel("²", 5) is None and _parse_sel("2-99999999999", 5) == {2, 3, 4, 5}
    old, config.CFG = config.CFG, _tmpdir() / "config.json"
    try:
        config.CFG.write_text("[]")
        assert config.load() == {}
    finally:
        config.CFG = old
    assert not PROTECT.search("Preset Manager") and PROTECT.search("ESET Security") and PROTECT.search("AVGUI.exe")
    assert FirewallOn().revert({"profiles": None}, None) is False


# --- Hardening ---

def test_harden_apply_and_undo_roundtrip():
    import mapache.windows.modules.harden as harden
    from mapache.windows.modules.harden import engine
    from mapache.windows.modules.harden.rules import Rule
    store = {"a": None, "b": 7}

    class Fake(engine.Action):  # in-memory action, does not touch the registry
        kind = "fake"

        def __init__(self, key="a", value=1):
            self.key, self.value = key, value

        def params(self):
            return dict(key=self.key, value=self.value)

        def read(self):
            return {"value": store[self.key]}

        def is_applied(self, state=None):
            return (state or self.read())["value"] == self.value

        def apply(self, log):
            store[self.key] = self.value
            return True

        def revert(self, before, log):
            store[self.key] = before["value"]
            return True

    engine.KINDS["fake"] = Fake
    d = _tmpdir()
    old = harden.snapshot_path
    harden.snapshot_path = lambda *a: d / "snap.json"
    try:
        log = Log(d / "h.log", dry=False)
        rule = Rule("t.fake", "basic", "low", lambda: [])
        snap = harden.apply_rules(Ctx(admin=True), [(rule, [Fake("a", 1), Fake("b", 2), Fake("b", 2)])], log)
        assert store == {"a": 1, "b": 2} and len(snap["changes"]) == 2  # the third one was already applied
        saved = json.loads((d / "snap.json").read_text(encoding="utf-8"))
        assert saved["changes"][0]["before"] == {"value": None}
        ok, bad = harden.revert_snapshot(d / "snap.json", saved, log)
        log.close()
        assert (ok, bad) == (2, 0) and store == {"a": None, "b": 7}  # back to the exact previous state
        assert json.loads((d / "snap.json").read_text(encoding="utf-8"))["reverted"] is True
    finally:
        harden.snapshot_path = old
        del engine.KINDS["fake"]


def test_harden_rules_are_sane():
    from mapache.windows.modules.audit.checks import REGISTRY, run_all  # noqa: F401
    from mapache.windows.modules.harden.engine import MpPref, RegValue, from_dict
    from mapache.windows.modules.harden.rules import BY_ID, GUIDES, LEVELS, RULES
    es, en = _load("es"), _load("en")
    for r in RULES:
        assert r.level in LEVELS and r.risk in ("low", "medium", "high")
        for part in ("title", "desc", "breaks"):
            assert f"harden.{r.id}.{part}" in es and f"harden.{r.id}.{part}" in en, (r.id, part)
    for g in GUIDES:
        assert f"harden.guide.{g}.steps" in es
    # never disable Defender
    for r in RULES:
        try:
            acts = r.build()
        except Exception:
            continue
        for a in acts:
            assert not (isinstance(a, MpPref) and a.param.lower().startswith("disable")), r.id
    # every `harden` id referenced by the audit exists (or is a guide)
    guided = {"crypto.bitlocker_pin", "def.review_exclusions"}
    for cid, cat, w, refs, harden_id, fn in REGISTRY:
        assert not harden_id or harden_id in BY_ID or harden_id in guided, (cid, harden_id)
    # snapshots are reverted from JSON
    a = RegValue("HKLM", r"SYSTEM\X", "UseLogonCredential", "REG_DWORD", 0, default=0)
    b = from_dict(json.loads(json.dumps(a.to_dict())))
    assert b.to_dict() == a.to_dict() and b.is_applied({"exists": False})
    assert not RegValue("HKLM", r"X", "EnableMulticast", "REG_DWORD", 0).is_applied({"exists": False})
    # `accept`: an equal or stricter value counts as applied
    tel = from_dict(json.loads(json.dumps(RegValue("HKLM", r"X", "AllowTelemetry", "REG_DWORD", 1, accept=[0]).to_dict())))
    assert tel.is_applied({"exists": True, "value": 0}) and not tel.is_applied({"exists": True, "value": 3})


# --- Privacy ---

def test_privacy_rules_are_sane():
    from mapache.windows.modules.harden.engine import MpPref, RegValue
    from mapache.windows.modules.privacy import PRIVACY
    from mapache.windows.modules.privacy import rules as pr
    es, en = _load("es"), _load("en")
    for r in pr.RULES:
        assert r.level in pr.LEVELS and r.risk in ("low", "medium", "high")
        for part in ("title", "desc", "breaks"):
            assert f"privacy.{r.id}.{part}" in es and f"privacy.{r.id}.{part}" in en, (r.id, part)
    for g in pr.GUIDES:
        assert f"privacy.guide.{g}.steps" in es and f"privacy.guide.{g}.title" in en
    # privacy only writes registry values, never Defender
    old = pr.browsers
    pr.browsers = lambda: ["chrome", "edge", "brave", "firefox"]
    try:
        for r in pr.RULES:
            acts = r.build()
            assert acts, r.id
            assert all(isinstance(a, RegValue) and not isinstance(a, MpPref) for a in acts), r.id
        # each browser gets its own policy key
        paths = {a.path for a in pr.web_webrtc()}
        assert paths == set(pr.CHROMIUM.values())  # Firefox has no equivalent policy
        # policy names that chrome://policy reports as unknown, deprecated or ignored
        names = {(a.path, a.name) for r in pr.RULES for a in r.build()}
        assert not any(n == "WebRtcIPHandlingPolicy" or n.startswith("PrivacySandbox") for _, n in names)
        assert (pr.CHROMIUM["edge"], "WebRtcLocalhostIpHandling") in names
        assert (pr.CHROMIUM["chrome"], "MetricsReportingEnabled") not in names
        assert any(a.path.endswith("DNSOverHTTPS") for a in pr.web_doh())
        pr.browsers = lambda: []
        assert not pr.RULES[[r.id for r in pr.RULES].index("web.telemetry")].is_available()
    finally:
        pr.browsers = old
    # suite texts fall back to harden.*
    from mapache.windows.i18n import t
    assert PRIVACY.tx("title") == t("privacy.title") != t("harden.title")
    assert "privacy.need_admin" not in es and PRIVACY.tx("need_admin") == t("harden.need_admin")


# --- Optimize ---

def test_optimize_rules_and_actions():
    from mapache.windows.modules.harden.engine import from_dict
    from mapache.windows.modules.harden.rules import Rule
    from mapache.windows.modules.optimize import OPTIMIZE
    from mapache.windows.modules.optimize import rules as orl
    from mapache.windows.modules.optimize.actions import DISABLED_HEX, PowerPlan, StartupOff, TaskOff
    es, en = _load("es"), _load("en")
    for r in orl.RULES:
        assert r.level in orl.LEVELS
        for part in ("title", "desc", "breaks"):
            assert f"optimize.{r.id}.{part}" in es and f"optimize.{r.id}.{part}" in en, (r.id, part)
    for lvl in ("startup", "tasks"):
        assert f"optimize.{lvl}.breaks" in es and f"optimize.level_{lvl}" in en
    for g in orl.GUIDES:
        assert f"optimize.guide.{g}.steps" in es and f"optimize.guide.{g}.title" in en
    # StartupApproved: odd first byte = disabled
    a = StartupOff("HKCU", r"Software\X\StartupApproved\Run", "Spotify")
    assert a.is_applied({"exists": True, "type": "REG_BINARY", "value": "03000000ac29e5091305dd01"})
    assert not a.is_applied({"exists": True, "type": "REG_BINARY", "value": "020000000000000000000000"})
    assert not a.is_applied({"exists": False}) and a.value == DISABLED_HEX
    # all actions survive a JSON round trip
    for act in (a, TaskOff(r"\Vendor\Updater"), PowerPlan("b", avoid="a")):
        b = from_dict(json.loads(json.dumps(act.to_dict())))
        assert type(b) is type(act) and b.to_dict() == act.to_dict()
    # with `avoid`, any plan other than Power saver counts as applied
    p = PowerPlan("balanced", avoid="saver")
    assert p.is_applied({"active": "atlas"}) and not p.is_applied({"active": "saver"})
    # never security software or browser updaters; disabled tasks are skipped
    tasks = [{"Path": "\\", "Name": "GoogleUpdaterTaskSystem", "State": "Ready", "Exec": "updater.exe"},
             {"Path": "\\", "Name": "MicrosoftEdgeUpdateTaskMachineUA", "State": "Ready"},
             {"Path": r"\Malwarebytes" + "\\", "Name": "Scan", "State": "Ready"},
             {"Path": "\\", "Name": "OldThing", "State": "Disabled"},
             {"Path": r"\NVIDIA" + "\\", "Name": "NVIDIA App SelfUpdate", "State": "Ready", "Exec": "nv.exe"},
             {"Path": "\\", "Name": "BlueStacksHelper", "State": "Ready", "Exec": "bs.exe"},
             # disabling a VPN watchdog can leak DNS outside the tunnel
             {"Path": "\\", "Name": "Proton VPN NRPT watchdog", "State": "Ready", "Exec": "ProtonVPN.exe"}]
    got = {c[1]: c[3] for c in orl.task_candidates(tasks)}
    assert got == {"NVIDIA App SelfUpdate": True, "BlueStacksHelper": False}, got
    # dynamic rules: literal title and the group's shared "may break" text
    dyn = Rule("startup:HKCU:Run:Steam", "startup", "low", lambda: [a], title="Steam", note="steam.exe -silent")
    OPTIMIZE.by_id[dyn.id] = dyn
    assert OPTIMIZE.title(dyn.id) == "Steam"
    assert OPTIMIZE.breaks(dyn) == OPTIMIZE.breaks(Rule("x", "startup", "low", list, title="y"))
    assert "Defender" not in [r.title for r in orl.startup_rules()]
    # updaters show the patching warning
    upd = Rule("task:x", "tasks", "medium", list, title="Vendor Update")
    assert OPTIMIZE.breaks(upd) == _load("es")["optimize.tasks.breaks_medium"]
    assert OPTIMIZE.breaks(Rule("task:y", "tasks", "low", list, title="y")) == _load("es")["optimize.tasks.breaks"]
    # the user SID is stripped from displayed task names
    assert orl.clean_name("OneDrive Reporting Task-S-1-5-21-1-22-333-1005") == "OneDrive Reporting Task"
    assert orl.clean_name("BlueStacksHelper_nxt") == "BlueStacksHelper_nxt"


def test_registry_names_are_case_insensitive():
    """Registry value names are case-insensitive."""
    from mapache.windows.core.winreg_util import CIDict
    d = CIDict({"NoDriveTypeAutorun": 255})
    assert d.get("NoDriveTypeAutoRun") == 255 and "nodrivetypeautorun" in d and d["NODRIVETYPEAUTORUN"] == 255
    d["NoDriveTypeAutoRun"] = 1  # same name with different casing is not duplicated
    assert len(d) == 1 and d.get("nodrivetypeautorun") == 1
    pol = r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\Explorer"
    assert _audit(reg={pol: {"NoDriveTypeAutorun": 255}})["autorun"].status == "pass"


# --- MFT scanner ---

def test_mft_scan_load_and_fallback():
    import mapache.windows.core.scan as sc
    data = {"root": "C:\\", "files": 3, "bytes": 700, "cloud": 5,
            "dirs": [["C:\\", 0, -1], ["C:\\Users", 100, 0], ["C:\\Users\\a", 600, 1]],
            "big": [["C:\\Users\\a\\big.iso", 600, 1700000000, 1600000000]],
            "top": [[600, "C:\\Users\\a\\big.iso"], [100, "C:\\Users\\x.txt"]],
            "exts": {"iso": 600, "txt": 100}}
    s = sc.MftScan("C:\\")
    s.load(data)
    s._aggregate()
    assert s.size("C:\\Users") == 700 and s.size("C:\\Users\\a") == 600 and s.scanned == 700
    assert s.files_count == 3 and s.cloud_bytes == 5 and s.dirs_count == 3
    assert s.top_files(1)[0] == (600, "\\\\?\\C:\\Users\\a\\big.iso")
    assert s.big[0].path == "\\\\?\\C:\\Users\\a\\big.iso" and s.ext_totals()["iso"] == 600
    assert s.children[s.root] == ["\\\\?\\C:\\Users"]
    try:
        sc.MftScan("D:\\").load(data)
        raise AssertionError("a scan of another drive must be rejected")
    except ValueError:
        pass
    # Without admin, or if the scanner fails, the directory walk is used
    d = _tmpdir()
    (d / "f.bin").write_bytes(b"x" * 10)
    assert sc.scan_drive(str(d), admin=False, progress=False).engine == "walk"
    old = sc.MftScan.run
    sc.MftScan.run = lambda self, progress=True: (_ for _ in ()).throw(OSError("boom"))
    try:
        assert sc.scan_drive(str(d), admin=True, progress=False).engine == "walk"
    finally:
        sc.MftScan.run = old


def test_personal_files_are_never_preselected():
    from types import SimpleNamespace as NS

    from mapache.windows.core.fs import disp, path_size
    from mapache.windows.modules.cleaner import downloads, dups
    d = _tmpdir()
    a, b = d / "a.mkv", d / "b.mkv"
    for f in (a, b):
        f.write_bytes(b"x" * 5000)
    big = [BigFile(str(f), 5000, 0, i) for i, f in enumerate((a, b))]
    ctx = NS(scan=NS(big=big), claimed_by=lambda p: False, contains_claimed=lambda p: False, claim=lambda p: None)
    old = dups.USERS, dups.in_skipped_dir
    dups.USERS, dups.in_skipped_dir = d, lambda p: False
    try:
        found = dups.detect(ctx)
    finally:
        dups.USERS, dups.in_skipped_dir = old
    assert [i.level for i in found] == ["opt"]
    (d / "Downloads" / "game").mkdir(parents=True)
    (d / "Downloads" / "game.zip").write_bytes(b"x")
    ctx.size = lambda p: 2 << 30 if disp(p).endswith(".zip") else path_size(p)
    old = downloads.user_dirs
    downloads.user_dirs = lambda: [d]
    try:
        found = downloads.detect(ctx)
    finally:
        downloads.user_dirs = old
    assert [(i.title, i.level) for i in found] == [("game.zip", "opt")]


def test_never_deletes_the_folder_it_runs_from():
    from mapache.windows.core import fs
    d = _tmpdir()
    own = d / "onefile_1" / "mapache" / "windows" / "core"
    own.mkdir(parents=True)
    (d / "junk").mkdir()
    old, fs.__file__ = fs.__file__, str(own / "fs.py")
    log = Log(d.parent / f"{d.name}.log", dry=False)
    try:
        fs.clear_contents(d, log)
    finally:
        fs.__file__ = old
        log.close()
        os.remove(log.path)
    assert own.is_dir() and not (d / "junk").exists()


def test_undo_only_touches_known_settings():
    from mapache.windows.modules import harden
    from mapache.windows.modules.harden import engine
    from mapache.windows.modules.optimize import OPTIMIZE
    from mapache.windows.modules.optimize.actions import StartupOff
    d, calls = _tmpdir(), []
    run_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
    evil = engine.RegValue("HKLM", run_key, "x", "REG_SZ", "1")
    good = engine.RegValue("HKLM", r"SOFTWARE\Policies\Microsoft\Windows NT\DNSClient", "EnableMulticast", "REG_DWORD", 0)
    snap = {"changes": [{"rule": "x", "ok": True, "action": a.to_dict(),
                         "before": {"exists": True, "type": "REG_SZ", "value": "evil.exe"}} for a in (evil, good)]}
    old, engine.run_cmd = engine.run_cmd, lambda cmd, log, **kw: calls.append(cmd) or 0
    log = Log(d / "u.log", dry=False)
    try:
        assert harden.revert_snapshot(d / "s.json", snap, log) == (1, 1)
    finally:
        engine.run_cmd = old
        log.close()
    assert len(calls) == 1 and "EnableMulticast" in calls[0], calls
    assert not harden.is_ours(StartupOff("HKLM", run_key, "x"), OPTIMIZE)
    approved = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
    assert harden.is_ours(StartupOff("HKCU", approved, "x"), OPTIMIZE)
    for suite in (harden.HARDEN, OPTIMIZE):
        for rule in suite.rules:
            assert all(harden.is_ours(engine.from_dict(a.to_dict()), suite) for a in rule.build()), rule.id


def test_links_are_not_emptied():
    import subprocess

    from mapache.windows.core.fs import clear_contents
    d = _tmpdir()
    (d / "real").mkdir()
    (d / "real" / "keep.txt").write_text("x")
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(d / "cache"), str(d / "real")], check=True, capture_output=True)
    else:
        (d / "cache").symlink_to(d / "real")
    log = Log(d / "l.log", dry=False)
    assert not clear_contents(d / "cache", log)
    log.close()
    assert (d / "real" / "keep.txt").exists()


def test_old_windows_does_not_reach_other_folders():
    if os.name != "nt":
        return
    import subprocess

    from mapache.windows.core.proc import powershell
    from mapache.windows.modules.cleaner.system import del_windows_old
    d = _tmpdir()
    (d / "Users").mkdir()
    (d / "Users" / "keep.txt").write_text("x")
    (d / "Windows.old").mkdir()
    link = str(d / "Windows.old" / "Documents and Settings")
    subprocess.run(["cmd", "/c", "mklink", "/J", link, str(d / "Users")], check=True, capture_output=True)

    def acl():
        ps = "Get-Acl -LiteralPath $env:MAPACHE_P | Format-List Owner,Sddl"
        return [powershell(ps, env={"MAPACHE_P": str(p)}).stdout for p in (d / "Users", d / "Users" / "keep.txt")]
    before = acl()
    log = Log(d / "w.log", dry=False)
    del_windows_old(str(d / "Windows.old"), log)
    log.close()
    assert "Owner" in before[0], before
    assert (d / "Users" / "keep.txt").exists(), "deleted through the junction"
    assert acl() == before, ("permissions changed through the junction", before, acl())
    assert not (d / "Windows.old").exists()


def test_system_text_cannot_control_the_terminal():
    from mapache.windows.ui.console import safe, trunc
    assert "\x1b" not in safe("a\x1b]52;c;x\x07") and "\x1b" not in trunc("a\x1b[2Jb", 50)


def test_system_powershell_modules_still_load():
    if os.name != "nt":
        return
    from mapache.windows.core.proc import powershell
    names = "Get-ScheduledTask,Get-NetFirewallProfile,Get-MpPreference,Get-WindowsOptionalFeature,Get-AppxPackage"
    out = powershell(f"(Get-Command {names}).Count; $env:PSModulePath").stdout.split()
    assert out[0] == "5" and "Users" not in "".join(out[1:]), out


def test_leaves_the_current_folder():
    from mapache.windows.core.elevate import leave_current_dir
    old = os.getcwd()
    try:
        leave_current_dir()
        if os.name == "nt":
            assert os.path.isfile("reg.exe"), os.getcwd()
    finally:
        os.chdir(old)


NEEDS_WINDOWS = {"test_program_filters_and_leftover_names", "test_mft_scan_load_and_fallback"}


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            if os.name != "nt" and name in NEEDS_WINDOWS:
                print(f"skip  {name}")
                continue
            try:
                fn()
                print(f"ok    {name}")
            except Exception as e:  # import errors count as failures too
                fails += 1
                print(f"FAIL  {name}: {type(e).__name__}: {e}")
    sys.exit(1 if fails else 0)
