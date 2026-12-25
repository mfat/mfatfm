"""The pane as sshPilot's file manager now has it: path bar with favorites,
search in folder, the two-faced bottom bar, the arrows between the panes, a
compact toolbar for narrow panes, and the operations list.

Needs a display (e.g. ``xvfb-run``). Local only, except the Access column
test, which also needs ``MFATFM_TEST_SFTP_HOST``.
"""

import os
import time

import pytest

HAS_DISPLAY = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
SFTP_HOST = os.environ.get("MFATFM_TEST_SFTP_HOST")

pytestmark = pytest.mark.skipif(not HAS_DISPLAY, reason="needs a display")


def _spin(predicate, timeout=15.0):
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _pump(seconds=0.3):
    _spin(lambda: False, timeout=seconds)


@pytest.fixture
def ui(tmp_path):
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from mfatfm import FileManagerView, Settings, use_settings

    Adw.init()
    settings = Settings(persist=False)
    use_settings(settings)
    left = tmp_path / "left"
    right = tmp_path / "right"
    for folder in (left, right):
        folder.mkdir()
    (left / "alpha.txt").write_text("a" * 100)
    (left / "beta.txt").write_text("b" * 50)
    (left / "sub").mkdir()

    window = Gtk.Window()
    window.set_default_size(1600, 700)
    view = FileManagerView(left=str(left), right=str(right), askpass=None)
    window.set_child(view)
    window.present()
    assert _spin(lambda: view.left_pane.current_path == str(left)
                 and view.right_pane.current_path == str(right))
    try:
        yield view, left, right, settings
    finally:
        view.shutdown()
        window.destroy()


def _select(pane, *names):
    pane._selection_model.unselect_all()
    for index, entry in enumerate(pane._entries):
        if entry.name in names:
            pane._selection_model.select_item(index, False)


def test_bottom_bar_has_two_faces(ui):
    view, _left, _right, _settings = ui
    pane = view.left_pane
    buttons = pane._action_buttons
    assert pane._status_label.get_visible()
    assert "3 items" in pane._status_label.get_text()
    assert "free" in pane._status_label.get_text()
    assert buttons["new_folder"].get_visible()
    assert not buttons["copy"].get_visible()

    _select(pane, "alpha.txt", "beta.txt")
    _pump()
    assert not pane._status_label.get_visible()
    assert pane._selection_label.get_text().startswith("2 selected")
    for name in ("copy", "cut", "delete", "clear_selection"):
        assert buttons[name].get_visible(), name
    assert not buttons["rename"].get_visible()  # two items
    assert not buttons["new_folder"].get_visible()

    buttons["clear_selection"].emit("clicked")
    _pump()
    assert pane.get_selected_entries() == []
    assert pane._status_label.get_visible()


def test_arrow_sends_selection_to_other_pane(ui):
    view, left, right, _settings = ui
    arrow = view._arrow_buttons["left"]
    assert not arrow.get_sensitive()
    _select(view.left_pane, "alpha.txt")
    _pump()
    assert arrow.get_sensitive()
    assert arrow.get_tooltip_text() == f"Copy to {right}"
    arrow.emit("clicked")
    assert _spin(lambda: (right / "alpha.txt").exists())
    assert (left / "alpha.txt").exists()  # copied, not moved
    assert _spin(lambda: any(e.name == "alpha.txt" for e in view.right_pane._entries))


def test_arrow_off_when_both_panes_show_one_folder(ui):
    view, left, _right, _settings = ui
    view.open_location(str(left), view.right_pane)
    assert _spin(lambda: view.right_pane.current_path == str(left))
    _select(view.left_pane, "alpha.txt")
    _pump()
    assert view.left_pane.transfer_action() is None
    assert not view._arrow_buttons["left"].get_sensitive()


def test_search_narrows_and_ends_in_another_folder(ui):
    view, left, _right, _settings = ui
    pane = view.left_pane
    pane._shortcut_search()
    assert pane.toolbar.is_searching()
    pane.toolbar.search_entry.set_text("alp")
    assert _spin(lambda: [e.name for e in pane._entries] == ["alpha.txt"])
    assert "1 match" in pane._status_label.get_text()

    view.open_location(str(left / "sub"), pane)
    assert _spin(lambda: pane.current_path == str(left / "sub"))
    assert not pane.toolbar.is_searching()
    assert pane._name_filter == ""


