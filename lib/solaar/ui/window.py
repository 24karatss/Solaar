## Copyright (C) 2012-2013  Daniel Pavel
## Copyright (C) 2014-2024  Solaar Contributors https://pwr-solaar.github.io/Solaar/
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

import logging
import subprocess

from enum import Enum
from enum import IntEnum

import gi

from gi.repository.GObject import TYPE_PYOBJECT
from logitech_receiver.common import NamedInt

from solaar import NAME
from solaar import __version__
from solaar.i18n import _
from solaar.i18n import ngettext

from . import action
from . import action_pane
from . import config_panel
from . import device_assets
from . import device_stage
from . import diversion_rules
from . import icons
from . import rules_page
from . import style
from .about import about
from .common import ui_async

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk  # NOQA: E402
from gi.repository import GLib  # NOQA: E402
from gi.repository import Gtk  # NOQA: E402
from gi.repository import Pango  # NOQA: E402

logger = logging.getLogger(__name__)

try:
    gi.check_version("3.7.4")
    _CAN_SET_ROW_NONE = None
except (ValueError, AttributeError):
    _CAN_SET_ROW_NONE = ""


class Column(IntEnum):
    """Columns of tree model."""

    PATH = 0
    NUMBER = 1
    ACTIVE = 2
    NAME = 3
    ICON = 4
    STATUS_TEXT = 5
    STATUS_ICON = 6
    DEVICE = 7


_COLUMN_TYPES = (str, int, bool, str, str, str, str, TYPE_PYOBJECT)
_TREE_SEPATATOR = (None, 0, False, None, None, None, None, None)
assert len(_TREE_SEPATATOR) == len(_COLUMN_TYPES)
assert len(_COLUMN_TYPES) == len(Column)


class GtkSignal(Enum):
    CHANGED = "changed"
    CLICKED = "clicked"
    DELETE_EVENT = "delete-event"


_SIDEBAR_WIDTH = 248


def _icon(name, size=16):
    theme = Gtk.IconTheme.get_default()
    if name and not name.endswith("-symbolic") and theme.has_icon(name + "-symbolic"):
        name = name + "-symbolic"
    image = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.MENU)
    image.set_pixel_size(size)
    return image


def _label(text="", *classes, xalign=0, ellipsize=False):
    label = Gtk.Label(label=text, xalign=xalign)
    for c in classes:
        label.get_style_context().add_class(c)
    if ellipsize:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    return label


def _sentence(text):
    text = str(text).strip()
    return text[:1].upper() + text[1:].lower() if text else text


def _flat_button(icon_name, tooltip, clicked=None):
    b = Gtk.Button()
    b.set_relief(Gtk.ReliefStyle.NONE)
    b.get_style_context().add_class("sf-icon-button")
    b.add(_icon(icon_name))
    b.set_tooltip_text(tooltip)
    if clicked is not None:
        b.connect(GtkSignal.CLICKED.value, clicked)
    return b


def _menu_button(icon_name, tooltip, items):
    """A header button with a popover menu. items: list of (label, callback) or None for a separator."""
    button = Gtk.MenuButton()
    button.set_relief(Gtk.ReliefStyle.NONE)
    button.get_style_context().add_class("sf-icon-button")
    button.set_valign(Gtk.Align.CENTER)
    button.add(_icon(icon_name))
    button.set_tooltip_text(tooltip)
    popover = Gtk.Popover()
    popover.get_style_context().add_class("sf-popover")
    popover.get_style_context().add_class("sf-menu")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    button._items = {}
    for item in items:
        if item is None:
            box.pack_start(Gtk.Separator(margin_top=4, margin_bottom=4), False, False, 0)
            continue
        text, callback = item
        model_button = Gtk.ModelButton(text=text)
        model_button.connect(GtkSignal.CLICKED.value, lambda _b, cb=callback: cb())
        box.pack_start(model_button, False, False, 0)
        button._items[text] = model_button
    box.show_all()
    popover.add(box)
    button.set_popover(popover)
    return button


def _sidebar_action(icon_name, text, clicked):
    b = Gtk.Button()
    b.get_style_context().add_class("sf-sidebar-action")
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    row.pack_start(_icon(icon_name), False, False, 0)
    row.pack_start(_label(text), False, False, 0)
    b.add(row)
    b.connect(GtkSignal.CLICKED.value, clicked)
    return b


def _first_receiver():
    item = _model.get_iter_first() if _model else None
    while item:
        device = _model.get_value(item, Column.DEVICE)
        if device is not None and device.kind is None and not getattr(device, "isDevice", False):
            return device
        item = _model.iter_next(item)
    return None


def _pair_new_device(*_args):
    receiver = _find_selected_device()
    if receiver is None or receiver.kind is not None:
        receiver = _first_receiver()
    if receiver is not None:
        action.pair(_window, receiver)
        return
    dialog = Gtk.MessageDialog(
        transient_for=_window,
        modal=True,
        message_type=Gtk.MessageType.INFO,
        buttons=Gtk.ButtonsType.NONE,
        text=_("Pair a Bluetooth device in Settings"),
    )
    dialog.format_secondary_text(
        _("Solaar pairs devices that use a Logitech receiver. Bluetooth devices pair in Settings → Bluetooth, then show up here.")
    )
    dialog.add_button(_("Close"), Gtk.ResponseType.CLOSE)
    dialog.add_button(_("Bluetooth settings"), Gtk.ResponseType.OK)
    response = dialog.run()
    dialog.destroy()
    if response == Gtk.ResponseType.OK:
        try:
            subprocess.Popen(["gnome-control-center", "bluetooth"])
        except OSError as e:
            logger.warning("could not open Bluetooth settings: %s", e)


def _unpair_current_device(*_args):
    device = _find_selected_device()
    if device is not None and device.kind is not None:
        action.unpair(_window, device)


def _toggle_setting_locks(*_args):
    show = not config_panel.locks_visible()
    config_panel.set_locks_visible(show)
    if _header is not None and "locks" in _header._main._menu._items:
        _header._main._menu._items["locks"].set_property(
            "text", _("Hide setting locks") if show else _("Show setting locks")
        )


def _confirm_discard_rules():
    if _rules_page is None or not _rules_page.dirty():
        return True
    dialog = Gtk.MessageDialog(
        transient_for=_window,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.NONE,
        text=_("You have unsaved rule changes"),
    )
    dialog.format_secondary_text(_("Save your rule changes before quitting, or discard them."))
    dialog.add_button(_("Discard"), Gtk.ResponseType.NO)
    dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    dialog.add_button(_("Save"), Gtk.ResponseType.YES)
    response = dialog.run()
    dialog.destroy()
    if response == Gtk.ResponseType.YES:
        return _rules_page.save()
    return response == Gtk.ResponseType.NO


def _quit_app(*_args):
    if _confirm_discard_rules():
        destroy()


_rules_mode = False


def _open_rules(*_args):
    """Show the Rules page in place of a device."""
    global _rules_mode
    if _rules_mode:
        return
    _close_action_pane()
    _rules_mode = True
    selection = _tree.get_selection()
    if selection.get_selected()[1] is not None:
        selection.unselect_all()  # triggers _device_selected -> _show_rules_page once
    else:
        _show_rules_page()


def _open_rules_for_control(control_name):
    _open_rules()
    if _rules_page is not None:
        _rules_page.focus_control(control_name)


