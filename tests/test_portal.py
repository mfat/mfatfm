"""This computer's files in a Flatpak: by real paths, over the folders that
the desktop's chooser gave. The portal is played by plain folders."""

import json
import os
import shutil
import time

import pytest

from mfatfm.backends import portal
from mfatfm.backends.portal import NotShared, PortalBackend


@pytest.fixture
def shared(tmp_path, monkeypatch):
    """``share(name, real)``: what the chooser would give for a folder."""
    import re

    documents = tmp_path / "doc"
    real = {}
    monkeypatch.setattr(portal, "_DOCUMENT", re.compile(
        rf"^(?P<root>{re.escape(str(documents))}/(?P<id>[^/]+)/[^/]+)(?P<below>/.*)?$"))
    monkeypatch.setattr(portal, "host_path", lambda document, _granted: real.get(document))

    def give(document, where):
        folder = documents / document / os.path.basename(where)
        folder.mkdir(parents=True)
        real[document] = where
        return folder
    return give


def test_real_paths_outside(shared, tmp_path):
    folder = shared("ab12", "/home/me/My Work")
    (folder / "sub").mkdir()
    (folder / "a.txt").write_text("a")
    backend = PortalBackend(str(tmp_path / "shared.json"))
    with pytest.raises(NotShared) as error:
        backend.list_dir("/home/me/My Work")
    assert error.value.path == "/home/me/My Work"
    assert backend.share(str(folder / "sub")) == "/home/me/My Work/sub"
    assert sorted(entry.name for entry in backend.list_dir("/home/me/My Work")) == ["a.txt", "sub"]
    assert list(backend.walk("/home/me/My Work"))[1][0] == "/home/me/My Work/sub"
    assert backend.exists_many(["/home/me/My Work/a.txt", "/home/me/My Work/b", "/etc"]) == [True, False, False]
    backend.mkdir("/home/me/My Work/new")
    backend.rename("/home/me/My Work/a.txt", "/home/me/My Work/new/b.txt")
    backend.copy_file("/home/me/My Work/new/b.txt", "/home/me/My Work/c.txt")
    assert (folder / "new" / "b.txt").read_text() == (folder / "c.txt").read_text() == "a"
    assert not backend.can_trash
    backend.remove("/home/me/My Work/new")
    assert not (folder / "new").exists()
    assert backend.file_path("/home/me/My Work/c.txt") == str(folder / "c.txt")
    # Not its parent, nor one that only starts alike.
    for other in ("/home/me", "/home/me/My Work 2", "/"):
        with pytest.raises(NotShared):
            backend.stat(other)
    # A file dropped here from another application comes with its own path.
    assert backend.ours(str(folder / "c.txt")) == str(folder / "c.txt")


def test_they_are_remembered(shared, tmp_path):
    store = tmp_path / "config" / "shared.json"
    first, second = PortalBackend(str(store)), PortalBackend(str(store))
    outer, inner = shared("1", "/home/me"), shared("2", "/home/me/deep/one")
    first.share(str(outer))
    second.share(str(inner))   # another window: both stay
    again = PortalBackend(str(store))
    assert again.ours("/home/me/x") == str(outer / "x")
    assert again.ours("/home/me/deep/one/x") == str(inner / "x")
    # One that was taken back, or is gone, is not shared any more.
    shutil.rmtree(inner)
    assert again.ours("/home/me/deep/one/x") == str(outer / "deep/one/x")
    shutil.rmtree(outer)
    with pytest.raises(NotShared):
        again.ours("/home/me/x")
    store.write_text("nonsense")
    with pytest.raises(NotShared):
        PortalBackend(str(store)).ours("/home/me")
    assert json.loads((tmp_path / "config" / "shared.json").read_text() == "nonsense" and "[]") == []


def labels(widget):
    from gi.repository import Gtk

    if isinstance(widget, Gtk.Label):
        yield widget.get_text()
    child = widget.get_first_child()
    while child is not None:
        yield from labels(child)
        child = child.get_next_sibling()


@pytest.mark.skipif(not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")), reason="needs a display")
def test_the_pane_offers_to_choose(shared, tmp_path, monkeypatch):
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk

    from mfatfm import FileManagerView, Location, Settings, use_settings
    from mfatfm import view as view_module

    def spin(predicate, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not predicate():
            GLib.MainContext.default().iteration(False) or time.sleep(0.01)
        return predicate()

    Adw.init()
    use_settings(Settings(persist=False))
    folder = shared("ab12", "/srv/work")
    (folder / "inner").mkdir()
    monkeypatch.setattr(view_module, "local_backend", lambda: PortalBackend(str(tmp_path / "shared.json")))
    window = Gtk.Window(default_width=900, default_height=600)
    view = FileManagerView(left=Location(path="/srv/work"), right=Location(path="/srv/work"))
    window.set_child(view)
    window.present()
    pane = view.left_pane
    asked = []
    monkeypatch.setattr(view, "choose_shared_folder", lambda _pane, wanted: asked.append(wanted))
    try:
        assert spin(lambda: pane._stack.get_visible_child_name() == "not-shared")
        assert "work" in pane._share_page.get_description()
        pane._share_button.emit("clicked")
        assert asked == ["/srv/work"]
        view.folder_shared(pane, str(folder), "/srv/work")
        assert spin(lambda: [entry.name for entry in pane._entries] == ["inner"])
        assert pane._stack.get_visible_child_name() in ("list", "grid") and pane.current_path == "/srv/work"
        # Above it: it stays, and says so.
        view.load_directory(pane, "/srv")
        assert spin(lambda: pane._current_toast is not None and pane._current_toast.get_button_label())
        assert pane.current_path == "/srv/work" and len(pane._entries) == 1
        pane._current_toast.emit("button-clicked")
        assert asked[-1] == "/srv"
        # The menu of places has it, and a way to add more.
        button = Gtk.MenuButton()
        view._on_location_menu(button, pane)
        assert {"work", "Choose Folder…"} <= set(labels(button.get_popover()))
    finally:
        view.shutdown()
        window.destroy()


@pytest.mark.skipif(not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")), reason="needs a display")
def test_without_servers():
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from mfatfm import FileManagerView, Settings, use_settings

    Adw.init()
    use_settings(Settings(persist=False))
    view = FileManagerView(servers=False)
    try:
        assert view.active_pane is view.left_pane   # or one pane instead of two would show the other
        button = Gtk.MenuButton()
        view._on_location_menu(button, view.left_pane)
        assert "Servers" not in set(labels(button.get_popover()))
        assert view.actions.lookup_action("connect") is None and view._askpass is None
        view.open_location("sftp://me@example.org/x")
        assert not view.left_pane.backend.is_remote and view.connections == []
    finally:
        view.shutdown()
