"""Safe cleanup: trash, tool caches, browsers, Electron apps, shader caches, Steam, thumbnails."""
import os
import time
from functools import partial
from pathlib import Path

from ...core.fs import clear_contents, clear_paths, del_paths, exists, in_tool_dir, is_under
from ...core.model import Item
from ...core.paths import CACHE, CONFIG, DATA, DAY, HOME, MB, TRASH
from ...core.proc import run_cmd, which
from ...i18n import t
from .common import cache_item

G = "safe"


class Collector:
    """Builds cache items and remembers which folders were already offered."""

    def __init__(self, ctx):
        self.ctx, self.items, self.used = ctx, [], []

    def add(self, title, paths, level, note, action=None, order=50):
        # A cache that is a symlink lives somewhere else: never followed, so never offered.
        paths = [Path(p) for p in paths if exists(p) and not os.path.islink(p)]
        self.used += paths
        self.items += cache_item(self.ctx, G, title, paths, level, note, action=action, order=order)

    def covered(self, p) -> bool:
        return any(is_under(p, u) or is_under(u, p) for u in self.used)


# --- Trash ---

def empty_trash(log):
    for sub in ("files", "info", "expunged"):
        d = TRASH / sub
        if exists(d):
            clear_contents(d, log)


def trash(col: Collector):
    if (TRASH / "files").is_dir():
        col.add(t("cache.trash"), [TRASH / "files", TRASH / "info", TRASH / "expunged"], "opt",
                t("cache.trash_note"), action=empty_trash, order=99)
        for it in col.items[-1:]:
            it.personal = True


# --- Package-manager download caches ---

def _tool_then_clear(cmd: list, paths, log):
    if which(cmd[0]):
        run_cmd(cmd, log)
    clear_paths(paths, log)


def tools(col: Collector):
    pip = [CACHE / "pip"]
    col.add(t("cache.pip"), pip, "rec", t("cache.pip_note"),
            action=partial(_tool_then_clear, ["pip", "cache", "purge"], pip))
    uv = [CACHE / "uv"]
    col.add(t("cache.uv"), uv, "rec", t("cache.uv_note"),
            action=partial(_tool_then_clear, ["uv", "cache", "clean"], uv))
    npm = [HOME / ".npm" / "_cacache", CACHE / "npm"]
    col.add(t("cache.npm"), npm, "rec", t("cache.npm_note"),
            action=partial(_tool_then_clear, ["npm", "cache", "clean", "--force"], npm))
    col.add(t("cache.yarn"), [CACHE / "yarn"], "opt", t("cache.yarn_note"))
    col.add(t("cache.aur"), [CACHE / "yay", CACHE / "paru"], "rec", t("cache.aur_note"))
    col.add(t("cache.gradle"), [HOME / ".gradle" / "caches"], "opt", t("cache.gradle_note"))
    col.add(t("cache.cargo"), [HOME / ".cargo" / "registry" / "cache"], "opt", t("cache.cargo_note"))
    col.add(t("cache.go"), [HOME / "go" / "pkg" / "mod" / "cache" / "download"], "opt", t("cache.go_note"))


# --- Browsers ---
CHROMIUM = [
    ("Chrome", "google-chrome"),
    ("Chromium", "chromium"),
    ("Brave", "BraveSoftware/Brave-Browser"),
    ("Vivaldi", "vivaldi"),
    ("Opera", "opera"),
    ("Edge", "microsoft-edge"),
]
PROFILE_CACHES = ["Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache",
                  "DawnWebGPUCache"]
ROOT_CACHES = ["ShaderCache", "GrShaderCache", "GraphiteDawnCache"]
FIREFOX_CACHES = ["cache2", "startupCache", "shader-cache"]


def _subdirs(p: Path) -> list:
    try:
        return [d for d in p.iterdir() if d.is_dir() and not d.is_symlink()]
    except OSError:
        return []


def _chromium_profiles(cfg: Path) -> list:
    return [d for d in _subdirs(cfg)
            if d.name in ("Default", "Guest Profile", "System Profile") or d.name.startswith("Profile ")]


def browsers(col: Collector):
    for label, sub in CHROMIUM:
        cfg = CONFIG / sub
        paths = [CACHE / sub] + [cfg / c for c in ROOT_CACHES]
        paths += [prof / c for prof in _chromium_profiles(cfg) for c in PROFILE_CACHES]
        col.add(t("cache.browser", name=label), paths, "rec", t("cache.browser_note"))
        # Not a cache in spite of its name: what websites keep to work without a connection.
        col.add(t("cache.offline", name=label), [prof / "Service Worker/CacheStorage" for prof in _chromium_profiles(cfg)],
                "opt", t("cache.offline_note"))
    ff = [prof / c for prof in _subdirs(CACHE / "mozilla" / "firefox") for c in FIREFOX_CACHES]
    col.add(t("cache.browser", name="Firefox"), ff, "rec", t("cache.browser_note"))