def _show_rules_page():
    main = _header._main
    main._title.set_text(_("Rules"))
    main._tabs.set_visible(False)
    main._battery.set_visible(False)
    main._pill.set_visible(False)
    main._menu.set_visible(False)
    main._rules.set_visible(True)
    _statusbar.set_visible(True)
    for item in (_statusbar._link, _statusbar._host):
        item.set_visible(False)
    _rules_dirty(_rules_page.changes())
    _sidebar._rules_button.get_style_context().add_class("selected")
    _pages.set_visible_child_name("rules")


def _leave_rules():
    global _rules_mode
    _rules_mode = False
    _header._main._rules.set_visible(False)
    _statusbar._note.set_visible(False)
    _sidebar._rules_button.get_style_context().remove_class("selected")


def _rules_dirty(changes):
    if _header is None or _statusbar is None:
        return  # still building the window
    main = _header._main
    main._rules_save.set_sensitive(changes > 0)
    main._rules_discard.set_sensitive(changes > 0)
    note = _statusbar._note
    if changes:
        note.set_text(ngettext("%d unsaved change", "%d unsaved changes", changes) % changes)
    else:
        note.set_text(_("All changes saved"))
    note.set_visible(_rules_mode)


def _open_full_rules_editor():
    diversion_rules.show_window(_model)


def _create_sidebar():
    sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    sidebar.get_style_context().add_class("sf-sidebar")
    sidebar.set_size_request(_SIDEBAR_WIDTH, -1)
    sidebar.set_margin_start(0)

    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=12)
    inner.set_margin_top(8)
    sidebar.pack_start(inner, True, True, 0)

    inner.pack_start(_label(_("Devices"), "sf-sidebar-caption"), False, False, 0)

    listbox = Gtk.ListBox()
    listbox.get_style_context().add_class("sf-sidebar-list")
    listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
    listbox.connect("row-selected", _sidebar_row_selected)
    none = _label(_("None connected"), "sf-faint")
    none.set_margin_start(10)
    inner.pack_start(none, False, False, 0)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.add(listbox)
    inner.pack_start(scroll, True, True, 0)

    inner.pack_end(_sidebar_action("list-add", _("Pair new device"), _pair_new_device), False, False, 0)
    rules = _sidebar_action("view-list", _("Rules"), _open_rules)
    inner.pack_end(rules, False, False, 0)
    sidebar._rules_button = rules

    sidebar._list = listbox
    sidebar._none = none
    sidebar._rows = {}
    return sidebar


def _device_row_widget():
    row = Gtk.ListBoxRow()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    icon_box = Gtk.Box()
    icon_box.get_style_context().add_class("sf-device-icon")
    icon_box.set_size_request(32, 32)
    row._icon = _icon("input-mouse")
    row._icon.set_halign(Gtk.Align.CENTER)
    row._icon.set_valign(Gtk.Align.CENTER)
    icon_box.set_center_widget(row._icon)
    box.pack_start(icon_box, False, False, 0)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
    text.set_valign(Gtk.Align.CENTER)
    row._name = _label("", "sf-row-name", ellipsize=True)
    row._detail = _label("", "sf-row-detail", ellipsize=True)
    text.pack_start(row._name, False, False, 0)
    text.pack_start(row._detail, False, False, 0)
    box.pack_start(text, True, True, 0)
    row.add(box)
    row.show_all()
    return row


def _connection_text(device):
    if device.kind is None:
        return _("Receiver")
    if device.receiver is None or getattr(device.receiver, "isDevice", False):
        return _("Bluetooth") if getattr(device, "bluetooth", True) else _("USB")
    return _("Receiver")


_syncing = False


def _sync_sidebar():
    """Mirror the device model in the sidebar list."""
    global _syncing
    if _sidebar is None:
        return
    keys = []
    item = _model.get_iter_first()
    stack = []
    while item or stack:
        if item is None:
            item = _model.iter_next(stack.pop())
            continue
        device = _model.get_value(item, Column.DEVICE)
        path = _model.get_value(item, Column.PATH)
        if path is not None and device is not None:
            key = (path, _model.get_value(item, Column.NUMBER))
            keys.append(key)
            row = _sidebar._rows.get(key)
            if row is None:
                row = _device_row_widget()
                row._key = key
                _sidebar._rows[key] = row
                _sidebar._list.add(row)
            online = bool(_model.get_value(item, Column.ACTIVE))
            row._name.set_text(_model.get_value(item, Column.NAME) or "")
            status = _model.get_value(item, Column.STATUS_TEXT) or ""
            detail = [status] if status else []
            detail.append(_connection_text(device) if online or device.kind is None else _("Offline"))
            row._detail.set_text(" · ".join(detail))
            row._icon.set_from_icon_name(_symbolic(_model.get_value(item, Column.ICON)), Gtk.IconSize.MENU)
            ctx = row.get_style_context()
            (ctx.remove_class if online or device.kind is None else ctx.add_class)("sf-offline")
        child = _model.iter_children(item)
        if child is not None:
            stack.append(item)
            item = child
        else:
            item = _model.iter_next(item)

    _syncing = True
    try:
        for key in list(_sidebar._rows):
            if key not in keys:
                _sidebar._list.remove(_sidebar._rows.pop(key))
        for index, key in enumerate(keys):
            row = _sidebar._rows[key]
            if row.get_index() != index:
                _sidebar._list.remove(row)
                _sidebar._list.insert(row, index)
        selected = _find_selected_device_id()
        row = _sidebar._rows.get(selected) if selected else None
        if row is not None:
            _sidebar._list.select_row(row)
        else:
            _sidebar._list.unselect_all()
    finally:
        _syncing = False
    _sidebar._none.set_visible(not keys)


def _symbolic(icon_name):
    if not icon_name:
        return "input-mouse-symbolic"
    theme = Gtk.IconTheme.get_default()
    return icon_name + "-symbolic" if theme.has_icon(icon_name + "-symbolic") else icon_name


def _sidebar_row_selected(_listbox, row):
    if _syncing or row is None:
        return
    if _rules_mode:
        _leave_rules()
    path, number = row._key
    select(path, number)


