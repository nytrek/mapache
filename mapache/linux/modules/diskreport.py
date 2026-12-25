"""Disk usage report: what is using space and where. Read-only."""
import contextlib
import io
import os
import textwrap

from ..core import inventory, mounts
from ..core.fs import is_under
from ..core.paths import CACHE, CONFIG, DATA, GB, HOME, MB, xdg_user_dir
from ..i18n import t
from ..ui import explorer, screen, selector
from ..ui.console import (
    BLU,
    CYN,
    GRN,
    GRY,
    MAG,
    RED,
    YEL,
    B,
    R,
    ago,
    bar,
    hs,
    meter,
    pad,
    safe,
    section,
    size_col,
    term_width,
    trunc,
    width,
)


def _base(p) -> str:
    return safe(os.path.basename(str(p).rstrip("/")) or str(p))


def _pct(part, whole) -> str:
    return f"{part * 100 / whole:5.1f}%" if whole > 0 else "    —"


# --- What to analyze ---

def choose_target(title: str):
    """Ask what to analyze. Returns a folder or None."""
    opts = [
        dict(key="home", label=t("disk.t_home", path=str(HOME)), desc=t("disk.t_home.desc"), enabled=True),
        dict(key="all", label=t("disk.t_all"), desc=t("disk.t_all.desc"), enabled=True),
        dict(key="path", label=t("disk.t_path"), desc=t("disk.t_path.desc"), enabled=True),
    ]
    choice = selector.menu(title, opts, t("disk.subtitle"))
    if choice == "home":
        return str(HOME)
    if choice == "all":
        return "/"
    if choice != "path":
        return None
    start = "~/"
    while True:  # a mistyped folder can be corrected instead of starting over
        raw = screen.ask_folder(title, t("disk.ask_path"), str(HOME), start)
        if raw is None:
            return None
        path = _folder(raw)
        if os.path.isdir(path):
            return path
        screen.message(title, t("disk.bad_path", path=path), YEL)
        start = raw


def _folder(raw: str) -> str:
    if raw == "~" or raw.startswith("~/"):
        raw = str(HOME) + raw[1:]  # the user's home, also under sudo
    return os.path.abspath(raw)


def resolve_path(raw: str):
    if not raw:
        return None
    p = _folder(raw)
    if not os.path.isdir(p):
        print(f"  {YEL}{t('disk.bad_path', path=safe(p))}{R}")
        return None
    return p


def _say(text: str, W: int, col: str = GRY, indent: str = "  "):
    """Plain text, wrapped to the window."""
    for i, line in enumerate(textwrap.wrap(text, max(30, W - len(indent) - 2))):
        print(f"{indent if i == 0 or indent.isspace() else ' ' * len(indent)}{col}{line}{R}")


# --- Disks ---

def report_disks(W):
    section(t("disk.disks"), W)
    for i, d in enumerate(mounts.disks()):
        if i:
            print()
        frac = d["used"] / d["total"] if d["total"] else 0
        col = RED if frac >= 0.9 else YEL if frac >= 0.75 else GRN
        where = safe(d["targets"][0]) + (f" {GRY}{t('disk.subvols', n=len(d['targets']) - 1)}{R}"
                                   if len(d["targets"]) > 1 else "")
        tags = [d["fs"]] + ([t("disk.encrypted")] if d["encrypted"] else []) \
            + ([t("disk.compressed_tag")] if d["compressed"] else [])
        print(f"  {B}{where}{R}  {GRY}{' · '.join(tags)}{R}")
        info = t("disk.totals", total=f"{B}{hs(d['total'])}{R}", used=f"{B}{hs(d['used'])}{R}",
                 free=f"{GRN}{B}{hs(d['free'])}{R}")
        print(f"  {meter(frac, max(8, min(40, W - width(info) - 12)), col)} {B}{frac * 100:3.0f}%{R}  {info}")
        print(f"  {GRY}{trunc(d['src'], W - 4)}{R}")


# --- Summary of this scan ---

