"""Filesystems a pane can browse: this computer, or an SFTP server."""

from .base import Backend, ProgressCallback, TreeFile, path_inside, stream_copy
from .local import LocalBackend
from .portal import NotShared, PortalBackend, is_sandboxed

__all__ = [
    "Backend",
    "LocalBackend",
    "NotShared",
    "PortalBackend",
    "ProgressCallback",
    "TreeFile",
    "local_backend",
    "path_inside",
    "stream_copy",
]


def local_backend() -> LocalBackend:
    """This computer's files: in a Flatpak, those it was given."""
    if not is_sandboxed():
        return LocalBackend()
    import os

    from ..settings import get_settings

    return PortalBackend(os.path.join(get_settings().folder, "shared-folders.json"))
