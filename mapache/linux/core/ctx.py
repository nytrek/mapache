"""Session context: privileges, dry-run mode and the shared scan."""
import os

from . import privs
from .fs import ikey, is_under, path_size
from .paths import SCAN_ROOT
from .scan import scan_drive


class Ctx:
    def __init__(self, admin: bool, dry: bool = False):
        self.admin = admin
        self.dry = dry
        self.scan = None
        self.reopen_as_root = None  # set by the app: function(command)
        self.tick = lambda detail="": None  # long steps call it so the screen stays alive
        self.claimed = []  # paths already offered by a detector

    def ensure_scan(self, root=SCAN_ROOT, exact: bool = False):
        """The shared scan of `root`, reusing the last one when it covers that folder.

        exact=True rescans unless the last scan started exactly at `root` (reports need that).
        """
        root = os.path.abspath(str(root))
        s = self.scan
        if s is None or (s.root != root if exact else not is_under(root, s.root)):
            with privs.root():  # read-only, and it sees protected folders
                self.scan = scan_drive(root)
        return self.scan

    def invalidate(self):
        """Drop the scan after files were deleted."""
        self.scan = None

    def size(self, p) -> int:
        if self.scan is not None:
            s = self.scan.size(p)
            if s is not None:
                return s
        return path_size(p)

    def sizes(self, paths) -> int:
        return sum(self.size(p) for p in paths)

    # --- Claimed paths ---
    def claim(self, p):
        if p:
            self.claimed.append(ikey(p))

    def claimed_by(self, p) -> bool:
        n = ikey(p)
        return any(n == c or n.startswith(c + os.sep) for c in self.claimed)

    def contains_claimed(self, p) -> bool:
        n = ikey(p) + os.sep
        return any(c.startswith(n) for c in self.claimed)
