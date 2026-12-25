"""Action log: printed to the screen and written to ~/.local/state/mapache/logs."""
import os
import time
from pathlib import Path

from ..ui.console import YEL, R, safe
from .paths import LOG_DIR


def new_log_path(prefix: str) -> Path:
    return LOG_DIR / f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}.log"


class Log:
    """Prints every action and, when possible, also writes it to a file.

    A log file that cannot be created (permissions, full disk) never stops the work.
    """

    def __init__(self, path: Path, dry: bool, echo: bool = True):
        self.dry, self.path, self.echo = dry, path, echo
        self.warnings = []  # what went wrong or was skipped, to show at the end
        self.f = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Private: the log lists the user's files.
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            self.f = os.fdopen(fd, "a", encoding="utf-8", errors="replace")
            self.f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}{'  (SIMULATION)' if dry else ''} =====\n")
        except OSError:
            self.f = None

    def _write(self, text: str):
        if self.f is None:
            return
        try:
            self.f.write(text)
            self.f.flush()
        except OSError:
            self.f = None

    def __call__(self, msg: str, col: str = ""):
        msg = safe(msg)  # file names must not forge log lines or send terminal codes
        if col and col == YEL:
            self.warnings.append(msg)
        if self.echo:
            print(f"      {col}{msg}{R}")
        self._write(f"{time.strftime('%H:%M:%S')}  {msg}\n")

    def mark(self, title: str):
        self._write(f"--- {safe(title)}\n")

    def close(self):
        if self.f is not None:
            try:
                self.f.close()
            except OSError:
                pass
