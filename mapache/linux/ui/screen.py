"""Full-screen building blocks: keyboard, drawing, dialogs and a scrolling viewer."""
import contextlib
import os
import select
import shutil
import sys
import termios
import textwrap
import tty

from ..i18n import t
from .console import ACC, COLOR, GRN, GRY, HL, RED, YEL, B, R, clip, pad, safe, width


def tui_supported() -> bool:
    return bool(COLOR and sys.stdin.isatty() and sys.stdout.isatty()
                and os.environ.get("TERM", "dumb") != "dumb")


# --- Screen ---

_depth = 0
_saved = None


def active() -> bool:
    return _depth > 0


def _enter():
    global _saved
    fd = sys.stdin.fileno()
    _saved = termios.tcgetattr(fd)
    # Keys arrive one by one and are not echoed, for the whole time the screen is up. Switching
    # modes on every key would lose the ones typed in between.
    tty.setcbreak(fd, termios.TCSADRAIN)
    mode = termios.tcgetattr(fd)
    mode[6][termios.VSUSP] = b"\x00"  # Ctrl+Z would leave the shell inside this screen
    termios.tcsetattr(fd, termios.TCSADRAIN, mode)
    sys.stdout.write("\033[?1049h\033[?25l\033[2J")
    sys.stdout.flush()


def _leave():
    sys.stdout.write("\033[?25h\033[?1049l")
    sys.stdout.flush()
    if _saved is not None:
        termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, _saved)


class AltScreen:
    """Alternate screen, restored on exit. Nested uses share the same one, without flicker."""

    def __enter__(self):
        global _depth
        if _depth == 0:
            _enter()
        _depth += 1
        return self

    def __exit__(self, *exc):
        global _depth
        _depth -= 1
        if _depth == 0:
            _leave()


@contextlib.contextmanager
def suspended():
    """Back to the normal terminal for a while: password prompts, pacman's own output."""
    if not active():
        yield
        return
    _leave()
    try:
        yield
    finally:
        _enter()


def size() -> tuple:
    cols, rows = shutil.get_terminal_size((110, 30))
    return min(cols, 140), rows


def draw(lines: list):
    """Paint a whole frame at once (terminals that know the 2026 mode never show it half done)."""
    cols, rows = shutil.get_terminal_size((110, 30))
    body = "\r\n".join(clip(line, cols - 1) + "\033[K" for line in lines[:rows])
    sys.stdout.write(f"\033[?2026h\033[H{body}\033[J\033[?2026l")
    sys.stdout.flush()


# --- Keyboard ---

_ESC_KEYS = {"[A": "up", "[B": "down", "[5~": "pgup", "[6~": "pgdn", "[H": "home", "[F": "end",
             "[1~": "home", "[4~": "end", "[7~": "home", "[8~": "end", "OH": "home", "OF": "end",
             "[D": "left", "[C": "right", "OA": "up", "OB": "down", "OD": "left", "OC": "right",
             "[Z": "backtab", "[3~": "delete"}


def _byte(fd) -> bytes:
    b = os.read(fd, 1)
    if not b:  # the terminal is gone: without this the caller would loop forever
        raise EOFError
    return b


def read_key() -> str:
    """Next key: a character or a name ("up", "enter"...). "resize" when the window changed."""
    fd = sys.stdin.fileno()
    before = shutil.get_terminal_size()
    while not select.select([fd], [], [], 0.15)[0]:
        if shutil.get_terminal_size() != before:
            return "resize"
    raw = _byte(fd)
    if raw == b"\x1b":
        seq = ""
        while len(seq) < 8 and select.select([fd], [], [], 0.03)[0]:
            seq += _byte(fd).decode("latin-1")
            if len(seq) > 1 and (seq[-1].isalpha() or seq[-1] == "~"):
                break
        return _ESC_KEYS.get(seq, "esc" if not seq else "")
    more = 3 if raw[0] >= 0xF0 else 2 if raw[0] >= 0xE0 else 1 if raw[0] >= 0xC0 else 0
    k = (raw + b"".join(_byte(fd) for _ in range(more))).decode("utf-8", "ignore")
    names = {"\r": "enter", "\n": "enter", " ": "space", "\x08": "backspace", "\x7f": "backspace", "\t": "tab",
             "\x15": "ctrl-u"}
    if k == "\x03":
        raise KeyboardInterrupt
    return names.get(k, k)


