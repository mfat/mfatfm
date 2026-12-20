"""Running file operations, shown in a header-bar popover as Nautilus does.

Each copy, move or delete runs on a worker thread and is listed here with
its progress, speed and time left, and a button to cancel it. The popover
does not block the window, so browsing continues while files are copied.
Widgets are refreshed from a timer; the worker only writes the shared
:class:`~mfatfm.progress.OperationProgress`.
"""

from __future__ import annotations

import collections
import logging
import time
from gettext import gettext as _, ngettext
from typing import Callable, Deque, List, Optional, Tuple

from gi.repository import GLib, GObject, Gtk, Pango

from .format_utils import safe_display_text
from .progress import OperationProgress

logger = logging.getLogger(__name__)

_RENDER_INTERVAL_MS = 250
_SPEED_WINDOW_SECONDS = 5.0
# Nautilus lists an operation once it has run (or will run) this long; one
# over sooner leaves no trace.
_MINIMUM_SECONDS = 2.0
# Finished operations stay listed until cleared; this many at most.
_MAX_FINISHED = 20
_ATTENTION_MS = 2000
# The least the ring shows while an operation runs.
_MINIMUM_ARC = 0.06

_css_installed = False


def _ensure_css() -> None:
    global _css_installed
    if _css_installed:
        return
    try:
        from gi.repository import Gdk

        provider = Gtk.CssProvider()
        # As Nautilus's needs-attention: the accent colour, on the button
        # node so it keeps the button's rounded shape; the button also grows
        # and settles back once, then the colour fades.
        css = """
@keyframes fm-operations-attention {
    0% { }
    12% {
        background-color: @accent_bg_color;
        color: @accent_fg_color;
        transform: scale(1.3);
    }
    30% {
        background-color: @accent_bg_color;
        color: @accent_fg_color;
        transform: scale(1);
    }
    100% { }
}
.fm-operations-attention > button {
    animation: fm-operations-attention 2s ease-in-out;
}
list.fm-operations-list {
    background: none;
}
"""
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(css)
        else:
            provider.load_from_data(css.encode(), -1)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        _css_installed = True
    except Exception:  # pragma: no cover - headless/test doubles
        logger.debug("Operations CSS install failed", exc_info=True)


def format_bytes(size_bytes: float) -> str:
    if size_bytes >= 1024 ** 3:
        return _("{size:.1f} GB").format(size=size_bytes / 1024 ** 3)
    if size_bytes >= 1024 ** 2:
        return _("{size:.1f} MB").format(size=size_bytes / 1024 ** 2)
    if size_bytes >= 1024:
        return _("{size:.1f} KB").format(size=size_bytes / 1024)
    return ngettext("{size} byte", "{size} bytes", int(size_bytes)).format(size=int(size_bytes))


def format_speed(bps: float) -> str:
    return _("{speed}/s").format(speed=format_bytes(bps))