def _create_headerbar():
    titlebar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)

    side = Gtk.HeaderBar()
    side.get_style_context().add_class("sf-sidebar-header")
    side.set_size_request(_SIDEBAR_WIDTH, -1)
    side.set_show_close_button(True)
    side.set_decoration_layout("menu:")
    side.pack_start(_label(NAME, "sf-app-title"))
    side.pack_end(
        _menu_button(
            "open-menu",
            _("Main menu"),
            [(_("Rules"), _open_rules), (_("About %s") % NAME, about.show), None, (_("Quit %s") % NAME, _quit_app)],
        )
    )
    titlebar.pack_start(side, False, False, 0)

    main = Gtk.HeaderBar()
    main.get_style_context().add_class("sf-main-header")
    main.set_show_close_button(True)
    main.set_decoration_layout(":close")
    main._title = _label(NAME, "sf-page-title", ellipsize=True)
    main._title.set_max_width_chars(28)
    main.pack_start(main._title)

    main._tabs = Gtk.StackSwitcher()
    main._tabs.get_style_context().add_class("sf-tabs")
    main._tabs.set_spacing(2)
    main._tabs.set_valign(Gtk.Align.CENTER)
    main.set_custom_title(main._tabs)

    main._menu = _menu_button(
        "view-more",
        _("Device menu"),
        [(_("Show setting locks"), _toggle_setting_locks), None, (_("Unpair"), _unpair_current_device)],
    )
    main._menu._items["locks"] = main._menu._items[_("Show setting locks")]
    main.pack_end(main._menu)

    # Rules page actions, as in the design: + Discard Save
    main._rules = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    main._rules.set_valign(Gtk.Align.CENTER)
    add = _flat_button("list-add", _("Add a rule"), lambda *_a: _rules_page.add_rule())
    main._rules.pack_start(add, False, False, 0)
    main._rules_discard = Gtk.Button(label=_("Discard"))
    main._rules_discard.get_style_context().add_class("sf-flat")
    main._rules_discard.connect(GtkSignal.CLICKED.value, lambda *_a: _rules_page.discard())
    main._rules.pack_start(main._rules_discard, False, False, 0)
    main._rules_save = Gtk.Button(label=_("Save"))
    main._rules_save.get_style_context().add_class("sf-suggested")
    main._rules_save.get_style_context().add_class("small")
    main._rules_save.connect(GtkSignal.CLICKED.value, lambda *_a: _rules_page.save())
    main._rules.pack_start(main._rules_save, False, False, 0)
    main._rules.show_all()
    main._rules.set_no_show_all(True)
    main._rules.set_visible(False)
    main.pack_end(main._rules)

    pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    pill.get_style_context().add_class("sf-pill")
    pill.set_valign(Gtk.Align.CENTER)
    pill._dot = Gtk.Box()
    pill._dot.get_style_context().add_class("sf-dot")
    pill._dot.set_size_request(7, 7)
    pill._dot.set_valign(Gtk.Align.CENTER)
    pill._text = _label(_("Connected"))
    pill.pack_start(pill._dot, False, False, 0)
    pill.pack_start(pill._text, False, False, 0)
    main.pack_end(pill)
    main._pill = pill

    # Header battery readout, immediately to the left of the Connected pill
    batt = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    batt.get_style_context().add_class("sf-header-battery")
    batt.set_valign(Gtk.Align.CENTER)
    batt._icon = _icon("battery-good", 14)
    batt._text = _label("")
    batt.pack_start(batt._icon, False, False, 0)
    batt.pack_start(batt._text, False, False, 0)
    main.pack_end(batt)
    main._battery = batt

    titlebar.pack_start(main, True, True, 0)
    titlebar.show_all()
    titlebar._main = main
    return titlebar


def _scrolled(child):
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.add(child)
    return scroll


def _group(title, child):
    group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    group.pack_start(_label(title, "sf-group-title"), False, False, 0)
    group.pack_start(child, False, False, 0)
    return group


def _create_battery_card():
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    card.get_style_context().add_class("sf-card")
    card.get_style_context().add_class("sf-battery-card")
    top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    card._level = _label("", "sf-numeric")
    top.pack_start(card._level, False, False, 0)

    card._badge = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    card._badge.get_style_context().add_class("sf-badge")
    card._badge.set_valign(Gtk.Align.CENTER)
    dot = Gtk.Box()
    dot.get_style_context().add_class("sf-dot")
    dot.set_size_request(7, 7)
    dot.set_valign(Gtk.Align.CENTER)
    card._badge_text = _label("")
    card._badge.pack_start(dot, False, False, 0)
    card._badge.pack_start(card._badge_text, False, False, 0)

    card._power = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    card._power.get_style_context().add_class("sf-badge")
    card._power.get_style_context().add_class("neutral")
    card._power.set_valign(Gtk.Align.CENTER)
    card._power_icon = _icon("battery-good", 12)
    card._power_text = _label("")
    card._power.pack_start(card._power_icon, False, False, 0)
    card._power.pack_start(card._power_text, False, False, 0)

    top.pack_end(card._power, False, False, 0)
    top.pack_end(card._badge, False, False, 0)
    card.pack_start(top, False, False, 0)

    card._bar = Gtk.LevelBar()
    card._bar.get_style_context().add_class("sf-battery")
    card._bar.set_min_value(0)
    card._bar.set_max_value(100)
    for name in ("low", "high", "full"):
        card._bar.remove_offset_value(name)
    card.pack_start(card._bar, False, False, 0)
    return card


# Where things sit on each tab, relative to the Figma frames' 950×686 reference stage:
# picture (x or None to centre, y, width, height) and settings column (x or None, width, top or None to centre)
_FRAMES = {
    ("tuning", False): ((90, 73, 333, 520), (500, 400, None)),
    ("tuning", True): ((None, 36, 600, 268), (None, 560, 328)),
    ("device", False): ((110, 115, 300, 457), (490, 400, None)),
    ("device", True): ((50, 254, 400, 178), (490, 400, None)),
    ("controls", True): (None, (None, 520, -1)),  # bottom-aligned strip (e.g. Media keys first)
    ("controls", None): (None, (None, 620, 32)),  # no picture: the plain list of settings
}