# --- Pieces ---

def rule(W: int, right: str = "") -> str:
    if not right:
        return f" {GRY}{'─' * (W - 2)}{R}"
    return f" {GRY}{'─' * max(0, W - 5 - width(right))} {right} ─{R}"


def header(title: str, W: int, info: str = "") -> list:
    """Title on the left, `info` on the right, and a line below."""
    gap = max(2, W - 3 - width(title) - width(info))
    return ["", f"  {B}{ACC}{title}{R}{' ' * gap}{info}", rule(W)]


def titled(title: str, dry: bool) -> str:
    """Title that never lets you forget whether this is for real."""
    return f"{title}  {YEL}· {t('app.simulation')}" if dry else title


def hints(spec: str, W: int) -> list:
    """Footer from "key=what it does|key=...", in as many lines as needed."""
    lines, cur, used = [], "", 0
    for pair in spec.split("|"):
        key, _, what = pair.partition("=")
        n = width(key) + width(what) + 4
        if cur and used + n > W - 3:
            lines.append("  " + cur)
            cur, used = "", 0
        cur += f"{B}{ACC}{key}{R} {GRY}{what}{R}   "
        used += n
    return [*lines, "  " + cur]


def compose(head: list, body: list, foot: list, rows: int) -> list:
    """Header on top, footer at the bottom of the window, body in between."""
    room = max(0, rows - len(head) - len(foot))
    return head + body[:room] + [""] * (room - len(body)) + foot


def scroll(cur: int, off: int, n: int, vh: int) -> int:
    """First visible row so that `cur` is on screen."""
    if cur < off:
        off = cur
    if cur >= off + vh:
        off = cur - vh + 1
    return max(0, min(off, max(0, n - vh)))


def wrap(text: str, w: int) -> list:
    return [x for line in safe_lines(text) for x in (textwrap.wrap(line, max(20, w)) or [""])]


def safe_lines(text: str) -> list:
    return [safe(x) for x in text.splitlines()]


def message(title: str, text: str, color: str = "", keys: str = ""):
    """A short notice. Any key continues."""
    with AltScreen():
        while True:
            W, H = size()
            body = [""] + [f"  {color}{x}{R}" for x in wrap(text, W - 6)]
            draw(compose(header(title, W), body, [rule(W), *hints(keys or t("keys.message"), W)], H))
            if read_key() != "resize":
                return


_SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def progress(title: str, lines: list, tick: int = 0):
    """Screen of a task in progress."""
    W, H = size()
    body = ["", *(f"  {ACC}{_SPIN[tick % len(_SPIN)]}{R} {x}" if i == 0 else f"    {x}"
                  for i, x in enumerate(lines))]
    draw(compose(header(title, W), body, [rule(W), *hints(t("keys.busy"), W)], H))


def view(title: str, lines: list, info: str = "", keys: str = "", extra=()) -> str:
    """Scroll through text. Lines starting with ▌ are sections, reachable with Tab.

    Returns "quit" or the pressed key when it is one of `extra`.
    """
    marks = [i for i, line in enumerate(lines) if line.lstrip("\033[0123456789;m").startswith("▌")]
    off = 0
    with AltScreen():
        while True:
            W, H = size()
            foot = hints(keys or t("keys.view"), W)
            vh = max(3, H - 3 - 1 - len(foot))
            last = max(0, len(lines) - vh)
            off = max(0, min(off, last))
            here = len(marks) if off >= last else sum(1 for m in marks if m <= off)
            where = f"{here or 1}/{len(marks)}  ·  " if marks else ""
            pct = f"{where}{100 if off >= last else off * 100 // last}%" if last else ""
            draw(compose(header(title, W, info), lines[off:off + vh], [rule(W, pct), *foot], H))
            k = read_key()
            if k in extra:
                return k
            if k in ("q", "Q", "esc", "left", "backspace", "enter"):
                return "quit"
            if k in ("up", "k"):
                off -= 1
            elif k in ("down", "j"):
                off += 1
            elif k == "pgup":
                off = max(0, off - vh + 2)
            elif k in ("pgdn", "space"):
                off += vh - 2
            elif k in ("home", "g"):
                off = 0
            elif k in ("end", "G"):
                off = last
            elif k in ("tab", "right") and marks:
                off = next((m for m in marks if m > off), marks[0] if off >= last else last)
            elif k == "backtab" and marks:
                off = next((m for m in reversed(marks) if m < off), 0)