def report_header(sc, W):
    section(t("disk.summary", root=safe(sc.root)), W)
    rate = sc.files_count / sc.elapsed if sc.elapsed else 0
    print("  " + t("disk.analyzed_line", size=f"{B}{hs(sc.scanned)}{R}", files=f"{sc.files_count:,}",
                   dirs=f"{sc.dirs_count:,}"))
    _say(f"{sc.elapsed:.1f}s · {rate:,.0f} {t('disk.files_per_s')} · {t('disk.engine', name=sc.engine)}", W)
    if sc.fallback:
        _say(t("scan.rust_failed", err=safe(sc.fallback)), W, YEL)
    d = mounts.disk_of(sc.root)
    if not d:
        return
    # Only what the scan found on this same filesystem can be compared with its "used" figure.
    on_fs = sc.scanned
    for other in mounts.disks():
        if other["src"] == d["src"]:  # its own subvolumes (/home, /var/cache…) are the same disk
            continue
        for target in other["targets"]:
            if target != sc.root and is_under(target, sc.root):
                on_fs -= sc.total.get(target, 0)
    gap = d["used"] - on_fs
    if sc.root == "/":
        if gap > GB:
            _say(t('disk.unaccounted', size=hs(gap)), W, YEL)
            _say(t('disk.unaccounted_why'), W, indent='    ')
    elif gap > GB:
        _say(t('disk.outside', size=hs(gap)), W, CYN)
        _say(t('disk.outside_hint'), W, indent='    ')
    if gap < -GB and d["compressed"]:
        _say(t('disk.compressed', size=hs(-gap), root=d['targets'][0]), W)


# --- Where the space goes ---

def _places():
    """(id, [paths]). Paths may nest: a nested place is subtracted from the one containing it."""
    xdg = {k: xdg_user_dir(k, *names) for k, names in {
        "DOWNLOAD": ("Downloads", "Descargas"), "DOCUMENTS": ("Documents", "Documentos"),
        "PICTURES": ("Pictures", "Imágenes", "Imagenes"), "VIDEOS": ("Videos", "Vídeos"),
        "MUSIC": ("Music", "Música", "Musica"), "DESKTOP": ("Desktop", "Escritorio")}.items()}
    return [
        ("other_sys", ["/"]),
        ("sys_programs", ["/usr", "/opt"]),
        ("boot", ["/boot", "/efi"]),
        ("pkg_cache", ["/var/cache/pacman/pkg"]),
        ("sys_cache", ["/var/cache"]),
        ("logs", ["/var/log"]),
        ("var_other", ["/var"]),
        ("swap", ["/swap", "/swapfile"]),
        ("root_home", ["/root"]),
        ("srv", ["/srv"]),
        ("home_other", ["/home"]),
        ("flatpak", ["/var/lib/flatpak", str(DATA / "flatpak")]),
        ("containers", ["/var/lib/docker", "/var/lib/containers", str(DATA / "containers"),
                        str(HOME / ".docker")]),
        ("vms", ["/var/lib/libvirt", str(HOME / "VirtualBox VMs"), str(DATA / "libvirt"),
                 str(DATA / "gnome-boxes"), str(HOME / "vmware"), str(DATA / "quickemu")]
         + inventory.virtualbox_vm_dirs()),  # registered VMs, wherever they live
        ("ai", ["/var/lib/ollama", "/usr/share/ollama", str(HOME / ".ollama"),
                str(CACHE / "huggingface"), str(HOME / ".lmstudio"), str(DATA / "nomic.ai")]),
        ("home", [str(HOME)]),
        ("downloads", [str(xdg["DOWNLOAD"])]),
        ("documents", [str(xdg["DOCUMENTS"])]),
        ("pictures", [str(xdg["PICTURES"])]),
        ("videos", [str(xdg["VIDEOS"])]),
        ("music", [str(xdg["MUSIC"])]),
        ("desktop", [str(xdg["DESKTOP"])]),
        ("app_cache", [str(CACHE)]),
        ("trash", [str(DATA / "Trash")]),
        ("app_data", [str(DATA), str(CONFIG), str(HOME / ".var" / "app"), str(HOME / ".mozilla"),
                      str(HOME / ".thunderbird")]),
        ("games", [str(DATA / "Steam"), str(HOME / "Games"), str(HOME / ".wine"),
                   str(HOME / ".var" / "app" / "com.valvesoftware.Steam"), str(DATA / "lutris"),
                   str(HOME / ".config" / "heroic")]),
        ("dev", [str(HOME / x) for x in (".cargo", ".rustup", ".npm", ".nvm", ".gradle", ".m2", "go",
                                          ".pyenv", ".conda", "miniconda3", "anaconda3", ".android",
                                          "Android", ".vscode", ".local/lib", ".bun", ".deno")]
                + [str(DATA / "uv"), str(DATA / "pnpm"), str(DATA / "JetBrains")]),
    ]