# --- Electron / Chromium-based apps (Discord, VS Code, Slack, Spotify UI...) ---
ELECTRON_CACHES = ["Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache",
                   "DawnWebGPUCache", "CachedData", "CachedExtensionVSIXs", "Crashpad"]
SKIP_CONFIG = {sub.split("/")[0] for _, sub in CHROMIUM} | {"mapache"}


def electron_apps(col: Collector):
    for d in sorted(_subdirs(CONFIG), key=lambda p: p.name.casefold()):
        if d.name in SKIP_CONFIG:
            continue
        paths = [d / c for c in ELECTRON_CACHES if (d / c).is_dir()]
        if paths:
            col.add(t("cache.app", name=d.name), paths, "rec", t("cache.app_note", name=d.name))


# --- Media apps ---

def media(col: Collector):
    col.add(t("cache.spotify"), [CACHE / "spotify"], "opt", t("cache.spotify_note"))


# --- Shaders, thumbnails ---

def graphics(col: Collector):
    col.add(t("cache.thumbnails"), [CACHE / "thumbnails"], "rec", t("cache.thumbnails_note"))
    col.add(t("cache.shaders"),
            [CACHE / "mesa_shader_cache", CACHE / "mesa_shader_cache_db", CACHE / "nvidia" / "GLCache",
             CACHE / "radv_builtin_shaders", CACHE / "nv_shader_cache"],
            "rec", t("cache.shaders_note"))


# --- Steam ---

def steam_roots() -> list:
    roots = []
    for cand in (DATA / "Steam", HOME / ".steam" / "steam"):
        if cand.exists() and all(os.path.realpath(cand) != os.path.realpath(r) for r in roots):
            roots.append(cand)
    return roots


def steam(col: Collector):
    roots = steam_roots()
    col.add(t("cache.steam_junk"), [r / "steamapps" / d for r in roots for d in ("downloading", "temp")],
            "opt", t("cache.steam_junk_note"))
    col.add(t("cache.steam_shaders"), [r / "steamapps" / "shadercache" for r in roots],
            "opt", t("cache.steam_shaders_note"))


# --- node_modules ---

def _changed_since(proj, limit: float) -> bool:
    """Whether anything in a project changed after `limit`. A folder that cannot be read counts as changed."""
    stack = [str(proj)]
    while stack:
        try:
            for e in os.scandir(stack.pop()):
                if e.name.lower() == "node_modules":
                    continue
                if e.stat(follow_symlinks=False).st_mtime > limit:
                    return True
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
        except OSError:
            return True
    return False


def node_modules_items(ctx) -> list:
    if not ctx.scan:
        return []
    stale = []
    for nm in ctx.scan.dirs_named("node_modules"):
        proj = Path(nm).parent
        # Only user projects, not node_modules nested inside tools or packages.
        if not is_under(proj, HOME) or in_tool_dir(proj) or not exists(proj / "package.json"):
            continue
        if not _changed_since(proj, time.time() - 90 * DAY):
            stale.append((nm, proj))
    if not stale:
        return []
    names = ", ".join(p.name for _, p in stale[:4]) + ("…" if len(stale) > 4 else "")
    return [Item(G, t("cache.nm", n=len(stale)), ctx.sizes(nm for nm, _ in stale), "rec",
                 t("cache.nm_note", names=names), partial(del_paths, [nm for nm, _ in stale]))]


# --- Everything else in ~/.cache ---

def other_caches(col: Collector):
    """Each remaining ~/.cache folder of 100 MB or more, optional and one by one."""
    for d in _subdirs(CACHE):
        if col.covered(d):
            continue
        size = col.ctx.size(d)
        if size >= 100 * MB:
            col.add(t("cache.other", path=f"~/{d.relative_to(HOME)}" if is_under(d, HOME) else str(d)),
                    [d], "opt", t("cache.other_note"))


# --- Detector ---

def detect(ctx) -> list:
    col = Collector(ctx)
    trash(col)
    graphics(col)
    tools(col)
    browsers(col)
    electron_apps(col)
    media(col)
    steam(col)
    other_caches(col)  # last: it skips everything the rules above already offered
    return col.items + node_modules_items(ctx)