def test_path_bar_buttons_favorites_and_recent(ui):
    view, left, _right, settings = ui
    pane = view.left_pane
    bar = pane.toolbar.path_bar
    crumbs = []
    child = bar._crumbs.get_first_child()
    while child is not None:
        if hasattr(child, "get_label") and child.get_label():
            crumbs.append(child.get_label())
        child = child.get_next_sibling()
    assert crumbs[-1] == "left"

    # The current folder's button opens the field instead of reloading.
    last = bar._crumbs.get_last_child()
    last.emit("clicked")
    assert bar.is_editing()
    bar.end_edit()
    assert not bar.is_editing()

    assert not bar._favorite
    bar.star_button.emit("clicked")
    assert bar._favorite
    stored = settings.get("locations")["favorites"]["local"]
    assert stored == [str(left)]

    view.open_location(str(left / "sub"), pane)
    assert _spin(lambda: pane.current_path == str(left / "sub"))
    assert not bar._favorite
    pane._flush_recent()
    kinds = pane._location_suggestions("")
    assert ("favorite", str(left), True) in kinds
    # The folder shown is not offered as a recent one.
    assert all(path != str(left / "sub") for _kind, path, _r in kinds)
    assert pane._location_suggestions("zzz-nothing") == []


def test_narrow_panes_get_a_compact_toolbar(ui):
    view, _left, _right, _settings = ui
    window = view.get_root()
    toolbar = view.left_pane.toolbar
    view.set_dual_pane(False)
    assert _spin(lambda: not toolbar.is_compact() and toolbar.get_width() >= 760)
    assert toolbar.search_button.get_visible()
    assert toolbar.controls.refresh_button.get_visible()
    assert toolbar.location_button._label.get_visible()

    view.set_dual_pane(True)
    window.set_default_size(1000, 700)
    assert _spin(lambda: toolbar.is_compact())
    assert not toolbar.search_button.get_visible()
    assert not toolbar.controls.refresh_button.get_visible()
    assert toolbar.controls.up_button.get_visible()
    assert not toolbar.location_button._label.get_visible()


def test_operations_list_keeps_finished_until_cleared():
    import gi

    gi.require_version("Gtk", "4.0")
    from mfatfm.operations import Operation, OperationsButton

    button = OperationsButton()
    quick = Operation("quick", 1)
    button.add(quick)
    quick.finish(Operation.DONE)
    # Over before it was worth a row: gone without a trace.
    assert button.operations == [] and not button.get_visible()

    slow = Operation("slow", 1)
    slow.started -= 5
    retried = []
    slow.retry = lambda: retried.append(True)
    button.add(slow)
    assert button.get_visible()
    slow.finish(Operation.FAILED, "boom")
    assert button.operations == [slow]
    assert button._status_icon.get_icon_name() == "dialog-warning-symbolic"
    row = button._rows[0]
    assert row._retry.get_visible()
    button.retry(row)
    assert retried == [True] and button.operations == []

    done = Operation("done", 1)
    done.started -= 5
    button.add(done)
    done.finish(Operation.DONE)
    assert button.operations == [done]
    button.clear_finished()
    assert button.operations == [] and not button.get_visible()
    button.shutdown()


@pytest.mark.skipif(not SFTP_HOST, reason="needs MFATFM_TEST_SFTP_HOST")
def test_server_pane_shows_access_and_connection(ui):
    view, _left, _right, _settings = ui
    pane = view.right_pane
    view.set_dual_pane(False)
    view.open_location(f"sftp://{SFTP_HOST}/etc", view.left_pane)
    pane = view.left_pane
    assert _spin(lambda: pane.current_path == "/etc" and pane._entries, timeout=30)
    assert _spin(lambda: not pane.toolbar.is_compact())
    assert pane._list_columns["access"].get_visible()
    assert pane.toolbar.location_button._dot.get_visible()
    assert "connected as" in pane._status_label.get_text()
    view.open_location("~", pane)
    assert _spin(lambda: not pane.backend.is_remote and pane.current_path)
    assert not pane._list_columns["access"].get_visible()
    assert not pane.toolbar.location_button._dot.get_visible()


def test_new_pane_asks_for_no_more_room_than_it_needs(ui):
    """Opening in a narrow place: a full toolbar at first would push what is
    beside it away for a moment."""
    from gi.repository import Gtk
    from mfatfm import FileManagerView

    _view, left, _right, settings = ui
    settings.set("dual_pane", False)
    view = FileManagerView(left=str(left), askpass=None)
    at_first = view.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    window = Gtk.Window(default_width=600, default_height=500, child=view)
    window.present()
    try:
        toolbar = view.left_pane.toolbar
        assert _spin(lambda: toolbar.get_width() > 0 and view.left_pane._entries)
        _pump()
        assert toolbar.is_compact()
        settled = view.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        print("minimum width at first", at_first, "settled", settled)
        assert at_first <= settled
    finally:
        view.shutdown()
        window.destroy()