def compute_places(sc) -> list:
    """[(id, net bytes, [top sub-folders when the place is a "rest" bucket])], largest first."""
    entries, seen = [], set()
    top = os.path.realpath(sc.root)
    for pid, paths in _places():
        for p in paths:
            real = os.path.realpath(p)
            if not is_under(real, top):
                continue
            real = os.path.normpath(os.path.join(sc.root, os.path.relpath(real, top)))  # /home can be a link
            if real in seen:
                continue
            size = sc.size(real)
            if size is None:
                continue
            seen.add(real)
            entries.append((pid, real, size))
    net = {}
    for pid, p, size in entries:
        # subtract only the nearest nested places (deeper ones are already inside those)
        inner = [q for _, q, _ in entries if q != p and is_under(q, p)]
        direct = [q for q in inner if not any(r != q and is_under(q, r) for r in inner)]
        sub = sum(s for _, q, s in entries if q in direct)
        net[pid] = net.get(pid, 0) + max(0, size - sub)
    known = {p for _, p, _ in entries}
    out = []
    for pid, size in net.items():
        extras = []
        if pid in ("home", "other_sys"):  # "rest of ..." buckets: name what is in them
            root = next(p for q, p, _ in entries if q == pid)
            kids = [k for k in sc.children.get(root, ()) if k not in known
                    and not any(is_under(q, k) for q in known)]
            kids.sort(key=lambda k: -sc.total.get(k, 0))
            extras = [(_base(k), sc.total.get(k, 0)) for k in kids[:5] if sc.total.get(k, 0) >= 100 * MB]
        out.append((pid, size, extras))
    out.sort(key=lambda x: -x[1])
    return out


def report_places(sc, W):
    places = [p for p in compute_places(sc) if p[1] >= 10 * MB]
    if not places:
        return
    section(t("disk.places"), W)
    whole = max(sc.scanned, 1)
    lw = max(20, min(max(len(t(f"place.{p[0]}")) for p in places), W - 46))
    for pid, size, extras in places:
        label = t(f"place.{pid}")
        print(f"  {pad(label, lw)} {size_col(size, 10)} {GRY}{_pct(size, whole)}{R} "
              f"{bar(size / whole, 22, MAG)}")
        if extras:
            _say("  ·  ".join(f"{n} {hs(s)}".replace(" ", "\u00a0") for n, s in extras), W, indent="    ")


# --- Tree, types, files ---

def report_tree(sc, W):
    section(t("disk.tree"), W)
    total, children = sc.total, sc.children
    scanned = max(sc.scanned, 1)
    min_show = max(50 * MB, scanned * 0.002)
    expand = max(1 * GB, scanned * 0.02)
    limits = (14, 6, 4, 3)
    name_w = max(26, min(60, W - 46))

    def line(prefix, con, name, size):
        nw = max(10, name_w - len(prefix) - len(con))
        print(f"  {GRY}{prefix}{con}{R}{pad(name, nw)} {size_col(size, 10)} "
              f"{GRY}{size * 100 / scanned:5.1f}%{R} {bar(size / scanned)}")

    def walk(node, prefix, depth):
        kids = sorted(children.get(node, ()), key=lambda k: total.get(k, 0), reverse=True)
        shown = [k for k in kids[: limits[depth]] if total.get(k, 0) >= min_show]
        rest = total.get(node, 0) - sum(total[k] for k in shown)
        for idx, k in enumerate(shown):
            last = idx == len(shown) - 1 and rest < min_show
            line(prefix, "└─ " if last else "├─ ", _base(k), total[k])
            if depth + 1 < len(limits) and total[k] >= expand and children.get(k):
                walk(k, prefix + ("   " if last else "│  "), depth + 1)
        if rest >= min_show and shown:
            nw = max(10, name_w - len(prefix) - 3)
            print(f"  {GRY}{prefix}└─ {pad(t('disk.others'), nw)}{R} {size_col(rest, 10)}")

    print(f"  {B}{safe(sc.root)}{R}")
    walk(sc.root, "", 0)