def _compute_column_rect(spec, width, height, scroll=None):
    """Return (x, y, w, h) for a settings column inside an overlay of size (width, height)."""
    x, target_w, top = spec
    if top == -1:
        col_w = max(200, min(target_w, width - 32))
        stack_dy = max(0, int((height - 686) / 2))
        nat_h = 64
        if scroll is not None:
            child = scroll.get_child()
            target = child.get_child() if isinstance(child, Gtk.Bin) and child.get_child() is not None else scroll
            _min_h, nat_h = target.get_preferred_height_for_width(col_w)
            nat_h = max(1, nat_h)
        sh = min(nat_h, max(40, height - 44))
        sx = int((width - col_w) / 2)
        sy = max(0, height - 22 - stack_dy - sh)
        return (sx, sy, col_w, sh)

    if x is None:
        col_w = max(280, min(target_w, width - 48))
        sx = int((width - col_w) / 2)
        stack_dy = max(0, int((height - 686) / 2)) if (top is not None and top > 32) else 0
        sy = stack_dy + (int(top * min(1.0, height / 686.0)) if top is not None else 0)
        sh = max(1, height - sy)
        return (sx, sy, col_w, sh)

    eff_w = min(950, width)
    origin_x = int((width - eff_w) / 2)
    pad = 24 if eff_w < 820 else 48
    col_w = max(280, min(target_w, int(eff_w * 0.48) - pad // 2))
    sx = origin_x + eff_w - pad - col_w
    return (sx, 0, col_w, height)


def _apply_column_layout(page, width, height):
    spec = getattr(page, "_column_spec", None)
    if spec is None or width <= 0 or height <= 0:
        return
    if getattr(page, "_last_col_spec", None) == spec:
        return
    page._last_col_spec = spec
    x, _target_w, top = spec
    scroll, column = page._scroll, page._column
    scroll.set_margin_start(0)
    scroll.set_margin_end(0)
    scroll.set_margin_top(0)
    scroll.set_margin_bottom(0)
    scroll.set_size_request(-1, -1)
    column.set_size_request(-1, -1)
    if top == -1:
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER)
        column.set_valign(Gtk.Align.END)
        column.set_margin_top(0)
        column.set_margin_bottom(0)
    elif x is None:
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC if top == 32 else Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        column.set_valign(Gtk.Align.START if top is not None else Gtk.Align.CENTER)
        column.set_margin_top(0)
        column.set_margin_bottom(24 if top is not None else 0)
    else:
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        column.set_valign(Gtk.Align.CENTER)
        column.set_margin_top(20)
        column.set_margin_bottom(20)
    page.queue_resize()


def _stage_page(column, with_links=False):
    """Responsive stage: device picture with a settings column overlaid without fixed-size clipping."""
    overlay = Gtk.Overlay()
    overlay.set_hexpand(True)
    overlay.set_vexpand(True)
    overlay.get_style_context().add_class("sf-stage")
    stage = device_stage.DeviceStage()
    overlay.add(stage)
    icon = Gtk.Image()
    icon.set_pixel_size(128)
    icon.get_style_context().add_class("sf-faint")
    icon.set_halign(Gtk.Align.START)
    icon.set_valign(Gtk.Align.CENTER)
    icon.set_no_show_all(True)
    overlay.add_overlay(icon)
    overlay.set_overlay_pass_through(icon, True)
    links = None
    if with_links:
        # under the settings column, so it can never take a click meant for a control
        links = Gtk.DrawingArea()
        overlay.add_overlay(links)
        overlay.set_overlay_pass_through(links, True)
        links.connect("draw", _draw_panel_links)
    scroll = _scrolled(column)
    scroll.set_propagate_natural_width(False)
    overlay.add_overlay(scroll)
    if links is not None:
        scroll.get_vadjustment().connect("value-changed", lambda *_a: links.queue_draw())

    def _on_get_child_position(_ov, widget, alloc):
        if widget is not scroll:
            return False
        spec = getattr(overlay, "_column_spec", None)
        if spec is None:
            return False
        ov_alloc = overlay.get_allocation()
        w, h = ov_alloc.width, ov_alloc.height
        if w <= 1 or h <= 1:
            return False
        sx, sy, sw, sh = _compute_column_rect(spec, w, h, scroll)
        alloc.x, alloc.y, alloc.width, alloc.height = sx, sy, sw, sh
        return True

    overlay.connect("get-child-position", _on_get_child_position)
    if links is not None:
        overlay.connect("size-allocate", lambda *_a: links.queue_draw())
    overlay._stage, overlay._icon, overlay._scroll, overlay._column, overlay._links = stage, icon, scroll, column, links
    overlay._column_spec = None
    return overlay


def _place_column(page, spec):
    """Put a page's settings column where the design has it, adapting to the current stage size."""
    page._column_spec = spec
    alloc = page.get_allocation()
    _apply_column_layout(page, alloc.width if alloc.width > 1 else 950, alloc.height if alloc.height > 1 else 686)


def _create_device_page(config_pages):
    page = Gtk.Stack()
    page.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
    page.set_transition_duration(80)

    # buttons or keys: responsive stage on the left + collapsible right ActionPane
    controls_stage = _stage_page(config_pages["controls"])
    hint = _label(_("Select a button to change what it does"), "sf-hint", xalign=0.5)
    hint.set_halign(Gtk.Align.CENTER)
    hint.set_valign(Gtk.Align.END)
    hint.set_margin_bottom(24)
    controls_stage._stage.add_overlay(hint)
    controls_stage._stage.hint = hint

    controls_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
    controls_wrap.get_style_context().add_class("sf-stage")
    controls_wrap.pack_start(controls_stage, True, True, 0)
    pane = action_pane.ActionPane(
        pretty_action=_pretty_action,
        on_edit_rules=_open_rules_for_control,
        on_rules_changed=_rules_changed_from_pane,
        on_close=lambda: controls_stage._stage.set_selected(None),
    )
    controls_wrap.pack_end(pane, False, False, 0)
    page.add_titled(controls_wrap, "controls", _("Buttons"))

    # point and scroll or backlight
    tuning = _stage_page(config_pages["tuning"], with_links=True)
    page.add_titled(tuning, "tuning", _("Point and scroll"))

    # device: battery, host switching, details
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
    battery = _create_battery_card()
    battery_group = _group(_("Battery"), battery)
    column.pack_start(battery_group, False, False, 0)
    column.pack_start(config_pages["device"], False, False, 0)
    details = config_panel.group_list("device", "Details")
    device = _stage_page(column)
    page.add_titled(device, "device", _("Device"))

    page.connect("notify::visible-child", lambda *_a: _close_action_pane())

    page._controls_wrap = controls_wrap
    page._controls = controls_stage
    page._action_pane = pane
    page._stage = controls_stage._stage
    page._tuning = tuning
    page._tuning_child = tuning
    page._links = tuning._links
    page._panels = []
    page._tuning_picture = tuning
    page._device = device
    page._device_picture = device
    page._battery = battery
    page._battery_group = battery_group
    page._details = details
    return page


def _create_receiver_page():
    p = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    p.get_style_context().add_class("sf-stage")
    p.set_valign(Gtk.Align.CENTER)
    p.set_halign(Gtk.Align.CENTER)
    p._icon = Gtk.Image()
    p._icon.set_pixel_size(96)
    p.pack_start(p._icon, False, False, 0)
    p._count = _label("", xalign=0.5)
    p._count.set_justify(Gtk.Justification.CENTER)
    p._count.set_line_wrap(True)
    p._count.set_max_width_chars(48)
    p.pack_start(p._count, False, False, 0)
    scanning = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    scanning.set_halign(Gtk.Align.CENTER)
    p._spinner = Gtk.Spinner()
    p._scanning = _label(_("Scanning") + "...", "sf-caption")
    scanning.pack_start(p._spinner, False, False, 0)
    scanning.pack_start(p._scanning, False, False, 0)
    p.pack_start(scanning, False, False, 0)
    p._pair = Gtk.Button(label=_("Pair new device"))
    p._pair.get_style_context().add_class("sf-suggested")
    p._pair.set_halign(Gtk.Align.CENTER)
    p._pair.connect(GtkSignal.CLICKED.value, _pair_new_device)
    p.pack_start(p._pair, False, False, 8)
    outer = Gtk.Box()
    outer.get_style_context().add_class("sf-stage")
    outer.set_center_widget(p)
    outer._content = p
    return outer


def _create_empty_page():
    p = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    p.set_valign(Gtk.Align.CENTER)
    p.set_halign(Gtk.Align.CENTER)
    circle = Gtk.Box()
    circle.get_style_context().add_class("sf-empty-icon")
    circle.set_halign(Gtk.Align.CENTER)
    circle.set_center_widget(_icon("input-mouse", 40))
    p.pack_start(circle, False, False, 4)
    p.pack_start(_label(_("No devices yet"), "sf-empty-title", xalign=0.5), False, False, 0)
    text = _label(
        _("Turn on a Logitech device or plug in its receiver. Bluetooth devices pair in Settings → Bluetooth, then show up here."),
        "sf-faint",
        xalign=0.5,
    )
    text.set_justify(Gtk.Justification.CENTER)
    text.set_line_wrap(True)
    text.set_max_width_chars(48)
    p.pack_start(text, False, False, 0)
    pair = Gtk.Button(label=_("Pair new device"))
    pair.get_style_context().add_class("sf-suggested")
    pair.set_halign(Gtk.Align.CENTER)
    pair.connect(GtkSignal.CLICKED.value, _pair_new_device)
    p.pack_start(pair, False, False, 8)
    outer = Gtk.Box()
    outer.get_style_context().add_class("sf-stage")
    outer.set_center_widget(p)
    return outer


def _create_statusbar():
    bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
    bar.get_style_context().add_class("sf-statusbar")

    def item(icon_name):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box._icon = _icon(icon_name, 12)
        box._text = _label("")
        box.pack_start(box._icon, False, False, 0)
        box.pack_start(box._text, False, False, 0)
        bar.pack_start(box, False, False, 0)
        return box

    bar._link = item("bluetooth-active")
    bar._host = item("computer")
    bar._note = _label("")
    bar._note.set_no_show_all(True)
    bar.pack_start(bar._note, False, False, 0)
    bar.pack_end(_label(f"{NAME} {__version__}", "sf-faint"), False, False, 0)
    return bar


def _create_tree(model):
    """The device model's selection drives the window; the tree itself is not shown."""
    tree = Gtk.TreeView()
    tree.set_model(model)
    tree.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
    return tree


def _create(delete_action):
    global _sidebar, _header, _pages, _device_page, _receiver_page, _statusbar
    window = Gtk.Window()
    window.set_title(NAME)
    window.set_role("status-window")
    window.get_style_context().add_class("solaar")
    window.get_style_context().add_class("sf-window")
    def _on_key_press(_w, event):
        if event.keyval == Gdk.KEY_Escape and _device_page is not None and _device_page._action_pane.is_open():
            _close_action_pane()
            return True
        return False

    window.connect("key-press-event", _on_key_press)
    window.connect(GtkSignal.DELETE_EVENT.value, delete_action)

    _header = _create_headerbar()
    window.set_titlebar(_header)

    body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
    body.get_style_context().add_class("sf-body")
    _sidebar = _create_sidebar()
    body.pack_start(_sidebar, False, False, 0)

    main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    main.get_style_context().add_class("sf-main")
    _pages = Gtk.Stack()
    _pages.set_transition_type(Gtk.StackTransitionType.NONE)
    _pages.add_named(_create_empty_page(), "empty")
    _receiver_page = _create_receiver_page()
    _pages.add_named(_receiver_page, "receiver")
    _device_page = _create_device_page(config_panel.create())
    _pages.add_named(_device_page, "device")
    global _rules_page
    _rules_page = rules_page.RulesPage(on_dirty=_rules_dirty, open_full_editor=_open_full_rules_editor)
    _pages.add_named(_rules_page, "rules")
    main.pack_start(_pages, True, True, 0)
    _statusbar = _create_statusbar()
    main.pack_end(_statusbar, False, False, 0)
    body.pack_start(main, True, True, 0)

    _header._main._tabs.set_stack(_device_page)
    window.add(body)
    body.show_all()
    _tree.get_selection().connect(GtkSignal.CHANGED.value, _device_selected)

    window.set_default_size(1200, 780)
    geometry = Gdk.Geometry()
    geometry.min_width = 900
    geometry.min_height = 600
    window.set_geometry_hints(body, geometry, Gdk.WindowHints.MIN_SIZE)
    window.set_position(Gtk.WindowPosition.CENTER)

    _pages.set_visible_child_name("empty")
    _header._main._tabs.set_visible(False)
    _header._main._battery.set_visible(False)
    _header._main._pill.set_visible(False)
    _header._main._menu.set_visible(False)
    _statusbar.set_visible(False)
    config_panel.on_setting_updated(_setting_updated)
    return window


def _find_selected_device():
    selection = _tree.get_selection()
    model, item = selection.get_selected()
    return model.get_value(item, Column.DEVICE) if item else None


def _find_selected_device_id():
    selection = _tree.get_selection()
    model, item = selection.get_selected()
    if item:
        return _model.get_value(item, Column.PATH), _model.get_value(item, Column.NUMBER)


# triggered by changing selection in the tree
def _device_selected(selection):
    model, item = selection.get_selected()
    device = model.get_value(item, Column.DEVICE) if item else None
    if device:
        _update_info_panel(device, full=True)
    else:
        # When removing a receiver, one of its children may get automatically selected
        # before the tree had time to remove them as well.
        # Rather than chase around for another device to select, just clear the selection.
        _tree.get_selection().unselect_all()
        _update_info_panel(None, full=True)


def _receiver_row(receiver_path, receiver=None):
    assert receiver_path
    r = _model.get_iter_first()
    while r:
        r = _model.iter_next(r)

    item = _model.get_iter_first()
    while item:
        # first row matching the path must be the receiver one
        if _model.get_value(item, Column.PATH) == receiver_path:
            return item
        item = _model.iter_next(item)

    if not item and receiver:
        icon_name = icons.device_icon_name(receiver.name)
        status_text = None
        status_icon = None
        row_data = (receiver_path, 0, True, receiver.name, icon_name, status_text, status_icon, receiver)
        assert len(row_data) == len(_TREE_SEPATATOR)
        logger.debug("new receiver row %s", row_data)
        item = _model.append(None, row_data)
        if _TREE_SEPATATOR:
            _model.append(None, _TREE_SEPATATOR)

    return item or None


def _device_row(receiver_path, device_number, device=None):
    assert device_number is not None
    if receiver_path is None:
        return None

    receiver_row = _receiver_row(receiver_path, None if device is None else device.receiver)
    if device_number == 0xFF or device_number == 0x0:  # direct-connected device, receiver row is device row
        if receiver_row:
            return receiver_row
        item = None
        new_child_index = 0
    else:
        item = _model.iter_children(receiver_row)
        new_child_index = 0
        while item:
            if _model.get_value(item, Column.PATH) != receiver_path:
                logger.warning(
                    "path for device row %s different from path for receiver %s",
                    _model.get_value(item, Column.PATH),
                    receiver_path,
                )
            item_number = _model.get_value(item, Column.NUMBER)
            if item_number == device_number:
                return item
            if item_number > device_number:
                item = None
                break
            new_child_index += 1
            item = _model.iter_next(item)

    if not item and device:
        icon_name = icons.device_icon_name(device.name, device.kind)
        status_text = None
        status_icon = None
        row_data = (
            receiver_path,
            device_number,
            bool(device.online),
            device.codename,
            icon_name,
            status_text,
            status_icon,
            device,
        )
        assert len(row_data) == len(_TREE_SEPATATOR)
        logger.debug("new device row %s at index %d", row_data, new_child_index)
        item = _model.insert(receiver_row, new_child_index, row_data)

    return item or None


def select(receiver_path, device_number=None):
    assert _window
    assert receiver_path is not None
    if device_number is None:
        item = _receiver_row(receiver_path)
    else:
        item = _device_row(receiver_path, device_number)
    if item:
        selection = _tree.get_selection()
        selection.select_iter(item)
    else:
        logger.warning("select(%s, %s) failed to find an item", receiver_path, device_number)


def _hide(w, _ignore=None):
    assert w == _window
    # some window managers move the window to 0,0 after hide()
    # so try to remember the last position
    position = _window.get_position()
    _window.hide()
    _window.move(*position)
    return True


def popup(trigger=None, receiver_path=None, device_id=None):
    if receiver_path:
        select(receiver_path, device_id)
    _window.present()
    return True


def toggle(trigger=None):
    if _window.get_visible():
        _hide(_window)
    else:
        _window.present()


def _details_items(device, read_all=False):
    """Rows for the Details group: (name, value, secret). Without read_all only cached values are used."""
    yield _("Model"), device.name, False
    yield _("Connection"), _connection_long(device), False
    serial = device.serial if (read_all or not device.online) else None
    unit = device.unitId if read_all else None
    if serial or unit:
        yield _("Serial number"), serial or unit, True
    firmware = None
    if read_all and device.firmware:
        main = next((fw for fw in device.firmware if getattr(fw.kind, "name", "") == "Firmware"), None)
        if main is not None:
            firmware = (main.name + " " + main.version).strip()
    yield _("Firmware"), firmware or "…", False
    cent_proto = getattr(device, "_centurion_protocol", None)
    if cent_proto:
        yield _("Protocol"), f"Centurion {cent_proto[0]}.{cent_proto[1]}", False
    elif device.protocol:
        yield _("Protocol"), f"HID++ {device.protocol:1.1f}", False


def _connection_long(device):
    if device.receiver is None or getattr(device.receiver, "isDevice", False):
        return _("Bluetooth Low Energy") if getattr(device, "bluetooth", True) else _("USB")
    return device.receiver.name


def _reveal(button, value):
    button.get_child().set_text(value)
    button.set_tooltip_text(None)


def _set_details(listbox, items):
    for child in listbox.get_children():
        if getattr(child, "_info", False):
            listbox.remove(child)
    for name, value, secret in items:
        value = str(value).replace("\x00", "").strip()
        if not value:
            continue
        row = Gtk.ListBoxRow()
        row._info = True
        row.set_activatable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.pack_start(_label(name, "sf-detail-key"), False, False, 0)
        if secret:
            show = Gtk.Button()
            show.get_style_context().add_class("sf-reveal")
            show.add(_label(_("Hidden · click to show"), "sf-detail-value", xalign=1))
            show.connect(GtkSignal.CLICKED.value, _reveal, value)
            box.pack_end(show, False, False, 0)
        else:
            val = _label(value, "sf-detail-value", xalign=1, ellipsize=True)
            val.set_selectable(True)
            box.pack_end(val, True, True, 0)
        row.add(box)
        row.show_all()  # not the list: rows of other devices' settings there must stay hidden
        listbox.add(row)
    config_panel._refresh_groups()


def _update_details(device):
    listbox = _device_page._details
    _device_page._details_device = device

    def _read_slow(dev):
        items = list(_details_items(dev, True))
        if dev == _device_page._details_device:
            GLib.idle_add(_set_details, listbox, items)

    read_all = not (device.kind is None or device.online)
    _set_details(listbox, list(_details_items(device, read_all)))
    if not read_all:
        ui_async(_read_slow, device)


def _update_receiver_panel(receiver, full=False):
    assert receiver
    panel = _receiver_page._content

    devices_count = len(receiver)

    paired_text = (
        _(_("No device paired."))
        if devices_count == 0
        else ngettext("%(count)s paired device.", "%(count)s paired devices.", devices_count) % {"count": devices_count}
    )

    if receiver.max_devices > 0:
        paired_text += (
            "\n<small>%s</small>"
            % ngettext(
                "Up to %(max_count)s device can be paired to this receiver.",
                "Up to %(max_count)s devices can be paired to this receiver.",
                receiver.max_devices,
            )
            % {"max_count": receiver.max_devices}
        )
    elif devices_count > 0:
        paired_text += f"\n<small>{_('Only one device can be paired to this receiver.')}</small>"
    pairings = receiver.remaining_pairings()
    if pairings is not None and pairings >= 0:
        paired_text += "\n<small>%s</small>" % (
            ngettext("This receiver has %d pairing remaining.", "This receiver has %d pairings remaining.", pairings)
            % pairings
        )

    panel._count.set_markup(paired_text)
    panel._icon.set_from_icon_name(icons.device_icon_name(receiver.name), Gtk.IconSize.DIALOG)
    panel._icon.set_pixel_size(96)

    is_pairing = receiver.pairing.lock_open
    panel._scanning.set_visible(is_pairing)
    panel._spinner.set_visible(is_pairing)
    if is_pairing:
        panel._spinner.start()
    else:
        panel._spinner.stop()

    panel._pair.set_sensitive(
        not is_pairing
        and (receiver.remaining_pairings() is None or receiver.remaining_pairings() != 0)
        and (receiver.re_pairs or devices_count < receiver.max_devices)
    )
    _pages.set_visible_child_name("receiver")


def battery_state(device):
    info = device.battery_info
    if info is None:
        return None
    level, voltage = info.level, info.voltage
    if level is None and voltage is None:
        return None
    charging = info.charging()
    if level is None:
        text, percent = f"{int(voltage)}mV", None
    elif isinstance(level, NamedInt):
        text, percent = _(str(level)), int(level)
    else:
        text, percent = f"{int(level)}%", int(level)
    if percent is None:
        grade = "good"
    elif percent < 10:
        grade = "critical"
    elif percent < 30:
        grade = "low"
    else:
        grade = "good"
    return text, percent, grade, charging, icons.battery(level, charging)


_battery_state = battery_state  # backwards-compatible alias

_GRADE_TEXT = {"good": "Good", "low": "Low", "critical": "Critical"}


def _update_battery(device, is_online):
    card = _device_page._battery
    header_batt = _header._main._battery
    state = battery_state(device)
    _device_page._battery_group.set_visible(state is not None)
    header_batt.set_visible(state is not None)
    if state is None:
        return
    text, percent, grade, charging, icon_name = state
    card._level.set_text(text)
    ctx = card._badge.get_style_context()
    for g in _GRADE_TEXT:
        ctx.remove_class(g)
    ctx.add_class(grade)
    card._badge_text.set_text(_(_GRADE_TEXT[grade]))
    if not is_online:
        card._power_text.set_text(_("Last known"))
    elif charging:
        card._power_text.set_text(_("Charging"))
    else:
        card._power_text.set_text(_("On battery"))
    card._power_icon.set_from_icon_name(_symbolic(icon_name), Gtk.IconSize.MENU)
    bar_ctx = card._bar.get_style_context()
    for g in ("low", "critical"):
        bar_ctx.remove_class(g)
    if grade != "good":
        bar_ctx.add_class(grade)
    card._bar.set_visible(percent is not None)
    if percent is not None:
        card._bar.set_value(max(0, min(100, percent)))
    header_batt._text.set_text(text)
    header_batt._icon.set_from_icon_name(_symbolic(icon_name), Gtk.IconSize.MENU)
    hb_ctx = header_batt.get_style_context()
    for g in ("low", "critical"):
        hb_ctx.remove_class(g)
    if grade != "good":
        hb_ctx.add_class(grade)


def _update_device_panel(device, full=False):
    assert device
    is_online = bool(device.online)

    if is_online and (device.battery_info is None or device.battery_info.level is None):
        def _read_batt(dev):
            try:
                dev.read_battery()
            except Exception:
                return
            GLib.idle_add(lambda: dev is _current_device and (_update_battery(dev, bool(dev.online)) or False))

        ui_async(_read_batt, device)
    _update_battery(device, is_online)

    main = _header._main
    main._pill._text.set_text(_("Connected") if is_online else _("Offline"))
    dot = main._pill._dot.get_style_context()
    dot.remove_class("online" if not is_online else "offline")
    dot.add_class("online" if is_online else "offline")
    main._pill.set_visible(True)

    may_unpair = bool(device.receiver.may_unpair) if device.receiver else False
    main._menu.set_visible(True)  # always there, as in the design; Unpair only works through a receiver
    main._menu._items[_("Unpair")].set_sensitive(may_unpair)

    link = _statusbar._link
    link.set_visible(True)
    connection = _connection_text(device)
    link._text.set_text(connection if is_online else _("Offline"))
    link._icon.set_from_icon_name(
        "bluetooth-active-symbolic" if connection == _("Bluetooth") else "network-wireless-symbolic", Gtk.IconSize.MENU
    )
    _update_host(device)
    _statusbar.set_visible(True)

    # Keep the page browsable when offline (Details, last battery, serial reveal stay usable);
    # individual editable controls are disabled inside config_panel.update().
    if full:
        config_panel.update(device, is_online)
        _update_tabs(device)
    _pages.set_visible_child_name("device")


def _update_host(device):
    setting = config_panel.find_setting(device, "change-host")
    host = _statusbar._host
    if setting is None or setting._value is None or not setting.choices:
        host.set_visible(False)
        return
    value = setting._value
    if isinstance(value, dict):
        value = next(iter(value.values()))
    host._text.set_text(_("Host %(number)d of %(count)d") % {"number": int(value) + 1, "count": len(setting.choices)})
    host.set_visible(True)


def _is_keyboard(device):
    return str(device.kind).lower() in ("keyboard", "numpad")


def _update_tabs(device):
    keyboard = _is_keyboard(device)
    page = _device_page
    page.child_set_property(page._controls_wrap, "title", _("Keys") if keyboard else _("Buttons"))
    if keyboard:
        tuning_title = _("Backlight") if config_panel.group_has_content("tuning", "Backlight") else _("Settings")
    else:
        tuning_title = _("Point and scroll")
    page.child_set_property(page._tuning_child, "title", tuning_title)
    page._keyboard = keyboard
    _layout_pages()
    page._stage.hint.set_text(_("Select a key to change what it does") if keyboard else _("Select a button to change what it does"))
    _show_tabs()


def _layout_pages():
    """Place pictures and settings columns responsively according to the Figma layouts."""
    page = _device_page
    keyboard = getattr(page, "_keyboard", False)
    for name, child in (("tuning", page._tuning), ("device", page._device)):
        _frame, column = _FRAMES[(name, keyboard)]
        _place_column(child, column)
    has_stage = page._stage.has_picture()
    _place_column(page._controls, _FRAMES[("controls", True if has_stage else None)][1])


def _show_tabs():
    page = _device_page
    has_stage = page._stage.has_picture()
    _layout_pages()
    # with a picture, buttons are changed through their callouts; the lists stay for devices without one
    config_panel.suppress_groups("controls", ("Button actions", "Gestures", "More buttons") if has_stage else ())
    has_controls_rows = config_panel.page_has_content("controls")
    # Hide the controls overlay scroll completely when empty so it can never intercept stage clicks
    page._controls._scroll.set_visible(has_controls_rows)
    page._stage.hint.set_visible(has_stage and not has_controls_rows)
    page._controls_wrap.set_visible(has_stage or has_controls_rows)
    page._stage.set_visible(has_stage)
    page._tuning_child.set_visible(config_panel.page_has_content("tuning"))
    visible = [c for c in (page._controls_wrap, page._tuning_child, page._device) if c.get_visible()]
    if page.get_visible_child() not in visible and visible:
        page.set_visible_child(visible[0])
    _header._main._tabs.set_visible(len(visible) > 1)


# device pictures and callouts


def _close_action_pane():
    if _device_page is not None:
        _device_page._action_pane.close()
        _device_page._stage.set_selected(None)


def _rules_changed_from_pane():
    if _rules_page is not None:
        _rules_page.load()
    if _current_device is not None:
        _refresh_callouts(_current_device)


def _clear_pictures():
    _close_action_pane()
    page = _device_page
    page._stage.set_picture(None)
    for area in (page._tuning, page._device):
        area._stage.set_picture(None)
        area._icon.set_visible(False)
    page._panels = []


def _show_assets(device, assets):
    if device is not _current_device:
        return False
    _close_action_pane()
    page = _device_page
    icon_name = _symbolic(icons.device_icon_name(device.name, device.kind))
    key, path = assets.image("device_buttons_image", "device_keys_image") if assets else (None, None)
    page._stage.set_picture(
        path,
        assets.hotspots.get(key, []) if assets else [],
        _callout_clicked,
        on_background_click=_close_action_pane,
    )
    keyboard = _is_keyboard(device)
    for name, area, keys in (
        ("tuning", page._tuning, ("device_point_scroll_image", "device_image")),
        ("device", page._device, ("device_image",)),
    ):
        frame = _FRAMES[(name, keyboard)][0]
        _key, picture = assets.image(*keys) if assets else (None, None)
        area._stage.set_picture(picture, frame=frame)
        if area is page._tuning:
            page._panels = assets.panels.get(_key, []) if assets and picture and not keyboard else []
            page._links.queue_draw()
        # no picture: the device's icon where the picture would be
        area._icon.set_from_icon_name(icon_name, Gtk.IconSize.DIALOG)
        area._icon.set_pixel_size(128)
        x = frame[0] if frame[0] is not None else (950 - frame[2]) // 2
        area._icon.set_margin_start(max(0, x + frame[2] // 2 - 64))
        area._icon.set_visible(not picture)
    _refresh_callouts(device)
    _show_tabs()
    return False


def _draw_panel_links(area, cr):
    """Lines from the wheel and the sensor on the picture to their settings groups (mice only)."""
    page = _device_page
    if page is None or not page._panels:
        return False
    stage = page._tuning._stage
    line, accent = style.color("line"), style.color("accent_bg")
    for title, x, y in page._panels:
        heading = config_panel.group_heading("tuning", title)
        point = stage.image_point(x, y)
        if heading is None or point is None or not heading.get_mapped():
            continue
        p1 = stage.translate_coordinates(area, *point)
        p2 = heading.translate_coordinates(area, 0, heading.get_allocated_height() / 2)
        if p1 is None or p2 is None:
            continue
        hx, hy = p1
        tx, ty = p2
        cr.set_source_rgba(line.red, line.green, line.blue, 1)
        cr.set_line_width(1)
        cr.move_to(hx, hy)
        cr.line_to(tx - 40, round(ty) + 0.5)
        cr.line_to(tx - 8, round(ty) + 0.5)
        cr.stroke()
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.3)
        cr.arc(hx, hy, 7, 0, 6.2832)
        cr.fill()
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 1)
        cr.arc(hx, hy, 4, 0, 6.2832)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 1)
        cr.set_line_width(1.5)
        cr.stroke()
    return False


