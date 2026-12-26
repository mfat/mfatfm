"""Shortcuts as each system has them: Ctrl, but Command on a Mac.

GTK 4 takes ``<primary>`` for Ctrl everywhere (GTK 3 made it Command on a
Mac), so it is replaced here before GTK sees it.
"""

from __future__ import annotations

import re

from gi.repository import Gdk, GLib

_PRIMARY = re.compile("<primary>", re.IGNORECASE)


def is_macos() -> bool:
    return GLib.get_os_info("ID") == "macos"


def keys(trigger: str) -> str:
    """*trigger* or an accelerator, with this system's main modifier."""
    return _PRIMARY.sub("<Meta>" if is_macos() else "<Control>", trigger)


def primary_mask() -> Gdk.ModifierType:
    return Gdk.ModifierType.META_MASK if is_macos() else Gdk.ModifierType.CONTROL_MASK


def text(label: str) -> str:
    """Keys as shown to the user: "Ctrl+C", or "Cmd+C" on a Mac."""
    return label.replace("Ctrl+", "Cmd+") if is_macos() else label
