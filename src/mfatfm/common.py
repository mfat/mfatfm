"""Shared, backend-agnostic data types for the file manager.

Importing this module pulls in no GTK and no SSH code: it is only the
dataclasses every layer passes around.
"""

from __future__ import annotations

import dataclasses
import os
import stat as _stat
from typing import Optional


@dataclasses.dataclass
class FileEntry:
    """Light weight description of a directory entry."""

    name: str
    is_dir: bool
    size: int
    modified: float
    item_count: Optional[int] = None  # Number of items in directory (for folders only)
    mode: Optional[int] = None  # Type and permission bits when the listing has them
    is_symlink: bool = False
    hidden: bool = False  # Marked so, as Windows does, whatever its name

    @property
    def is_hidden(self) -> bool:
        return self.hidden or self.name.startswith(".")


@dataclasses.dataclass
class EntryStat:
    """Metadata for one path, as the properties dialog needs it."""

    mode: int
    size: int
    modified: Optional[float]
    uid: Optional[int]
    gid: Optional[int]
    is_symlink: bool = False
    created: Optional[float] = None

    @property
    def is_dir(self) -> bool:
        return _stat.S_ISDIR(self.mode)


class OperationCancelled(Exception):
    """Raised inside a running operation when the user cancels it."""


def local_name_problem(name: str) -> Optional[str]:
    """Why this computer cannot have a file of this name, which a server has.

    Windows takes some without an error and loses the data, or puts it
    elsewhere: ``nul``, ``a:b``, ``..\\\\a``.
    """
    if os.name != "nt":
        return None
    from mfatsftp.client import windows_name_problem

    return windows_name_problem(name)


def safe_extension(name: str) -> str:
    """The extension of a file that needs another name here."""
    extension = os.path.splitext(name)[1]
    return extension if extension[1:].isalnum() else ""


def mark_as_downloaded(path: str) -> None:
    """Have Windows ask before it runs a program that came from a server."""
    if os.name != "nt":
        return
    import ctypes

    if ctypes.windll.shlwapi.AssocIsDangerous(ctypes.c_wchar_p(os.path.splitext(path)[1])):
        with open(path + ":Zone.Identifier", "w") as zone:
            zone.write("[ZoneTransfer]\r\nZoneId=3\r\n")
