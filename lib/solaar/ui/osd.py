## Copyright (C) 2026  Solaar Contributors https://pwr-solaar.github.io/Solaar/
##
## This program is free software; you can redistribute it and/or modify
## it under the terms of the GNU General Public License as published by
## the Free Software Foundation; either version 2 of the License, or
## (at your option) any later version.
##
## This program is distributed in the hope that it will be useful,
## but WITHOUT ANY WARRANTY; without even the implied warranty of
## MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
## GNU General Public License for more details.
##
## You should have received a copy of the GNU General Public License along
## with this program; if not, write to the Free Software Foundation, Inc.,
## 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.

"""On-screen display (OSD) indicators for keyboard backlight level and Caps Lock state.

GNOME Shell 45+ denies external D-Bus callers on org.gnome.Shell.ShowOSD, so Solaar
renders its own lightweight, non-focus-stealing bottom-centre OSD pill via a persistent
XWayland/X11 popup helper (zero CPU while hidden, instant updates on repeated key taps),
falling back to transient replacing org.freedesktop.Notifications when no X11 display is
available.
"""

import glob
import json
import logging
import math
import os
import subprocess
import sys

from gi.repository import Gio
from gi.repository import GLib

try:
    from solaar.i18n import _
except Exception:
    _ = lambda s: s  # noqa: E731 — standalone --helper invocation skips full solaar.ui import

logger = logging.getLogger(__name__)

_CAPS_POLL_MS = 100
_LED_RESCAN_TICKS = 40  # re-scan /sys/class/leds roughly every ~4s when no LEDs are cached

_caps_timer = None
_led_paths = []
_last_caps = None
_ticks = 0

_helper_proc = None
_helper_disabled = False
_notify_proxy = None
_notify_id = 0