def _choice_name(setting, cid, value):
    """The display name of a map setting's value, which may be stored as a plain int."""
    for choice in setting.choices.get(cid, ()):
        if int(choice) == int(value):
            return _pretty_action(_(str(choice)))
    return _pretty_action(_(str(value)))


_ACTION_NAMES = {
    "middle button": "Middle click",
    "forward button": "Forward",
    "back button": "Back",
    "left click": "Left click",
    "right click": "Right click",
}


def _pretty_action(text):
    """"Mouse Scroll Left Button" -> "Scroll left", "Mouse Middle Button" -> "Middle button"."""
    text = str(text)
    if text.startswith("Mouse ") and len(text) > 6:
        text = text[6:]
    lowered = text.lower()
    if lowered in _ACTION_NAMES:
        return _(_ACTION_NAMES[lowered])
    words = text.split(" ")
    if len(words) > 2 and words[-1].lower() == "button":
        words = words[:-1]
    return _sentence(" ".join(words))


def _callout_state(device, spot, rules_list=None):
    """(label_text, value_text, fixed) for a callout: what the button currently does."""
    divert = config_panel.find_setting(device, "divert-keys")
    remap = config_panel.find_setting(device, "reprogrammable-keys")
    cid = spot.cid
    divertable = divert is not None and cid in divert.choices
    remappable = remap is not None and cid in remap.choices
    keyboard = _is_keyboard(device)
    label_text = spot.name
    control_name = action_pane.control_name_for_cid(device, cid)
    _key_rules, gesture_rules = (
        rules_page.rules_for_control(control_name, rules_list=rules_list) if control_name else ([], [])
    )

    if divertable and divert._value:
        mode = divert._value.get(cid)
        if mode is not None and int(mode) != 0:
            if keyboard and spot.function and spot.function.lower() != spot.name.lower():
                label_text = f"{spot.name} · {spot.function}"
            if gesture_rules and (int(mode) == 2 or not _key_rules):
                return label_text, ngettext("%d gesture", "%d gestures", len(gesture_rules)) % len(gesture_rules), False
            if int(mode) == 1:
                return label_text, _("Runs a rule"), False
            return label_text, _sentence(_choice_name(divert, cid, mode)), False
    if remappable and remap._value and remap._value.get(cid) is not None:
        val = remap._value.get(cid)
        pretty = _sentence(_choice_name(remap, cid, val))
        if keyboard and int(val) != int(cid) and spot.function and spot.function.lower() != spot.name.lower():
            label_text = f"{spot.name} · {spot.function}"
        return label_text, pretty, False
    if spot.function and spot.function != spot.name:
        return label_text, spot.function, not (divertable or remappable)
    if divertable or remappable:
        return label_text, "…", False
    return label_text, _("Default"), True