def format_remaining(seconds: float) -> str:
    if seconds > 3600:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        return _("{hours}h {minutes}m left").format(hours=hours, minutes=minutes)
    if seconds > 60:
        return _("{minutes}m left").format(minutes=int(seconds // 60))
    return _("{seconds}s left").format(seconds=max(1, int(seconds)))


class Operation(GObject.Object):
    """One copy, move or delete: its progress and how it ended."""

    __gsignals__ = {
        "finished": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    RUNNING, DONE, FAILED, CANCELLED = "running", "done", "failed", "cancelled"

    def __init__(self, title: str, total_items: int, icon_name: str = "edit-copy-symbolic") -> None:
        super().__init__()
        self.title = title
        self.icon_name = icon_name
        self.progress = OperationProgress(total_items)
        self.state = self.RUNNING
        self.message = ""
        self.started = time.monotonic()
        self._samples: Deque[Tuple[float, int]] = collections.deque()
        #: Starts the same operation again (same items, same place), for a
        #: failed one; None when it cannot be retried.
        self.retry: Optional[Callable[[], None]] = None

    def cancel(self) -> None:
        self.progress.cancel()

    def finish(self, state: str, message: str = "") -> None:
        """Record how it ended (main thread)."""
        self.state = state
        self.message = message
        self.emit("finished")

    def speed(self, bytes_done: int) -> Optional[float]:
        """Recent throughput from a sliding window of samples."""
        now = time.monotonic()
        self._samples.append((now, bytes_done))
        cutoff = now - _SPEED_WINDOW_SECONDS
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
        if len(self._samples) < 2:
            return None
        (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
        if t1 - t0 <= 0 or b1 <= b0:
            return None
        return (b1 - b0) / (t1 - t0)


class OperationRow(Gtk.ListBoxRow):
    def __init__(self, operation: Operation, button: "OperationsButton") -> None:
        super().__init__()
        self.operation = operation
        self.set_activatable(False)
        self._owner = button
        # Hidden until it is worth showing (OperationsButton._worth_showing).
        self.shown = False
        self.finished_seen = False
        self.set_visible(False)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.set_size_request(380, -1)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(10)
        box.set_margin_end(6)

        self._icon = Gtk.Image.new_from_icon_name(operation.icon_name)
        self._icon.set_valign(Gtk.Align.CENTER)
        box.append(self._icon)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text.set_hexpand(True)
        self._title = Gtk.Label(label=safe_display_text(operation.title), xalign=0)
        self._title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self._title.set_max_width_chars(36)
        self._title.add_css_class("heading")
        text.append(self._title)
        self._bar = Gtk.ProgressBar()
        text.append(self._bar)
        self._detail = Gtk.Label(xalign=0)
        self._detail.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self._detail.set_max_width_chars(36)
        for css in ("caption", "dim-label", "numeric"):
            self._detail.add_css_class(css)
        text.append(self._detail)
        box.append(text)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        buttons.set_valign(Gtk.Align.CENTER)
        self._retry = self._button("view-refresh-symbolic", _("Retry"), self._on_retry)
        self._cancel = self._button("process-stop-symbolic", _("Cancel"), self._on_cancel)
        self._remove = self._button(
            "window-close-symbolic", _("Remove From List"), lambda *_a: self._owner.remove(self)
        )
        for button_widget in (self._retry, self._cancel, self._remove):
            buttons.append(button_widget)
        box.append(buttons)
        self.set_child(box)
        self.render()

    @staticmethod
    def _button(icon: str, tooltip: str, on_click) -> Gtk.Button:
        button = Gtk.Button.new_from_icon_name(icon)
        button.add_css_class("flat")
        button.add_css_class("circular")
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(tooltip)
        button.connect("clicked", on_click)
        return button

    def _on_cancel(self, _button) -> None:
        if self.operation.state == Operation.RUNNING:
            self.operation.cancel()
            self._cancel.set_sensitive(False)
            self._detail.set_text(_("Cancelling…"))

    def _on_retry(self, _button) -> None:
        self._owner.retry(self)

    def render(self) -> None:
        operation = self.operation
        snap = operation.progress.snapshot()
        running = operation.state == Operation.RUNNING
        self._cancel.set_visible(running)
        self._remove.set_visible(not running)
        self._retry.set_visible(operation.state == Operation.FAILED and callable(operation.retry))
        if not running:
            self._bar.set_visible(False)
            if operation.state == Operation.DONE:
                self._detail.set_text(operation.message or _("Done"))
            else:
                self._detail.set_text(
                    operation.message
                    or (_("Cancelled") if operation.state == Operation.CANCELLED else _("Failed"))
                )
                if operation.state == Operation.FAILED:
                    self._detail.remove_css_class("dim-label")
                    self._detail.add_css_class("error")
                    self._detail.set_wrap(True)
                    self._detail.set_ellipsize(Pango.EllipsizeMode.NONE)
            return
        if operation.progress.cancelled:
            return

        if snap.fraction is None:
            self._bar.pulse()
        else:
            self._bar.set_fraction(snap.fraction)

        parts: List[str] = []
        progress = operation.progress
        if progress.total_items > 1:
            parts.append(
                _("{done} of {total}").format(
                    done=min(progress.total_items, progress.items_done + 1),
                    total=progress.total_items,
                )
            )
        if snap.bytes_done or snap.bytes_total:
            if snap.bytes_total:
                parts.append(
                    _("{done} of {total}").format(
                        done=format_bytes(snap.bytes_done), total=format_bytes(snap.bytes_total)
                    )
                )
            else:
                parts.append(format_bytes(snap.bytes_done))
            bps = operation.speed(snap.bytes_done)
            if bps:
                parts.append(format_speed(bps))
                if snap.bytes_total:
                    remaining = max(0, snap.bytes_total - snap.bytes_done)
                    parts.append(format_remaining(remaining / bps))
        elif progress.current_name:
            parts.append(safe_display_text(progress.current_name))
        self._detail.set_text(" · ".join(parts) or _("Preparing…"))
        name = progress.current_name
        self._bar.set_tooltip_text(safe_display_text(name) if name else None)


def combined_fraction(operations: List[Operation]) -> Optional[float]:
    """Overall progress of the running operations, or None when unknown.

    Weighted by size, so a large copy and a tiny one do not average to a
    half. One that reports a fraction but no size counts as an average-sized
    one; one with no fraction yet is left out until it has one.
    """
    known = []
    for operation in operations:
        snap = operation.progress.snapshot()
        if snap.fraction is not None:
            known.append((float(snap.fraction), float(snap.bytes_total or 0)))
    if not known:
        return None
    sizes = [size for _fraction, size in known if size > 0]
    fallback = (sum(sizes) / len(sizes)) if sizes else 1.0
    total = sum(size if size > 0 else fallback for _fraction, size in known)
    done = sum(fraction * (size if size > 0 else fallback) for fraction, size in known)
    return max(0.0, min(1.0, done / total))


class OperationsButton(Gtk.MenuButton):
    """Header-bar button listing the window's copies, moves and deletions.

    Hidden while there are none. While any runs it shows a ring filling with
    their combined progress (a spinner until a size is known) and, for more
    than one, the count; once all are finished, a check (or a warning when
    one failed) until the list is cleared. Finished ones stay listed, as a
    history, until Clear Finished or their own ×.
    """

    def __init__(self) -> None:
        super().__init__()
        _ensure_css()
        self.add_css_class("flat")
        self.set_valign(Gtk.Align.CENTER)
        self.set_tooltip_text(_("Show Operations"))
        self.set_visible(False)

        face = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        self._ring = Gtk.DrawingArea()
        self._ring.set_content_width(16)
        self._ring.set_content_height(16)
        self._ring.set_valign(Gtk.Align.CENTER)
        self._ring.set_draw_func(self._draw_ring)
        self._ring.set_visible(False)
        self._status_icon = Gtk.Image()
        self._count = Gtk.Label()
        self._count.add_css_class("numeric")
        for widget in (self._spinner, self._ring, self._status_icon, self._count):
            face.append(widget)
        self.set_child(face)
        self._fraction = 0.0

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        content.set_margin_top(8)
        content.set_margin_bottom(8)
        content.set_margin_start(8)
        content.set_margin_end(8)
        header = Gtk.Label(label=_("Operations"), xalign=0)
        header.add_css_class("heading")
        content.append(header)
        # The popover is the card: rows sit straight on it with separators.
        self._list = Gtk.ListBox()
        self._list.set_show_separators(True)
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.add_css_class("fm-operations-list")
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_propagate_natural_height(True)
        scrolled.set_max_content_height(420)
        scrolled.set_child(self._list)
        content.append(scrolled)
        self._clear_button = Gtk.Button(label=_("Clear Finished"))
        self._clear_button.set_halign(Gtk.Align.END)
        self._clear_button.connect("clicked", lambda *_a: self.clear_finished())
        content.append(self._clear_button)
        popover = Gtk.Popover()
        popover.set_child(content)
        self.set_popover(popover)
        self._rows: List[OperationRow] = []
        self._timer: Optional[int] = None
        self._attention_id: Optional[int] = None

    @property
    def running(self) -> List[Operation]:
        return [row.operation for row in self._rows if row.operation.state == Operation.RUNNING]

    @property
    def operations(self) -> List[Operation]:
        """Every listed operation, newest first."""
        return [row.operation for row in self._rows]

    def add(self, operation: Operation) -> None:
        row = OperationRow(operation, self)
        self._rows.insert(0, row)
        self._list.prepend(row)
        operation.connect("finished", self._on_finished, row)
        if self._timer is None:
            self._timer = GLib.timeout_add(_RENDER_INTERVAL_MS, self._tick)
        self._refresh()

    def remove(self, row: OperationRow) -> None:
        if row not in self._rows:
            return
        self._rows.remove(row)
        self._list.remove(row)
        if not any(r.shown for r in self._rows):
            self.popdown()
        self._update_face()

    def clear_finished(self) -> None:
        for row in [r for r in self._rows if r.operation.state != Operation.RUNNING]:
            self.remove(row)

    def retry(self, row: OperationRow) -> None:
        """Start a failed operation again: the same items to the same place."""
        again = row.operation.retry
        if not callable(again):
            return
        self.remove(row)
        try:
            again()
        except Exception:
            logger.warning("Retrying an operation failed", exc_info=True)

    def _on_finished(self, operation: Operation, row: OperationRow) -> None:
        row.render()
        self._refresh()

    @staticmethod
    def _worth_showing(row: OperationRow) -> bool:
        """Nautilus shows an operation once elapsed + remaining > 2 s."""
        operation = row.operation
        if operation.state == Operation.FAILED:
            return True
        return time.monotonic() - operation.started >= _MINIMUM_SECONDS

    def _attention(self) -> None:
        """Pulse the button: something worth a look just happened."""
        self.remove_css_class("fm-operations-attention")
        self.add_css_class("fm-operations-attention")
        if self._attention_id is not None:
            GLib.source_remove(self._attention_id)

        def _done() -> bool:
            self.remove_css_class("fm-operations-attention")
            self._attention_id = None
            return False

        self._attention_id = GLib.timeout_add(_ATTENTION_MS, _done)

    def _refresh(self) -> None:
        popover = self.get_popover()
        list_open = popover is not None and popover.get_visible()
        trim = False
        for row in list(self._rows):
            operation = row.operation
            if not row.shown and self._worth_showing(row):
                row.shown = True
                row.set_visible(True)
                self._attention()
            if operation.state != Operation.RUNNING and not row.finished_seen:
                row.finished_seen = True
                if not row.shown:
                    # Over before it was worth a row: gone without a trace,
                    # as in Nautilus (the pane's refresh shows the result).
                    self.remove(row)
                    continue
                trim = True
                self._attention()
                if operation.state == Operation.FAILED and not list_open and self.get_mapped():
                    self.popup()
        if trim:
            finished = [r for r in self._rows if r.operation.state != Operation.RUNNING]
            for row in finished[_MAX_FINISHED:]:
                self.remove(row)
        self._update_face()

    def _tick(self) -> bool:
        for row in self._rows:
            if row.operation.state == Operation.RUNNING:
                row.render()
        self._refresh()
        if not self.running:
            self._timer = None
            return False
        return True

    def _update_face(self) -> None:
        shown = [row for row in self._rows if row.shown]
        self.set_visible(bool(shown))
        self._clear_button.set_visible(any(r.operation.state != Operation.RUNNING for r in shown))
        running = [row.operation for row in shown if row.operation.state == Operation.RUNNING]
        if running:
            self._status_icon.set_visible(False)
            self._count.set_text(str(len(running)))
            # One operation is just the ring; the number says there are more.
            self._count.set_visible(len(running) > 1)
            fraction = combined_fraction(running)
            if fraction is None:
                # No size known yet: nothing to fill a ring with.
                self._ring.set_visible(False)
                self._spinner.set_visible(True)
                self._spinner.start()
                self.set_tooltip_text(
                    ngettext(
                        "{count} operation running", "{count} operations running", len(running)
                    ).format(count=len(running))
                )
                return
            self._spinner.stop()
            self._spinner.set_visible(False)
            self._fraction = fraction
            self._ring.set_visible(True)
            self._ring.queue_draw()
            self.set_tooltip_text(
                ngettext(
                    "{count} operation running ({percent}%)",
                    "{count} operations running ({percent}%)",
                    len(running),
                ).format(count=len(running), percent=int(fraction * 100))
            )
            return
        self._spinner.stop()
        self._spinner.set_visible(False)
        self._ring.set_visible(False)
        self._count.set_visible(False)
        failed = any(row.operation.state == Operation.FAILED for row in shown)
        self._status_icon.set_from_icon_name(
            "dialog-warning-symbolic" if failed else "object-select-symbolic"
        )
        self._status_icon.set_visible(True)
        self.set_tooltip_text(_("Show Operations"))

    def _draw_ring(self, area, cr, width, height) -> None:
        """The done part clockwise from the top, the rest at a quarter."""
        import math

        color = area.get_color()
        line = 2.5
        radius = (min(width, height) - line) / 2.0
        if radius <= 0:
            return
        start = -math.pi / 2
        cr.translate(width / 2.0, height / 2.0)
        cr.set_line_width(line)
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha * 0.25)
        cr.arc(0, 0, radius, 0, 2 * math.pi)
        cr.stroke()
        # Never an empty ring: the first percent of a large copy would read
        # as nothing happening.
        shown = max(self._fraction, _MINIMUM_ARC)
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.arc(0, 0, radius, start, start + shown * 2 * math.pi)
        cr.stroke()

    def shutdown(self) -> None:
        for source in (self._timer, self._attention_id):
            if source is not None:
                try:
                    GLib.source_remove(source)
                except Exception:
                    pass
        self._timer = self._attention_id = None