def confirm(title: str, lines: list, question: str, word: str = "", accept=(), danger: bool = True) -> bool:
    """Show what is about to happen and ask. With `word`, it has to be typed; otherwise y/s."""
    typed, off, col = "", 0, RED if danger else YEL
    with AltScreen():
        while True:
            W, H = size()
            ask = [f"  {col}{B}{x}{R}" for x in wrap(question, W - 6)]
            if word:
                ask += ["", f"  {t('dlg.type', word=f'{B}{word}{R}')} {B}{typed}{R}{ACC}▏{R}"]
            foot = ["", *hints(t("keys.confirm_word") if word else t("keys.confirm"), W)]
            vh = max(3, H - 3 - 1 - len(ask) - len(foot))
            off = max(0, min(off, len(lines) - vh))
            more = t("sel.more_down") if off + vh < len(lines) else ""
            draw(compose(header(title, W), lines[off:off + vh], [rule(W, more), *ask, *foot], H))
            k = read_key()
            if k == "esc":
                return False
            if k == "up":
                off -= 1
            elif k == "down":
                off += 1
            elif k == "pgup":
                off -= vh
            elif k == "pgdn":
                off += vh
            elif word:
                if k == "enter":
                    if typed.strip().upper() in {word.upper(), *accept}:
                        return True
                    typed = ""
                elif k == "backspace":
                    typed = typed[:-1]
                elif len(k) == 1 and k.isprintable() and len(typed) < 20:
                    typed += k
            elif k.lower() in ("s", "y"):
                return True
            elif k.lower() in ("n", "q"):
                return False


def _complete(text: str, home: str) -> tuple:
    """(completed path, candidates) for a folder being typed."""
    full = home + text[1:] if text == "~" or text.startswith("~/") else text
    folder, start = os.path.split(full)
    try:
        names = sorted(e.name for e in os.scandir(folder or "/") if e.is_dir()
                       and e.name.startswith(start) and (start.startswith(".") or not e.name.startswith(".")))
    except OSError:
        return text, []
    if not names:
        return text, []
    common = os.path.commonprefix(names)
    return text[:len(text) - len(start)] + common + ("/" if len(names) == 1 else ""), names


def ask_folder(title: str, label: str, home: str, start: str = "~/"):
    """Type a folder, with Tab completion. Returns the text or None."""
    text, names = start, []
    with AltScreen():
        while True:
            W, H = size()
            body = ["", f"  {label}", "", f"  {ACC}❯{R} {B}{safe(text)}{R}{ACC}▏{R}", ""]
            body += [f"    {GRY}{pad(n + '/', W - 8)}{R}" for n in names[:max(0, H - 12)]]
            draw(compose(header(title, W), body, [rule(W), *hints(t("keys.folder"), W)], H))
            k = read_key()
            if k == "esc":
                return None
            if k == "enter":
                return text.strip() or None
            if k == "tab":
                text, names = _complete(text, home)
                continue
            if k == "backspace":
                text = text[:-1]
            elif k == "ctrl-u":
                text = ""
            elif k == "space":
                text += " "
            elif len(k) == 1 and k.isprintable():
                text += k
            names = []


def highlight(plain: str, W: int) -> str:
    """The row under the cursor."""
    return f" {ACC}▌{R}{HL}{B}{pad(plain, W - 3)}{R}"


__all__ = ["ACC", "GRN", "AltScreen", "active", "ask_folder", "compose", "confirm", "draw", "header", "highlight",
           "hints", "message", "progress", "read_key", "rule", "scroll", "size", "suspended", "tui_supported",
           "view", "wrap"]
