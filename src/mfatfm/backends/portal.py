"""This computer's files from inside a Flatpak, by the folders the user gave it.

The desktop's folder chooser gives a sandbox a folder at a path of its own
(``/run/user/1000/doc/ID/Projects``), for good. The pane shows and takes the
real paths all the same (``/home/me/Projects``): they are translated here, for
each file operation. A folder that was not given raises :class:`NotShared`, for
which the pane offers to choose it.
"""

from __future__ import annotations

import json
import logging
import os
import posixpath
import re
import tempfile
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from .base import path_inside
from .local import LocalBackend

logger = logging.getLogger(__name__)

# .../doc/ID/its name[/below it]
_DOCUMENT = re.compile(r"^(?P<root>(?:/run/user/\d+|/run/flatpak)/doc/(?P<id>[^/]+)/[^/]+)(?P<below>/.*)?$")


def is_sandboxed() -> bool:
    return os.path.exists("/.flatpak-info")


class NotShared(PermissionError):
    """A folder that the sandbox was not given."""

    def __init__(self, path: str) -> None:
        super().__init__(13, "Not shared with this application", path)
        self.path = path


def host_path(document: str, granted: str) -> Optional[str]:
    """Where a document really is: from the file system, or the portal."""
    raw = b""
    try:
        raw = os.getxattr(granted, "user.document-portal.host-path")
    except (AttributeError, OSError):
        pass
    if not raw:
        from gi.repository import Gio, GLib

        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            reply = bus.call_sync(
                "org.freedesktop.portal.Documents", "/org/freedesktop/portal/documents",
                "org.freedesktop.portal.Documents", "GetHostPaths",
                GLib.Variant("(as)", ([document],)), GLib.VariantType("(a{say})"),
                Gio.DBusCallFlags.NONE, 2000, None,
            )
            raw = bytes(reply.unpack()[0].get(document, b""))
        except GLib.Error as error:
            logger.warning("Where the folder is cannot be told: %s", error.message)
    return os.fsdecode(raw.split(b"\0", 1)[0]) or None


class PortalBackend(LocalBackend):
    """:class:`LocalBackend` with real paths outside and the sandbox's inside.

    :param store: a JSON file of the folders given, ``{real path: ours}``.
    """

    paths = posixpath
    # The desktop's portal for it refuses files in folders given this way
    # (xdg-desktop-portal 1.21): deleting asks, as it is for good.
    can_trash = False

    def __init__(self, store: str) -> None:
        self._store = store
        self._shared: Dict[str, str] = self._read()

    def _read(self) -> Dict[str, str]:
        try:
            with open(self._store, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return {real: ours for real, ours in data.items() if isinstance(ours, str)} if isinstance(data, dict) else {}

    def share(self, chosen: str) -> str:
        """Keep a folder from the chooser; returns its real path."""
        match = _DOCUMENT.match(chosen)
        if match is None:
            return chosen   # one the sandbox sees by itself
        real = host_path(match["id"], match["root"])
        if real is None:
            raise OSError(f"Where {chosen} is cannot be told")
        real = posixpath.normpath(real)
        # What another window added meanwhile stays.
        self._shared = {**self._read(), real: match["root"]}
        folder = os.path.dirname(self._store)
        os.makedirs(folder, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=folder, encoding="utf-8", delete=False) as handle:
            json.dump(self._shared, handle, indent=2)
        os.replace(handle.name, self._store)
        return real + (match["below"] or "")

    def shared_folders(self) -> List[str]:
        """The folders given, by their real paths."""
        return sorted(real for real, ours in self._shared.items() if os.path.isdir(ours))

    def ours(self, path: str) -> str:
        """Where the sandbox has *path*; :class:`NotShared` if it has not."""
        path = posixpath.normpath(path)
        if _DOCUMENT.match(path):
            return path   # from another application: a file dropped here
        # The closest one: a folder and one in it can both be shared.
        for real in sorted(self._shared, key=len, reverse=True):
            if path_inside(real, path) and os.path.isdir(self._shared[real]):
                below = path[len(real.rstrip("/")):]
                return self._shared[real] + below
        raise NotShared(path)

    def file_path(self, path: str) -> str:
        return self.ours(path)

    def home(self) -> str:
        return os.path.expanduser("~")   # the real one: Flatpak keeps HOME

    # -- each operation, on the sandbox's path ---------------------------

    def list_dir(self, path: str):
        return super().list_dir(self.ours(path))

    def count_items(self, path: str, names: Sequence[str]) -> Iterator[Dict[str, int]]:
        return super().count_items(self.ours(path), names)

    def stat(self, path: str):
        return super().stat(self.ours(path))

    def lstat(self, path: str):
        return super().lstat(self.ours(path))

    def exists_many(self, paths: Sequence[str]) -> List[bool]:
        found = []
        for path in paths:
            try:
                found.append(os.path.lexists(self.ours(path)))
            except NotShared:
                found.append(False)
        return found

    def walk(self, top: str) -> Iterator[Tuple[str, List[str], List[str]]]:
        ours = self.ours(top)
        for folder, dirnames, filenames in super().walk(ours):
            yield top + folder[len(ours):], dirnames, filenames

    def open_read(self, path: str):
        return super().open_read(self.ours(path))

    def open_write(self, path: str):
        return super().open_write(self.ours(path))

    def free_space(self, path: str) -> Optional[int]:
        return super().free_space(self.ours(path))

    def mkdir(self, path: str) -> None:
        super().mkdir(self.ours(path))

    def makedirs(self, path: str) -> None:
        super().makedirs(self.ours(path))

    def create_file(self, path: str) -> None:
        super().create_file(self.ours(path))

    def rename(self, old: str, new: str) -> None:
        super().rename(self.ours(old), self.ours(new))

    def replace(self, old: str, new: str) -> None:
        super().replace(self.ours(old), self.ours(new))

    def remove(self, path: str) -> None:
        super().remove(self.ours(path))

    def chmod(self, path: str, mode: int) -> None:
        super().chmod(self.ours(path), mode)

    def set_times(self, path: str, mtime: Optional[float]) -> None:
        super().set_times(self.ours(path), mtime)

    def copy_file(self, src: str, dst: str, callback=None) -> int:
        return super().copy_file(self.ours(src), self.ours(dst), callback)
