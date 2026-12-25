"""Terminal colors, size formatting and display helpers."""
import os
import re
import shutil
import sys
import time
import unicodedata

from ..core.paths import DAY, GB, MB
from ..i18n import t


def enable_ansi() -> bool:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # ty: ignore[missing-union-attribute]
    except (AttributeError, ValueError):
        pass
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


COLOR = enable_ansi()


def _c(code):
    return f"\033[{code}m" if COLOR else ""


R, B, REV = _c(0), _c(1), _c(7)
RED, GRN, YEL, BLU, MAG, CYN, GRY = _c(91), _c(92), _c(93), _c(94), _c(95), _c(96), _c(90)


def _truecolor() -> bool:
    # sudo drops COLORTERM, so terminals known to support it are recognized by name too.
    return (os.environ.get("COLORTERM", "") in ("truecolor", "24bit")
            or any(x in os.environ.get("TERM", "") for x in ("kitty", "foot", "alacritty", "ghostty", "wezterm",
                                                             "direct")))


TRUECOLOR = _truecolor()


def rgb(r: int, g: int, b: int, back: bool = False) -> str:
    """Color from RGB, or the nearest one of the 256-color palette."""
    if not COLOR:
        return ""
    if TRUECOLOR:
        return f"\033[{48 if back else 38};2;{r};{g};{b}m"
    if max(r, g, b) - min(r, g, b) < 24:
        n = 232 + min(23, round((r + g + b) / 3 / 256 * 24))
    else:
        n = 16 + 36 * round(r / 51) + 6 * round(g / 51) + round(b / 51)
    return f"\033[{48 if back else 38};5;{n}m"


ACC = rgb(110, 220, 230)  # accent: keys, cursor, titles
HL = rgb(44, 58, 74, back=True) + rgb(240, 245, 250) if COLOR else ""  # row under the cursor

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def strip_ansi(s: str) -> str:
    return _ANSI.sub("", s)


# Control characters, text-direction overrides and undecodable bytes.
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def safe(s) -> str:
    """Text to show on screen when it comes from a file name or another program.

    A name can carry terminal codes (rewrite the screen, set the clipboard) or fake its order.
    """
    return _UNSAFE.sub("\ufffd", str(s))


def width(s: str) -> int:
    """Terminal cells the text takes: CJK and emoji use two, combining marks none."""
    s = strip_ansi(s)
    if s.isascii():
        return len(s)
    return sum(_cell(c) for c in s)


def _cell(c: str) -> int:
    if unicodedata.combining(c) or c in "\u200b\u200d\ufe0f":
        return 0
    return 2 if unicodedata.east_asian_width(c) in "WF" else 1


def clip(s: str, w: int) -> str:
    """Cut a line that may contain colors to `w` cells."""
    if width(s) <= w:
        return s
    out, used, i = [], 0, 0
    while i < len(s):
        m = _ANSI.match(s, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        used += _cell(s[i])
        if used > w:
            break
        out.append(s[i])
        i += 1
    return "".join(out) + R


def pad(s, w: int, right: bool = False) -> str:
    """Plain text in exactly `w` cells: shortened in the middle or filled with spaces."""
    s = trunc(s, w)
    fill = " " * max(0, w - width(s))
    return fill + s if right else s + fill


def hs(n) -> str:
    if n is None or n < 0:
        return "?"
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.2f} TB"


def size_txt(n) -> str:
    """Like hs(), but 0 is shown as an em dash."""
    return "—" if n == 0 else hs(n)


def size_col(n, w: int = 9) -> str:
    if n is None or n < 0:
        return f"{GRY}{'?':>{w}}{R}"
    if n == 0:
        return f"{GRY}{'—':>{w}}{R}"
    col = RED if n >= 10 * GB else YEL if n >= GB else CYN if n >= 100 * MB else GRY
    return f"{col}{hs(n):>{w}}{R}"


