"""A closed menu leaves its parent at once, or later where GTK could crash.

Needs a display (e.g. ``xvfb-run``).
"""

import os
import time

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")), reason="needs a display"
)


@pytest.fixture
def menu():
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    Adw.init()
    parent = Gtk.Box()
    popover = Gtk.Popover()
    popover.set_parent(parent)
    return parent, popover


def test_detached_at_once_where_gtk_is_fixed(menu, monkeypatch):
    from mfatfm import closed_menu

    monkeypatch.setattr(closed_menu, "gtk_survives_detached_menus", lambda: True)
    _parent, popover = menu
    closed_menu.detach_closed_menu(popover)
    assert popover.get_parent() is None
    closed_menu.detach_closed_menu(popover)  # again: nothing to do


def test_older_gtk_keeps_the_menu_until_the_pointer_has_moved_on(menu, monkeypatch):
    from gi.repository import GLib
    from mfatfm import closed_menu

    monkeypatch.setattr(closed_menu, "gtk_survives_detached_menus", lambda: False)
    parent, popover = menu
    closed_menu.detach_closed_menu(popover)
    closed_menu.detach_closed_menu(popover)
    assert popover.get_parent() is parent
    deadline = time.monotonic() + 30
    while popover.get_parent() is not None and time.monotonic() < deadline:
        GLib.MainContext.default().iteration(True)
    assert popover.get_parent() is None


def test_older_gtk_lets_the_menu_go_with_its_parent(menu, monkeypatch):
    from mfatfm import closed_menu

    monkeypatch.setattr(closed_menu, "gtk_survives_detached_menus", lambda: False)
    parent, popover = menu
    closed_menu.detach_closed_menu(popover)
    parent.emit("destroy")
    assert popover.get_parent() is None


def test_the_file_menu_goes_through_it(menu, monkeypatch):
    from gi.repository import GLib
    from mfatfm import pane as pane_module

    gone = []
    monkeypatch.setattr(pane_module, "detach_closed_menu", gone.append)
    pane = pane_module.FilePane("left")
    _parent, popover = menu
    pane._on_menu_popover_closed(popover)
    deadline = time.monotonic() + 10
    while not gone and time.monotonic() < deadline:
        GLib.MainContext.default().iteration(False)
    assert gone == [popover]
