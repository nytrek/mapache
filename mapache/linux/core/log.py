"""Action log: printed to the screen and written to ~/.local/state/mapache/logs."""
import time
from pathlib import Path

from ..ui.console import R
from .paths import LOG_DIR, give_to_user


def new_log_path(prefix: str) -> Path:
    return LOG_DIR / f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}.log"


class Log:
    """Prints every action and, when possible, also writes it to a file.

    A log file that cannot be created (permissions, full disk) never stops the work.
    """

    def __init__(self, path: Path, dry: bool):
        self.dry, self.path = dry, path
        self.f = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.f = open(path, "a", encoding="utf-8")
            give_to_user(path)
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
        print(f"      {col}{msg}{R}")
        self._write(f"{time.strftime('%H:%M:%S')}  {msg}\n")

    def mark(self, title: str):
        self._write(f"--- {title}\n")

    def close(self):
        if self.f is not None:
            try:
                self.f.close()
            except OSError:
                pass