def _lib_root():
    # .../lib/solaar/ui/osd.py -> .../lib
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ensure_helper():
    """Start (or return) the persistent X11/XWayland floating OSD pill helper process."""
    global _helper_proc, _helper_disabled
    if _helper_disabled:
        return None
    if _helper_proc is not None and _helper_proc.poll() is None:
        return _helper_proc
    if not os.environ.get("DISPLAY"):
        _helper_disabled = True
        return None
    env = os.environ.copy()
    env["GDK_BACKEND"] = "x11"
    try:
        _helper_proc = subprocess.Popen(
            [sys.executable, "-u", os.path.abspath(__file__), "--helper"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
            bufsize=1,
            close_fds=True,
        )
        return _helper_proc
    except Exception as e:
        logger.debug("OSD: could not start popup helper (%s)", e)
        _helper_disabled = True
        return None


def _show_via_notifications(icon, label, level=None):
    """Fallback for pure-Wayland sessions without XWayland: transient replacing notification."""
    global _notify_proxy, _notify_id
    try:
        if _notify_proxy is None:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            proxy = Gio.DBusProxy.new_sync(
                bus,
                Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES | Gio.DBusProxyFlags.DO_NOT_CONNECT_SIGNALS,
                None,
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications",
                None,
            )
            if proxy.get_name_owner() is None:
                return False
            _notify_proxy = proxy
        hints = {
            "transient": GLib.Variant("b", True),
            "x-canonical-private-synchronous": GLib.Variant("s", "solaar-osd"),
        }
        if level is not None:
            pct = max(0, min(100, int(round(float(level) * 100))))
            hints["value"] = GLib.Variant("i", pct)
        res = _notify_proxy.call_sync(
            "Notify",
            GLib.Variant(
                "(susssasa{sv}i)",
                ("Solaar", _notify_id, icon, label, "", [], hints, 1600),
            ),
            Gio.DBusCallFlags.NO_AUTO_START,
            1000,
            None,
        )
        if res is not None:
            _notify_id = int(res[0])
        return True
    except Exception as e:
        _notify_proxy = None
        logger.debug("OSD: notification fallback failed (%s)", e)
        return False


def show(icon, label, level=None, active=True):
    """Display an on-screen indicator pill. level (optional) is a float in 0.0..1.0."""
    payload = {
        "icon": str(icon),
        "label": str(label),
        "level": None if level is None else max(0.0, min(1.0, float(level))),
        "active": bool(active),
    }
    proc = _ensure_helper()
    if proc is not None and proc.stdin is not None:
        try:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
            return True
        except Exception as e:
            logger.debug("OSD: helper pipe write failed (%s)", e)
            _stop_helper()
    return _show_via_notifications(payload["icon"], payload["label"], payload["level"])


def _stop_helper():
    global _helper_proc
    proc, _helper_proc = _helper_proc, None
    if proc is not None:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass


def show_backlight(device, level):
    """Display the keyboard backlight level OSD."""
    level = int(level)
    low, high = 0, 7
    if device is not None:
        for s in getattr(device, "settings", None) or ():
            if getattr(s, "name", None) == "backlight_level" and getattr(s, "range", None):
                low, high = s.range
                break
    span = max(1, int(high) - int(low))
    fraction = max(0.0, min(1.0, (level - int(low)) / span))
    if level <= int(low):
        label = _("Off")
        active = False
    else:
        label = _("Level %d") % level
        active = True
    return show("keyboard-brightness-symbolic", label, level=fraction, active=active)


def show_capslock(enabled):
    """Display the Caps Lock state OSD."""
    label = _("Caps Lock On") if enabled else _("Caps Lock Off")
    return show("caps-lock-symbolic", label, level=None, active=bool(enabled))


def _discover_capslock_leds():
    return sorted(glob.glob("/sys/class/leds/*::capslock/brightness"))


def _read_capslock(paths):
    """Return True if any Caps Lock LED is lit, False if all are 0, None if unreadable."""
    saw_any = False
    for path in paths:
        try:
            with open(path) as f:
                val = f.read().strip()
            saw_any = True
            if val and val != "0":
                return True
        except OSError:
            continue
    return False if saw_any else None


def refresh_leds():
    """Refresh cached sysfs Caps Lock LED paths (called when devices connect/disconnect)."""
    global _led_paths
    _led_paths = _discover_capslock_leds()


def _poll_capslock():
    global _last_caps, _ticks, _led_paths
    _ticks += 1
    if not _led_paths and _ticks % _LED_RESCAN_TICKS == 0:
        _led_paths = _discover_capslock_leds()
    state = _read_capslock(_led_paths)
    if state is None:
        # Cached sysfs paths may have vanished after a Bluetooth reconnect; rescan once
        _led_paths = _discover_capslock_leds()
        state = _read_capslock(_led_paths)
    if state is not None and _last_caps is not None and state != _last_caps:
        _last_caps = state
        show_capslock(state)
    elif state is not None and _last_caps is None:
        _last_caps = state
    return True


# HID++ 0x1982 (BACKLIGHT2) event 0 status codes that represent automatic
# hardware adjustments rather than user backlight key presses:
#   0x01 = critical battery forced off
#   0x02 / 0x03 = ambient light / proximity sensor (Automatic mode)
_BACKLIGHT_SUPPRESSED_STATUSES = frozenset({0x01, 0x02, 0x03})


def _show_backlight_once(device, level):
    """One-shot GLib.idle_add wrapper — MUST return GLib.SOURCE_REMOVE (False)."""
    show_backlight(device, level)
    return GLib.SOURCE_REMOVE


def _prewarm_helper_once():
    """One-shot GLib.idle_add wrapper — MUST return GLib.SOURCE_REMOVE (False)."""
    _ensure_helper()
    return GLib.SOURCE_REMOVE


def on_setting_changed(device, setting_class, values):
    """Hook for hardware-originated setting_changed events (e.g. keyboard backlight keys)."""
    name = getattr(setting_class, "name", None)
    if name == "backlight_level" and values:
        info = getattr(device, "_last_backlight_info", None)
        status = info[2] if isinstance(info, tuple) and len(info) >= 3 else None
        if status in _BACKLIGHT_SUPPRESSED_STATUSES:
            return
        GLib.idle_add(_show_backlight_once, device, values[-1])


def init():
    global _caps_timer, _last_caps, _led_paths, _ticks, _helper_disabled
    if _caps_timer is not None:
        return
    _ticks = 0
    _helper_disabled = False
    _led_paths = _discover_capslock_leds()
    _last_caps = _read_capslock(_led_paths)
    _caps_timer = GLib.timeout_add(_CAPS_POLL_MS, _poll_capslock)
    # Pre-warm the tiny popup helper in idle time so the first key press shows instantly
    if os.environ.get("DISPLAY"):
        GLib.idle_add(_prewarm_helper_once)


def uninit():
    global _caps_timer, _notify_proxy, _notify_id, _last_caps, _led_paths
    if _caps_timer is not None:
        GLib.source_remove(_caps_timer)
        _caps_timer = None
    _stop_helper()
    _notify_proxy = None
    _notify_id = 0
    _last_caps = None
    _led_paths = []


# ---------------------------------------------------------------------------
# Lightweight floating X11/XWayland OSD pill helper (python3 -m solaar.ui.osd)
# ---------------------------------------------------------------------------


def _rounded_rect(cr, x, y, w, h, r):
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _draw_osd_pill(cr, width, height, icon_pixbuf, label, level, active, alpha=1.0):
    """Render a sleek GNOME-style translucent dark capsule OSD pill using Cairo."""
    import cairo
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gdk
    from gi.repository import Pango
    from gi.repository import PangoCairo

    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)

    alpha = max(0.0, min(1.0, float(alpha)))
    if alpha <= 0.0:
        return
    if alpha < 1.0:
        cr.push_group()

    radius = height / 2.0
    # Dark translucent capsule matching GNOME Shell's native dark OSD
    _rounded_rect(cr, 0.5, 0.5, width - 1.0, height - 1.0, radius)
    cr.set_source_rgba(0.11, 0.11, 0.125, 0.93)
    cr.fill_preserve()
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
    cr.set_line_width(1.0)
    cr.stroke()

    # Left symbolic icon (optically centred vertically)
    icon_x = 18.0
    if icon_pixbuf is not None:
        iw = icon_pixbuf.get_width()
        ih = icon_pixbuf.get_height()
        iy = (height - ih) / 2.0
        cr.save()
        Gdk.cairo_set_source_pixbuf(cr, icon_pixbuf, icon_x, iy)
        cr.paint_with_alpha(0.95 if active else 0.45)
        cr.restore()
        content_x = icon_x + iw + 14.0
    else:
        content_x = 20.0

    # Text layout helper
    layout = PangoCairo.create_layout(cr)
    font = Pango.FontDescription("Cantarell, Inter, Sans Semibold 10.5")
    layout.set_font_description(font)
    layout.set_text(label, -1)
    ink_w, ink_h = layout.get_pixel_size()

    if level is not None:
        # Backlight pill: [icon] [progress capsule] [Level N / Off]
        right_pad = 20.0
        label_area_w = 54.0
        bar_x = content_x
        bar_w = max(60.0, width - bar_x - label_area_w - right_pad - 12.0)
        bar_h = 6.0
        bar_y = (height - bar_h) / 2.0

        # Track
        _rounded_rect(cr, bar_x, bar_y, bar_w, bar_h, bar_h / 2.0)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.18)
        cr.fill()

        # Filled portion
        fill_frac = max(0.0, min(1.0, float(level)))
        if fill_frac > 0.0:
            fill_w = max(bar_h, bar_w * fill_frac)
            _rounded_rect(cr, bar_x, bar_y, fill_w, bar_h, bar_h / 2.0)
            cr.set_source_rgba(0.98, 0.98, 1.0, 0.96)
            cr.fill()

        # Compact right-aligned level label
        lx = width - right_pad - ink_w
        ly = (height - ink_h) / 2.0
        cr.move_to(lx, ly)
        if active:
            cr.set_source_rgba(0.95, 0.95, 0.97, 0.92)
        else:
            cr.set_source_rgba(0.95, 0.95, 0.97, 0.52)
        PangoCairo.show_layout(cr, layout)
    else:
        # State pill (e.g. Caps Lock On / Off): [icon] [label] [status dot]
        ly = (height - ink_h) / 2.0
        cr.move_to(content_x, ly)
        if active:
            cr.set_source_rgba(0.97, 0.97, 0.99, 0.96)
        else:
            cr.set_source_rgba(0.95, 0.95, 0.97, 0.65)
        PangoCairo.show_layout(cr, layout)

        dot_r = 3.5
        dot_cx = width - 22.0
        dot_cy = height / 2.0
        cr.arc(dot_cx, dot_cy, dot_r, 0, 2 * math.pi)
        if active:
            cr.set_source_rgba(0.35, 0.64, 1.0, 0.98)
        else:
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.22)
        cr.fill()

    if alpha < 1.0:
        cr.pop_group_to_source()
        cr.paint_with_alpha(alpha)


