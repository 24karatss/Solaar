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

"""Theme for the redesigned window: colour tokens for dark and light, following GNOME's colour scheme."""

import logging
import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk  # NOQA: E402
from gi.repository import Gio  # NOQA: E402
from gi.repository import Gtk  # NOQA: E402

logger = logging.getLogger(__name__)

# Same values as the "Solaar" variable collection in the Figma design.
_TOKENS = {
    "dark": {
        "sf_window": "#222226",
        "sf_sidebar": "#2a2a2e",
        "sf_header": "#2e2e32",
        "sf_card": "#333337",
        "sf_card_hover": "#3a3a3e",
        "sf_stage": "#1d1d20",
        "sf_popover": "#38383c",
        "sf_fg": "#ffffff",
        "sf_dim": "#b4b4ba",
        "sf_faint": "#939399",
        "sf_border": "#3d3d42",
        "sf_border_strong": "#55555b",
        "sf_accent": "#78aeed",
        "sf_accent_bg": "#3584e4",
        "sf_accent_soft": "#253447",
        "sf_success": "#8ff0a4",
        "sf_warning": "#f8e45c",
        "sf_danger": "#ff7b63",
        "sf_line": "#4a4a50",
    },
    "light": {
        "sf_window": "#fafafb",
        "sf_sidebar": "#ebebed",
        "sf_header": "#ffffff",
        "sf_card": "#ffffff",
        "sf_card_hover": "#f1f1f3",
        "sf_stage": "#f4f4f6",
        "sf_popover": "#ffffff",
        "sf_fg": "#2a2a2e",
        "sf_dim": "#58585e",
        "sf_faint": "#6e6e74",
        "sf_border": "#dedee2",
        "sf_border_strong": "#c4c4ca",
        "sf_accent": "#1c71d8",
        "sf_accent_bg": "#3584e4",
        "sf_accent_soft": "#dce9fa",
        "sf_success": "#1b8553",
        "sf_warning": "#9c6e03",
        "sf_danger": "#c01c28",
        "sf_line": "#c3c3c9",
    },
}

_CSS_FILE = os.path.join(os.path.dirname(__file__), "style.css")

_tokens_provider = None
_rules_provider = None
_interface_settings = None
_dark = True
_rgba_cache = {}


def is_dark():
    return _dark


def color(name):
    """Cached RGBA for a token, for widgets drawn with cairo."""
    rgba = _rgba_cache.get(name)
    if rgba is None:
        rgba = Gdk.RGBA()
        rgba.parse(_TOKENS["dark" if _dark else "light"]["sf_" + name])
        _rgba_cache[name] = rgba
    return rgba


def _scheme_is_dark():
    if _interface_settings is not None:
        return _interface_settings.get_string("color-scheme") == "prefer-dark"
    return bool(Gtk.Settings.get_default().props.gtk_application_prefer_dark_theme)


def _apply(*_args):
    global _dark
    _dark = _scheme_is_dark()
    _rgba_cache.clear()
    Gtk.Settings.get_default().props.gtk_application_prefer_dark_theme = _dark
    tokens = _TOKENS["dark" if _dark else "light"]
    css = "".join(f"@define-color {name} {value};\n" for name, value in tokens.items())
    _tokens_provider.load_from_data(css.encode())
    # @define-color is resolved when rules are parsed, so reload the rules after the tokens
    _rules_provider.load_from_path(_CSS_FILE)
    for callback in list(_listeners):
        callback()


_listeners = []


def on_change(callback):
    if callback not in _listeners:
        _listeners.append(callback)


def off_change(callback):
    try:
        _listeners.remove(callback)
    except ValueError:
        pass


def init():
    global _tokens_provider, _rules_provider, _interface_settings
    if _tokens_provider is not None:
        return
    screen = Gdk.Screen.get_default()
    _tokens_provider = Gtk.CssProvider()
    _rules_provider = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_screen(screen, _tokens_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    Gtk.StyleContext.add_provider_for_screen(screen, _rules_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    source = Gio.SettingsSchemaSource.get_default()
    if source is not None and source.lookup("org.gnome.desktop.interface", True) is not None:
        schema = source.lookup("org.gnome.desktop.interface", True)
        if schema.has_key("color-scheme"):
            _interface_settings = Gio.Settings.new("org.gnome.desktop.interface")
            _interface_settings.connect("changed::color-scheme", _apply)
    try:
        _apply()
    except Exception as e:
        logger.warning("could not load the window theme: %s", e)
