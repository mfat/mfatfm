"""The file manager with the keyboard alone, with real keys from xdotool.

Needs an X display without a window manager in the way (e.g. ``xvfb-run``)
and xdotool; and Command as the main key on a Mac.
"""

import os
import shutil
import subprocess
import time

import pytest

HAS_X = bool(os.environ.get("DISPLAY")) and not os.environ.get("WAYLAND_DISPLAY") and shutil.which("xdotool")

F7 = "73"   # by its place: xdotool would hold Alt for the name


def _spin(predicate, timeout=10.0):
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if predicate():
            return True
        time.sleep(0.01)
    return False


class Hands:
    """What a user can see and do."""

    def __init__(self, view, window):
        self.view, self.window, self.pane = view, window, view.left_pane

    def press(self, *keys):
        process = subprocess.Popen(["xdotool", "key", *keys])
        assert _spin(lambda: process.poll() is not None)

    def selected(self):
        return [self.pane._entries[i].name for i in self.pane._get_selected_indices()]

    def folder(self):
        return os.path.basename(self.pane.current_path)

    def names(self):
        return [entry.name for entry in self.pane._entries]

    def on_files(self):
        focus = self.window.get_focus()
        view = self.pane._visible_view()
        return focus is not None and focus is not view and focus.is_ancestor(view)


@pytest.fixture(params=["list", "grid"])
def hands(request, tmp_path):
    if not HAS_X:
        pytest.skip("needs an X display and xdotool")
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("GdkX11", "4.0")
    from gi.repository import Adw, GdkX11, Gtk  # noqa: F401

    from mfatfm import FileManagerView, Location, Settings, use_settings

    Adw.init()
    use_settings(Settings(persist=False))
    home = tmp_path / "home"
    (home / "alpha" / "empty").mkdir(parents=True)
    (home / "beta").mkdir()
    for name in ("one.txt", "two.txt", "zed.txt"):
        (home / name).write_text(name)
    window = Gtk.Window(default_width=1000, default_height=600)
    view = FileManagerView(left=Location(path=str(home)), right=Location(path=str(home)))
    window.set_child(view)
    window.present()
    hands = Hands(view, window)
    assert _spin(lambda: len(hands.names()) == 5 and window.get_mapped())
    subprocess.run(["xdotool", "windowfocus", "--sync", str(window.get_surface().get_xid())], check=True)
    assert _spin(window.is_active)
    hands.pane.focus_view()
    hands.press("ctrl+1" if request.param == "list" else "ctrl+2")
    assert _spin(lambda: hands.pane._stack.get_visible_child_name() == request.param and hands.on_files())
    yield hands
    view.shutdown()
    window.destroy()


def test_arrows_and_enter(hands):
    hands.press("Home")
    assert _spin(lambda: hands.selected() == ["alpha"])
    hands.press("End")
    assert _spin(lambda: hands.selected() == ["zed.txt"])
    hands.press("Home", "Return")
    assert _spin(lambda: hands.folder() == "alpha" and hands.names() == ["empty"])
    hands.press("Return")
    assert _spin(lambda: hands.folder() == "empty" and hands.pane._empty_page.get_visible())
    # Out of an empty folder too, back to where one was.
    hands.press("BackSpace")
    assert _spin(lambda: hands.folder() == "alpha" and hands.selected() == ["empty"] and hands.on_files())
    hands.press("alt+Up")
    assert _spin(lambda: hands.folder() == "home" and hands.selected() == ["alpha"] and hands.on_files())
    hands.press("alt+Left")
    assert _spin(lambda: hands.folder() == "alpha")
    hands.press("alt+Right")
    assert _spin(lambda: hands.folder() == "home" and hands.on_files())


def test_arrows_work_at_once(hands):
    step = "Down" if hands.pane._stack.get_visible_child_name() == "list" else "Right"
    hands.press(step)
    assert _spin(lambda: len(hands.selected()) == 1)
    before = hands.selected()
    hands.press(step)
    assert _spin(lambda: len(hands.selected()) == 1 and hands.selected() != before)


def test_letters_find_names(hands):
    hands.press("Home", "z")
    assert _spin(lambda: hands.selected() == ["zed.txt"])


def test_fields_give_the_keyboard_back(hands):
    hands.press("Home")
    for opens in ("ctrl+l", "ctrl+f"):
        hands.press(opens)
        assert _spin(lambda: not hands.on_files())
        hands.press("Escape")
        assert _spin(hands.on_files), opens
    hands.press("End")
    assert _spin(lambda: hands.selected() == ["zed.txt"])


def test_a_typed_folder_has_the_keyboard(hands):
    hands.press("ctrl+l")
    assert _spin(lambda: hands.pane.toolbar.path_bar.is_editing())
    path = os.path.join(hands.pane.current_path, "alpha")
    typing = subprocess.Popen(["xdotool", "type", "--delay", "5", path])
    assert _spin(lambda: typing.poll() is not None and hands.pane.toolbar.path_entry.get_text() == path)
    hands.press("Return")
    assert _spin(lambda: hands.folder() == "alpha")
    assert _spin(hands.on_files)


def test_tab_leaves_the_files_and_comes_back(hands):
    hands.press("Home", "Tab")
    assert _spin(lambda: not hands.on_files())
    for _ in range(40):
        if hands.on_files():
            break
        focus = hands.window.get_focus()
        hands.press("Tab")
        assert _spin(lambda: hands.window.get_focus() is not focus), "Tab stays where it is"
    assert hands.on_files()


def test_the_other_pane(hands):
    hands.press(F7)
    assert _spin(lambda: hands.window.get_focus().is_ancestor(hands.view.right_pane))
    hands.press(F7)
    assert _spin(hands.on_files)


def test_command_on_a_mac(monkeypatch):
    if not HAS_X:
        pytest.skip("needs a display")
    from mfatfm import keys

    assert keys.keys("<shift><primary>v|<Primary>x") == "<shift><Control>v|<Control>x"
    assert keys.text("Ctrl+C") == "Ctrl+C"
    monkeypatch.setattr(keys, "is_macos", lambda: True)
    assert keys.keys("<shift><primary>v|<Primary>x") == "<shift><Meta>v|<Meta>x"
    assert keys.text("Ctrl+C / F2") == "Cmd+C / F2"