def _refresh_callouts(device):
    stage = _device_page._stage
    all_rules = rules_page.user_rules_data()
    for spot in stage._spots:
        callout = stage.callout(spot.cid)
        if callout is not None:
            label_text, value_text, fixed = _callout_state(device, spot, rules_list=all_rules)
            callout.set_label_text(label_text)
            callout.set_value(value_text, fixed)


def _setting_updated(setting):
    if _current_device is not None and setting._device is _current_device:
        if setting.name in ("divert-keys", "reprogrammable-keys", "persistent-remappable-keys"):
            _refresh_callouts(_current_device)
            if _device_page is not None and _device_page._action_pane.is_open():
                _device_page._action_pane.refresh()
        elif setting.name == "change-host":
            _update_host(_current_device)


def _callout_clicked(cid, _callout):
    device = _current_device
    if device is None:
        return
    pane = _device_page._action_pane
    stage = _device_page._stage
    if pane.current_cid() == cid:
        _close_action_pane()
        return
    spot = next((s for s in stage._spots if s.cid == cid), None)
    if spot is None:
        return
    stage.set_selected(cid)
    pane.open_for(device, spot, keyboard=_is_keyboard(device))


def _update_info_panel(device, full=False):
    global _current_device
    if device is None and _rules_mode:
        _current_device = None
        _close_action_pane()
        _show_rules_page()
        _sync_sidebar()
        return
    if device is None:
        # no selected device, show the 'empty' panel
        _current_device = None
        _close_action_pane()
        _pages.set_visible_child_name("empty")
        _header._main._title.set_text(NAME)
        _header._main._tabs.set_visible(False)
        _header._main._battery.set_visible(False)
        _header._main._pill.set_visible(False)
        _header._main._menu.set_visible(False)
        _statusbar.set_visible(False)
        return

    # a receiver must be valid
    # a device must be paired
    assert device

    changed = device is not _current_device
    _current_device = device
    _header._main._title.set_text(device.codename if device.kind is not None else device.name)

    if device.kind is None:
        _close_action_pane()
        _header._main._tabs.set_visible(False)
        _header._main._battery.set_visible(False)
        _header._main._pill.set_visible(False)
        _header._main._menu.set_visible(False)
        _statusbar.set_visible(False)
        _update_receiver_panel(device, full)
    else:
        if changed:
            _close_action_pane()
        _update_device_panel(device, full or changed)
        if full or changed:
            _update_details(device)
        if changed:
            # picture and layout change together: no moment where the last device's picture shows
            known, assets = device_assets.cached(device)
            if known:
                _show_assets(device, assets)
            else:
                _clear_pictures()
                device_assets.lookup(device, lambda assets, d=device: _show_assets(d, assets))

    _sync_sidebar()


