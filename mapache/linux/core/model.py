"""Shared data types."""
from dataclasses import dataclass

from ..ui.console import safe


@dataclass
class Item:
    """Something that can be cleaned or removed. `action(log)` performs it."""
    group: str  # group id (translated on display)
    title: str
    size: int  # bytes to free; -1 = unknown
    level: str  # "rec" recommended | "opt" optional
    note: str
    action: object
    admin: bool = False
    order: int = 50  # execution order
    selected: bool = False
    tag: str = ""  # optional label that replaces the recommended/optional column
    key: object = None  # optional source object
    personal: bool = False  # cannot be recreated: never preselected, needs a typed word

    def __post_init__(self):
        self.personal = self.personal or self.group in ("dl", "dup")
        # Titles can carry untrusted file names.
        self.title, self.note, self.tag = safe(self.title), safe(self.note), safe(self.tag)


@dataclass
class BigFile:
    path: str
    size: int
    mtime: float
    ctime: float
