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

Uses GNOME Shell's native org.gnome.Shell.ShowOSD D-Bus method so indicators render as
native Wayland-safe bottom-centre pills without stealing focus.
"""

import glob
import logging

from gi.repository import Gio
from gi.repository import GLib

from solaar.i18n import _

logger = logging.getLogger(__name__)

_CAPS_POLL_MS = 120
_LED_RESCAN_TICKS = 35  # re-scan /sys/class/leds roughly every ~4.2s when no LEDs are cached

_shell_proxy = None
_caps_timer = None
_led_paths = []
_last_caps = None
_ticks = 0


def _get_shell_proxy():
    global _shell_proxy
    if _shell_proxy is not None:
        return _shell_proxy
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        proxy = Gio.DBusProxy.new_sync(
            bus,
            Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES | Gio.DBusProxyFlags.DO_NOT_CONNECT_SIGNALS,
            None,
            "org.gnome.Shell",
            "/org/gnome/Shell",
            "org.gnome.Shell",
            None,
        )
        if proxy.get_name_owner() is None:
            return None
        _shell_proxy = proxy
        return _shell_proxy
    except Exception as e:
        logger.debug("OSD: org.gnome.Shell unavailable (%s)", e)
        return None


def show(icon, label, level=None):
    """Show a native GNOME Shell OSD pill. level (optional) is a float in 0.0..1.0."""
    proxy = _get_shell_proxy()
    if proxy is None:
        return False
    params = {
        "icon": GLib.Variant("s", icon),
        "label": GLib.Variant("s", label),
    }
    if level is not None:
        clamped = max(0.0, min(1.0, float(level)))
        params["level"] = GLib.Variant("d", clamped)
    try:
        proxy.call(
            "ShowOSD",
            GLib.Variant("(a{sv})", (params,)),
            Gio.DBusCallFlags.NO_AUTO_START,
            1000,
            None,
            None,
        )
        return True
    except Exception as e:
        logger.debug("OSD: ShowOSD call failed (%s)", e)
        return False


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
        label = _("Backlight Off")
    else:
        label = _("Backlight · Level %d") % level
    return show("keyboard-brightness-symbolic", label, level=fraction)


def show_capslock(enabled):
    """Display the Caps Lock state OSD."""
    label = _("Caps Lock On") if enabled else _("Caps Lock Off")
    return show("caps-lock-symbolic", label)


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


def on_setting_changed(device, setting_class, values):
    """Hook for hardware-originated setting_changed events (e.g. keyboard backlight keys)."""
    name = getattr(setting_class, "name", None)
    if name == "backlight_level" and values:
        GLib.idle_add(show_backlight, device, values[-1])


def init():
    global _caps_timer, _last_caps, _led_paths, _ticks
    if _caps_timer is not None:
        return
    _ticks = 0
    _led_paths = _discover_capslock_leds()
    _last_caps = _read_capslock(_led_paths)
    _caps_timer = GLib.timeout_add(_CAPS_POLL_MS, _poll_capslock)


def uninit():
    global _caps_timer, _shell_proxy, _last_caps, _led_paths
    if _caps_timer is not None:
        GLib.source_remove(_caps_timer)
        _caps_timer = None
    _shell_proxy = None
    _last_caps = None
    _led_paths = []