# window layout:
#  +-------------+----------------------------------+
#  | Solaar   ≡  | Device name  [tabs]   status ⋮ × |
#  +-------------+----------------------------------+
#  | devices     | empty, receiver or device page   |
#  |             | (device page: one stack per tab) |
#  | Rules       |                                  |
#  | Pair        |----------------------------------|
#  |             | status bar                       |
#  +-------------+----------------------------------+
# The tree model and its (hidden) TreeView selection still drive everything;
# the sidebar mirrors the model.

_model = None
_tree = None
_window = None
_sidebar = None
_header = None
_pages = None
_device_page = None
_receiver_page = None
_statusbar = None
_current_device = None
_rules_page = None


def _delete_destroy(_w=None, _event=None):
    if not _confirm_discard_rules():
        return True  # cancel close
    destroy()
    return False


def init(show_window, hide_on_close):
    Gtk.Window.set_default_icon_name(NAME.lower())
    style.init()

    global _model, _tree, _window
    _model = Gtk.TreeStore(*_COLUMN_TYPES)
    _tree = _create_tree(_model)
    _window = _create(_hide if hide_on_close else _delete_destroy)
    if show_window:
        _window.present()


def destroy(_ignore1=None, _ignore2=None):
    global _model, _tree, _window, _sidebar, _header, _pages, _device_page, _receiver_page, _statusbar, _current_device, _rules_page
    w, _window = _window, None
    if w is not None:
        w.destroy()
    w = None
    config_panel.destroy()

    _current_device = None
    _rules_page = None
    _statusbar = None
    _receiver_page = None
    _device_page = None
    _pages = None
    _header = None
    _sidebar = None
    _tree = None
    _model = None