def _load_symbolic_icon(icon_name, size=22):
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk
    from gi.repository import Gtk

    theme = Gtk.IconTheme.get_default()
    if theme is None:
        return None
    white = Gdk.RGBA(1.0, 1.0, 1.0, 1.0)
    for name in (icon_name, "input-keyboard-symbolic"):
        info = theme.lookup_icon(name, size, Gtk.IconLookupFlags.FORCE_SIZE)
        if info is not None:
            try:
                pixbuf, _was_sym = info.load_symbolic(white, white, white, white)
                return pixbuf
            except Exception:
                try:
                    return info.load_icon()
                except Exception:
                    continue
    return None


def _pill_size(level):
    return (292, 54) if level is not None else (206, 54)


def _run_helper():
    import cairo
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk
    from gi.repository import Gtk

    state = {"icon": None, "icon_name": None, "label": "", "level": None, "active": True, "alpha": 1.0}
    icon_cache = {}
    timers = {"hold": None, "fade": None}
    current = {"win": None, "area": None, "size": (0, 0)}

    def _on_draw(widget, cr):
        alloc = widget.get_allocation()
        _draw_osd_pill(
            cr,
            alloc.width,
            alloc.height,
            state["icon"],
            state["label"],
            state["level"],
            state["active"],
            alpha=state["alpha"],
        )
        return False

    def _cancel_timers():
        for k in ("hold", "fade"):
            if timers[k] is not None:
                GLib.source_remove(timers[k])
                timers[k] = None

    def _destroy_window():
        """Completely destroy the X11/XWayland window so no stale surface can ever linger."""
        win = current["win"]
        current["win"] = None
        current["area"] = None
        current["size"] = (0, 0)
        if win is not None:
            try:
                win.hide()
                win.destroy()
            except Exception:
                pass
            display = Gdk.Display.get_default()
            if display is not None:
                display.flush()

    def _fade_step():
        win = current["win"]
        area = current["area"]
        if win is None or area is None:
            timers["fade"] = None
            return False
        state["alpha"] -= 0.14
        if state["alpha"] <= 0.0:
            timers["fade"] = None
            state["alpha"] = 0.0
            _destroy_window()
            return False
        area.queue_draw()
        return True

    def _start_fade():
        timers["hold"] = None
        state["alpha"] = 1.0
        timers["fade"] = GLib.timeout_add(16, _fade_step)
        return False

    def _position_bottom_center(win, w, h):
        display = Gdk.Display.get_default()
        mon = None
        if display is not None:
            try:
                seat = display.get_default_seat()
                ptr = seat.get_pointer() if seat else None
                if ptr is not None:
                    _scr, px, py = ptr.get_position()
                    mon = display.get_monitor_at_point(px, py)
            except Exception:
                mon = None
            if mon is None:
                mon = display.get_primary_monitor() or (display.get_monitor(0) if display.get_n_monitors() > 0 else None)
        if mon is not None:
            geo = mon.get_geometry()
            x = geo.x + (geo.width - w) // 2
            y = geo.y + geo.height - h - 96
            win.move(x, y)

    def _ensure_window(w, h):
        # Recreate window if none exists or pill size changed (avoids XWayland resize artefacts)
        if current["win"] is not None and current["size"] == (w, h):
            return current["win"], current["area"]
        _destroy_window()
        win = Gtk.Window(type=Gtk.WindowType.POPUP)
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_accept_focus(False)
        win.set_focus_on_map(False)
        win.set_keep_above(True)
        win.set_app_paintable(True)
        win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)

        screen = win.get_screen()
        visual = screen.get_rgba_visual() if screen else None
        if visual is not None:
            win.set_visual(visual)

        area = Gtk.DrawingArea()
        area.set_size_request(w, h)
        area.connect("draw", _on_draw)
        win.add(area)
        win.set_default_size(w, h)

        def _make_click_through(widget):
            gdk_win = widget.get_window()
            if gdk_win is not None:
                gdk_win.input_shape_combine_region(cairo.Region(), 0, 0)

        win.connect("realize", _make_click_through)
        current["win"] = win
        current["area"] = area
        current["size"] = (w, h)
        return win, area

    def _show_payload(data):
        icon_name = data.get("icon") or "input-keyboard-symbolic"
        if icon_name not in icon_cache:
            icon_cache[icon_name] = _load_symbolic_icon(icon_name, 22)
        state["icon_name"] = icon_name
        state["icon"] = icon_cache[icon_name]
        state["label"] = data.get("label") or ""
        state["level"] = data.get("level")
        state["active"] = bool(data.get("active", True))
        state["alpha"] = 1.0

        w, h = _pill_size(state["level"])
        win, area = _ensure_window(w, h)
        _position_bottom_center(win, w, h)
        _cancel_timers()
        win.show_all()
        area.queue_draw()
        timers["hold"] = GLib.timeout_add(1400, _start_fade)

    fd = sys.stdin.fileno()
    os.set_blocking(fd, False)
    buf = bytearray()

    def _on_stdin(_source, condition):
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            _cancel_timers()
            _destroy_window()
            Gtk.main_quit()
            return False
        try:
            chunk = os.read(fd, 4096)
        except BlockingIOError:
            return True
        except OSError:
            _cancel_timers()
            _destroy_window()
            Gtk.main_quit()
            return False
        if not chunk:
            _cancel_timers()
            _destroy_window()
            Gtk.main_quit()
            return False
        buf.extend(chunk)
        last_payload = None
        while b"\n" in buf:
            idx = buf.index(b"\n")
            raw = bytes(buf[:idx])
            del buf[: idx + 1]
            if not raw.strip():
                continue
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                if isinstance(parsed, dict):
                    last_payload = parsed
            except Exception:
                pass
        if last_payload is not None:
            _show_payload(last_payload)
        return True

    GLib.io_add_watch(fd, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, _on_stdin)
    Gtk.main()


def _render_preview(out_path):
    """Render all OSD pill states onto a dark canvas PNG for visual QA."""
    import cairo

    samples = [
        ("keyboard-brightness-symbolic", "Level 4", 4 / 7.0, True),
        ("keyboard-brightness-symbolic", "Off", 0.0, False),
        ("caps-lock-symbolic", "Caps Lock On", None, True),
        ("caps-lock-symbolic", "Caps Lock Off", None, False),
    ]
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 380, 320)
    cr = cairo.Context(surf)
    cr.set_source_rgb(0.08, 0.09, 0.11)
    cr.paint()
    y = 24
    for icon_name, label, level, active in samples:
        w, h = _pill_size(level)
        x = (380 - w) // 2
        pill = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        pcr = cairo.Context(pill)
        _draw_osd_pill(pcr, w, h, _load_symbolic_icon(icon_name, 22), label, level, active)
        cr.set_source_surface(pill, x, y)
        cr.paint()
        y += h + 20
    surf.write_to_png(out_path)


if __name__ == "__main__":
    if "--helper" in sys.argv:
        _run_helper()
    elif "--render-preview" in sys.argv:
        idx = sys.argv.index("--render-preview")
        _render_preview(sys.argv[idx + 1])