CATEGORIES = [
    ("vm", "qcow2 vdi vmdk vhd vhdx img raw iso ova sav vmem vmsn nvram", MAG),
    ("video", "mp4 mkv avi mov wmv flv webm m4v ts mts 3gp", RED),
    ("image", "jpg jpeg png gif bmp webp heic tif tiff xcf psd cr2 nef arw dng svg ico", YEL),
    ("audio", "mp3 wav flac aac ogg m4a wma opus", GRN),
    ("archive", "zip rar 7z tar gz tgz xz bz2 zst lz4 cpio", CYN),
    ("capture", "pcap pcapng cap etl evtx", RED),
    ("gamedata", "pak vpk bundle assets resource resources bsa ba2 wad big ucas utoc cas", MAG),
    ("ai", "gguf safetensors ckpt pt pth onnx", BLU),
    ("program", "so a o elf appimage deb rpm pkg exe dll sys msi jar class apk xapk aab whl bin "
                "node rlib rmeta bc pdb", BLU),
    ("doc", "pdf doc docx xls xlsx ppt pptx odt ods txt csv md epub", GRN),
    ("code", "c h cpp cc rs go py pyc js ts tsx java kt rb php json jsonl xml yaml yml toml sh html css", GRN),
    ("cache", "tmp temp log cache dmp swp", GRY),
    ("db", "db sqlite sqlite3 ldb mdb", CYN),
]


def _category(ext: str, ext_to_cat: dict) -> str:
    if ext in ext_to_cat:
        return ext_to_cat[ext]
    if len(ext) == 3 and ext.isdigit():  # .001 .002 …: pieces of a split archive
        return "archive"
    return "other"


def report_types(sc, W):
    merged = sc.ext_totals()
    ext_to_cat = {}
    for cid, exts, _ in CATEGORIES:
        for x in exts.split():
            ext_to_cat.setdefault(x, cid)
    cats = {}
    for x, v in merged.items():
        cid = _category(x, ext_to_cat)
        cats[cid] = cats.get(cid, 0) + v
    colors = {cid: col for cid, _, col in CATEGORIES}
    section(t("disk.types"), W)
    scanned = max(sc.scanned, 1)
    rows = [(cid, size) for cid, size in sorted(cats.items(), key=lambda kv: kv[1], reverse=True)
            if size >= 10 * MB]
    lw = max((len(t("cat." + cid)) for cid, _ in rows), default=20)
    for cid, size in rows:
        col = colors.get(cid, GRY)
        print(f"  {col}■{R} {t('cat.' + cid):<{lw}} {size_col(size, 10)} {GRY}{size * 100 / scanned:5.1f}%{R} "
              f"{bar(size / scanned, 24, col)}")
    top_ext = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)[:10]
    print()
    _say(t("disk.top_ext") + "  " + "  ·  ".join(f".{safe(x) or t('disk.no_ext')} {hs(v)}".replace(" ", "\u00a0") for x, v in top_ext), W)


def report_files(sc, W, top):
    biggest = sc.top_files(top)
    if not biggest:
        return
    section(t("disk.top_files", n=len(biggest)), W)
    path_w = max(30, W - 16)
    for size, path in biggest:
        folder, name = os.path.split(safe(path))
        room = path_w - len(name) - 1
        folder = folder if folder.endswith(os.sep) else folder + os.sep
        shown = (trunc(folder, room) if room > 8 else "") + f"{B}{name}{R}"
        print(f"  {size_col(size, 10)}  {GRY}{shown}{R}")


# --- What is installed ---

def report_games(sc, W, top):
    games = [g for g in inventory.steam_games() if g["size"] >= 10 * MB]
    if not games:
        return
    played = [g for g in games if not g["tool"]]
    total = sum(g["size"] for g in games)
    section(t("disk.games", n=len(played), size=hs(total)), W)
    biggest = games[0]["size"] or 1
    nw = max(20, min(44, W - 56))
    for g in games[:top]:
        when = t("disk.games_tool") if g["tool"] else (
            t("disk.played", ago=ago(g["last_played"])) if g["last_played"] else t("disk.never_played"))
        print(f"  {pad(g['name'], nw)} {size_col(g['size'], 10)}  {bar(g['size'] / biggest, 16, MAG)}"
              f"  {GRY}{when}{R}")
    if len(games) > top:
        rest = games[top:]
        print(f"  {GRY}{t('disk.and_more', n=len(rest), size=hs(sum(g['size'] for g in rest)))}{R}")
    extra = []
    libs = inventory.steam_libraries()
    for sub, key in (("compatdata", "disk.proton"), ("shadercache", "disk.shaders")):
        s = sum(sc.size(str(lib / "steamapps" / sub)) or 0 for lib in libs)  # every library together
        if s >= 100 * MB:
            extra.append(t(key, size=hs(s)))
    if extra:
        print(f"  {GRY}{' · '.join(extra)}{R}")