def update(device, need_popup=False, refresh=False):
    if _window is None:
        return

    assert device is not None

    if need_popup:
        popup()

    selected_device_id = _find_selected_device_id()

    if device.kind is None:  # receiver
        # receiver
        is_alive = bool(device)
        item = _receiver_row(device.path, device if is_alive else None)

        if is_alive and item:
            was_pairing = bool(_model.get_value(item, Column.STATUS_ICON))
            is_pairing = (not device.isDevice) and bool(device.pairing.lock_open)
            _model.set_value(item, Column.STATUS_ICON, "network-wireless" if is_pairing else _CAN_SET_ROW_NONE)

            if selected_device_id == (device.path, 0):
                full_update = need_popup or was_pairing != is_pairing
                _update_info_panel(device, full=full_update)

        elif item:
            if _TREE_SEPATATOR:
                separator = _model.iter_next(item)
                if separator:
                    _model.remove(separator)
            _model.remove(item)

    else:
        path = device.receiver.path if device.receiver is not None else device.path
        assert device.number is not None and device.number >= 0, f"invalid device number{str(device.number)}"
        item = _device_row(path, device.number, device if bool(device) else None)

        if bool(device) and item:
            update_device(device, item, selected_device_id, need_popup, full=refresh)
        elif item:
            _model.remove(item)
            config_panel.clean(device)

    _sync_sidebar()


def update_device(device, item, selected_device_id, need_popup, full=False):
    was_online = _model.get_value(item, Column.ACTIVE)
    is_online = bool(device.online)
    _model.set_value(item, Column.ACTIVE, is_online)

    battery_level = device.battery_info.level if device.battery_info is not None else None
    battery_voltage = device.battery_info.voltage if device.battery_info is not None else None
    if battery_level is None:
        _model.set_value(item, Column.STATUS_TEXT, _CAN_SET_ROW_NONE)
        _model.set_value(item, Column.STATUS_ICON, _CAN_SET_ROW_NONE)
    else:
        if battery_voltage is not None and False:  # Use levels instead of voltage here
            status_text = f"{int(battery_voltage)}mV"
        elif isinstance(battery_level, NamedInt):
            status_text = _(str(battery_level))
        else:
            status_text = f"{int(battery_level)}%"
        _model.set_value(item, Column.STATUS_TEXT, status_text)

        charging = device.battery_info.charging() if device.battery_info is not None else None
        icon_name = icons.battery(battery_level, charging)
        _model.set_value(item, Column.STATUS_ICON, icon_name)

    _model.set_value(item, Column.NAME, device.codename)

    if selected_device_id is None or need_popup:
        select(device.receiver.path if device.receiver else device.path, device.number)
    elif selected_device_id == (device.receiver.path if device.receiver else device.path, device.number):
        full_update = full or was_online != is_online
        _update_info_panel(device, full=full_update)


def find_device(serial):
    assert serial, "need serial number or unit ID to find a device"
    result = None

    def check(_store, _treepath, row):
        nonlocal result
        device = _model.get_value(row, Column.DEVICE)
        if device and device.kind and (device.unitId == serial or device.serial == serial):
            result = device
            return True

    _model.foreach(check)
    return result