def bar(frac: float, width: int = 20, col: str | None = None) -> str:
    """Bar without a track, for columns of numbers. Anything above zero shows at least a dot."""
    frac = max(0.0, min(1.0, frac))
    s = ("━" * int(round(frac * width)) or ("╸" if frac >= 0.005 else "")).ljust(width)
    col = col or (RED if frac >= 0.25 else YEL if frac >= 0.10 else BLU)
    return f"{col}{s}{R}"


def trunc(s: str, w: int) -> str:
    s = safe(s)
    if width(s) <= w:
        return s
    if w < 4:
        return clip(s, w).removesuffix(R) if COLOR else clip(s, w)
    left = right = ""
    room = w - 1
    for c in s:
        if width(left) + _cell(c) > room // 2:
            break
        left += c
    for c in reversed(s):
        if width(right) + _cell(c) > room - room // 2:
            break
        right = c + right
    return left + "…" + right


def meter(frac: float, w: int, col: str = "") -> str:
    """Thin bar with a visible track."""
    n = int(round(max(0.0, min(1.0, frac)) * w))
    return f"{col or ACC}{'━' * n}{GRY}{'─' * (w - n)}{R}"


def term_width(cap: int = 130) -> int:
    return min(shutil.get_terminal_size((110, 30)).columns, cap) - 2


def section(title: str, width: int | None = None):
    width = width or term_width()
    print(f"\n{B}{MAG}▌ {title}{R}")
    print(f"{GRY}{'─' * width}{R}")


def ago(ts) -> str:
    if not ts:
        return t("ago.unknown")
    days = (time.time() - ts) / DAY
    if days < 1:
        return t("ago.today")
    if days < 2:
        return t("ago.yesterday")
    if days < 60:
        return t("ago.days", n=int(days))
    if days < 365:
        return t("ago.months", n=int(days / 30))
    return t("ago.years", n=f"{days / 365:.1f}")


def is_yes(ans: str, default: bool = True) -> bool:
    a = ans.strip().lower()
    if not a:
        return default
    return a in ("s", "si", "sí", "y", "yes")


def pause():
    try:
        input(f"\n  {GRY}{t('common.press_enter')}{R}")
    except EOFError:
        pass


# --- Banner ---------------------------------------------------------------

_WORDMARK = [
    "███╗   ███╗ █████╗ ██████╗  █████╗  ██████╗██╗  ██╗███████╗",
    "████╗ ████║██╔══██╗██╔══██╗██╔══██╗██╔════╝██║  ██║██╔════╝",
    "██╔████╔██║███████║██████╔╝███████║██║     ███████║█████╗  ",
    "██║╚██╔╝██║██╔══██║██╔═══╝ ██╔══██║██║     ██╔══██║██╔══╝  ",
    "██║ ╚═╝ ██║██║  ██║██║     ██║  ██║╚██████╗██║  ██║███████╗",
    "╚═╝     ╚═╝╚═╝  ╚═╝╚═╝     ╚═╝  ╚═╝ ╚═════╝╚═╝  ╚═╝╚══════╝",
]
# Vertical gradient teal -> blue -> violet, one color per wordmark row.
_GRAD = [(90, 240, 220), (80, 210, 240), (95, 170, 250),
         (140, 140, 250), (190, 120, 240), (225, 110, 215)]


def wordmark() -> list:
    """The MAPACHE wordmark with a vertical gradient, as colored lines."""
    return [f"{rgb(*_GRAD[i])}{B}{line}{R}" for i, line in enumerate(_WORDMARK)]


def banner():
    """Splash for the commands that print to the normal terminal."""
    W = term_width()
    tag = t("app.tagline")
    print()
    for line in wordmark():
        print(" " * max(0, (W - len(_WORDMARK[0])) // 2) + line)
    print(f"{' ' * max(0, (W - len(tag)) // 2)}{CYN}{tag}{R}\n")