def report_packages(W, top):
    pkgs = inventory.pacman_packages()
    if pkgs:
        total = sum(s for s, _ in pkgs)
        section(t("disk.packages", n=len(pkgs), size=hs(total)), W)
        biggest = pkgs[0][0] or 1
        nw = max(20, min(40, W - 40))
        cols = 2 if W >= 2 * (nw + 32) else 1
        shown = pkgs[: top * cols]
        cells = [f"{pad(n, nw)} {size_col(s, 10)} {bar(s / biggest, 10, BLU)}" for s, n in shown]
        for i in range(0, len(cells), cols):
            print("  " + "    ".join(cells[i:i + cols]))
        _say(t('disk.packages_hint'), W)
    apps = inventory.flatpak_list("app")
    runtimes = inventory.flatpak_list("runtime")
    if apps or runtimes:
        tot = sum(s for s, _, _ in apps) + sum(s for s, _, _ in runtimes)
        section(t("disk.flatpaks", n=len(apps), size=hs(tot)), W)
        nw = max(20, min(40, W - 40))
        biggest = max([s for s, _, _ in apps + runtimes] or [1]) or 1
        for s, name, app_id in apps[:top]:
            print(f"  {pad(name, nw)} {size_col(s, 10)} {bar(s / biggest, 16, CYN)}  {GRY}{safe(app_id)}{R}")
        if runtimes:
            print(f"  {GRY}{t('disk.flatpak_runtimes', n=len(runtimes), size=hs(sum(s for s, _, _ in runtimes)))}{R}")


def report_snapshots(W):
    snaps = inventory.snapshots()
    if not snaps:
        return
    section(t("disk.snapshots"), W)
    for path, n in snaps:
        if n is None:
            print(f"  {YEL}{t('disk.snap_noaccess', path=path)}{R}")
        else:
            print(f"  {t('disk.snap_count', n=f'{B}{n}{R}', path=path)}")
    _say(t('disk.snap_why'), W)


def report_denied(sc, admin, W):
    if not sc.denied:
        return
    section(t("disk.denied", n=f"{len(sc.denied):,}"), W)
    for p in sorted(sc.denied, key=len)[:5]:
        print(f"  {GRY}{trunc(str(p), W - 4)}{R}")
    if not admin:
        print(f"  {YEL}{t('disk.run_as_admin')}{R}")


# --- Entry points ---

def report(ctx, sc, top: int = 15):
    W = term_width()
    report_disks(W)
    report_header(sc, W)
    report_places(sc, W)
    report_tree(sc, W)
    report_types(sc, W)
    report_files(sc, W, top)
    report_games(sc, W, top)
    report_packages(W, top)
    report_snapshots(W)
    report_denied(sc, ctx.admin, W)


def run(ctx, root=None):
    """Full report. `root` None asks what to analyze (in a terminal) or uses the home folder."""
    if not screen.tui_supported():
        report(ctx, ctx.ensure_scan(root or str(HOME), exact=True))
        print(f"\n  {GRY}{t('disk.hint_clean')}{R}")
        return
    title = t("disk.title")
    with screen.AltScreen():
        root = root or choose_target(title)
        while root:
            sc = ctx.ensure_scan(root, exact=True)
            screen.progress(title, [t("disk.preparing")])
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                report(ctx, sc)
            key = screen.view(title, text.getvalue().splitlines(), info=f"{GRY}{trunc(str(root), 40)}{R}",
                              keys=t("keys.report"), extra=("e", "r"), topic="report")
            if key == "e":
                _browse(ctx, sc)  # then back to the report, up to date if something was deleted
            elif key == "r":
                ctx.invalidate()
            else:
                return


def _browse(ctx, sc):
    if explorer.explore(sc, dry=ctx.dry):
        ctx.invalidate()


def explore(ctx, root=None):
    """Scan and go straight to the interactive explorer."""
    if not screen.tui_supported():
        print(f"  {YEL}{t('exp.needs_tty')}{R}")
        return
    with screen.AltScreen():
        root = root or choose_target(t("exp.title"))
        if root:
            _browse(ctx, ctx.ensure_scan(root, exact=True))