def test_first_width_decides_without_the_gap(ui):
    """Between the two limits a new toolbar is full; one that was compact
    stays compact."""
    from mfatfm.pane_controls import COMPACT_ABOVE, COMPACT_BELOW, PaneToolbar

    between = (COMPACT_BELOW + COMPACT_ABOVE) // 2
    new = PaneToolbar()
    assert new.is_compact() and not new.search_button.get_visible()
    new._on_width(0)   # not laid out yet
    new._on_width(between)
    assert _spin(lambda: not new.is_compact()) and new.search_button.get_visible()
    new._on_width(COMPACT_BELOW - 1)
    assert _spin(new.is_compact)
    new._on_width(between)
    _pump(0.1)
    assert new.is_compact()


def test_very_narrow_pane_gives_the_date_up_for_the_names(ui):
    view, _left, _right, _settings = ui
    pane = view.left_pane
    date = pane._list_columns["modified"]
    view.set_dual_pane(False)   # wide enough also where the display is small
    view.get_root().set_default_size(800, 700)
    assert _spin(lambda: date.get_visible() and pane.toolbar.get_width() >= 520)
    view.set_dual_pane(True)
    assert _spin(lambda: not date.get_visible() and pane.toolbar.get_width() < 520)
    view.set_dual_pane(False)
    assert _spin(date.get_visible)


def test_text_cursor_over_the_path_bars_free_space(ui):
    view, *_rest = ui
    hit = view.left_pane.toolbar.path_bar._crumbs.get_next_sibling()
    assert hit.has_css_class("fm-pathbar-hit")
    assert hit.get_cursor() is not None and hit.get_cursor().get_name() == "text"


def test_host_opens_terminals_also_for_servers(ui):
    from mfatfm import FileManagerView, Location, SftpBackend, SftpTarget

    plain, left, *_rest = ui
    target = SftpTarget(host="example.invalid")
    server = SftpBackend(target)
    assert plain.can_open_terminal(plain.left_pane.backend) and not plain.can_open_terminal(server)

    opened = []
    view = FileManagerView(left=str(left), askpass=None, open_terminal=opened.append)
    try:
        assert view.can_open_terminal(server)
        view._open_terminal(view.left_pane, str(left))
        view.left_pane.backend = server
        view._open_terminal(view.left_pane, "/srv")
        assert opened == [Location(path=str(left)), Location(path="/srv", target=target)]
    finally:
        view.shutdown()


def test_drag_offers_files_here_and_paths_on_a_server(ui, monkeypatch):
    from gi.repository import Gdk, GObject, Gtk
    from mfatfm import SftpBackend, SftpTarget
    from mfatfm.pane import DragItems

    view, *_rest = ui
    pane = view.left_pane
    label = Gtk.Label()
    source = Gtk.DragSource()
    label.add_controller(source)

    def offered(*names):
        _select(pane, *names)
        label.drag_position = next(i for i, e in enumerate(pane._entries) if e.name == names[0])
        values = []
        real = Gdk.ContentProvider.new_for_value
        with monkeypatch.context() as patch:
            patch.setattr(Gdk.ContentProvider, "new_for_value", lambda v: values.append(v) or real(v))
            formats = pane._on_drag_prepare(source, 0, 0).ref_formats()
        assert formats.contain_gtype(DragItems)
        return formats, values

    formats, _values = offered("alpha.txt")
    assert formats.contain_gtype(Gdk.FileList) and not formats.contain_gtype(GObject.TYPE_STRING)

    pane.backend = SftpBackend(SftpTarget(host="example.invalid"))
    pane._current_path = "/srv/web site"
    formats, values = offered("alpha.txt", "beta.txt")
    assert formats.contain_gtype(GObject.TYPE_STRING) and not formats.contain_gtype(Gdk.FileList)
    assert values[1] == "'/srv/web site/alpha.txt' '/srv/web site/beta.txt' "


def test_items_dropped_on_the_other_pane_go_there(ui):
    from mfatfm.pane import DragItems

    view, left, right, _settings = ui
    source, target = view.left_pane, view.right_pane
    items = DragItems(id(source), str(left), ["alpha.txt"])
    assert target._on_drop(None, items, -1, -1)
    assert _spin(lambda: (right / "alpha.txt").exists())
    assert not target._on_drop(None, DragItems(1, str(left), ["beta.txt"]), -1, -1)
