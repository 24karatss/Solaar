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

"""The Rules page: each rule as a "When … → then …" card, as in the Figma design.

It edits a working copy of the user's rules and saves through Solaar's own rule-file code, so the file
format is exactly what Solaar writes. Rules with parts this page doesn't edit open in the full editor.
"""

import copy
import logging
import shlex

import gi

from logitech_receiver import diversion
from logitech_receiver.special_keys import CONTROL

from solaar.i18n import _

from . import config_panel

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk  # NOQA: E402
from gi.repository import Gtk  # NOQA: E402
from gi.repository import Pango  # NOQA: E402

logger = logging.getLogger(__name__)

_WIDTH = 780  # the list's width in the Figma frame

_MOVEMENTS = (("Click", None), ("Left", "Mouse Left"), ("Right", "Mouse Right"), ("Up", "Mouse Up"), ("Down", "Mouse Down"))
_ARROWS = {"Mouse Left": "← left", "Mouse Right": "→ right", "Mouse Up": "↑ up", "Mouse Down": "↓ down"}
_BUTTON_NAMES = {"MultiPlatform Gesture Button": "Thumb button", "Mouse Gesture Button": "Gesture button"}
_SEND_AS = (("Click", "click"), ("Press", "depress"), ("Release", "release"))
_KEY_NAMES = {
    "Super_L": "Super",
    "Super_R": "Super",
    "Shift_L": "Shift",
    "Shift_R": "Shift",
    "Control_L": "Ctrl",
    "Control_R": "Ctrl",
    "Alt_L": "Alt",
    "Alt_R": "Alt",
    "Page_Up": "Page Up",
    "Page_Down": "Page Down",
    "3270_PrintScreen": "Print Screen",
    "Print": "Print Screen",
    "Return": "Enter",
    "BackSpace": "Backspace",
}
_MODIFIER_KEYSYMS = (
    (Gdk.ModifierType.CONTROL_MASK, "Control_L"),
    (Gdk.ModifierType.SHIFT_MASK, "Shift_L"),
    (Gdk.ModifierType.MOD1_MASK, "Alt_L"),
    (Gdk.ModifierType.SUPER_MASK, "Super_L"),
)


# ---- small pieces from the design


def _label(text, *classes, xalign=0, ellipsize=False):
    label = Gtk.Label(label=text, xalign=xalign)
    for c in classes:
        label.get_style_context().add_class(c)
    if ellipsize:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    return label


def _chip(text, kind="chip"):
    """kind: chip (a name), key (a keycap) or cmd (a command)."""
    label = _label(text, "sf-" + kind, ellipsize=kind == "cmd")
    if kind == "cmd":
        label.set_max_width_chars(42)
    return label


def _icon(name, size=16):
    image = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.MENU)
    image.set_pixel_size(size)
    return image


def _key_name(keysym):
    if keysym in _KEY_NAMES:
        return _KEY_NAMES[keysym]
    if len(keysym) == 1:
        return keysym.upper()
    return keysym.replace("_", " ")


def _button_name(name):
    return _BUTTON_NAMES.get(name, name)


def _valid_key(name):
    return isinstance(name, str) and (name in CONTROL or name.startswith("unknown:"))


# ---- reading rules


def _split(components):
    """(conditions, actions) of a rule, both as component dicts."""
    conditions, actions = [], []
    for c in components:
        kind = next(iter(c)) if isinstance(c, dict) and c else None
        (actions if kind in ("KeyPress", "Execute", "MouseClick", "MouseScroll", "Set", "Later") else conditions).append(c)
    return conditions, actions


def _simple(components):
    """The editable shape: one Key or MouseGesture, then one KeyPress or Execute."""
    conditions, actions = _split(components)
    return (
        len(conditions) == 1
        and len(actions) == 1
        and next(iter(conditions[0])) in ("Key", "MouseGesture")
        and next(iter(actions[0])) in ("KeyPress", "Execute")
    )


def _problem(components):
    for c in components:
        if isinstance(c, dict) and "Key" in c:
            name = c["Key"][0] if isinstance(c["Key"], list) and c["Key"] else c["Key"]
            if not _valid_key(name):
                return _("“%s” isn’t a key Solaar knows, so this rule never runs") % name
    return None


def _summary(components):
    """Widgets for one line: what triggers the rule, an arrow, what it does."""
    parts = []
    conditions, actions = _split(components)
    for c in conditions:
        kind, value = next(iter(c.items()))
        if kind == "Key":
            name, action = (value + ["pressed"])[:2] if isinstance(value, list) else (value, "pressed")
            parts += [_label(_("Key"), "sf-caption"), _chip(str(name))]
            if action != "pressed":
                parts.append(_label(_(action), "sf-caption"))
        elif kind == "MouseGesture":
            moves = value if isinstance(value, list) else [value]
            button = moves[0] if moves and moves[0] not in diversion.MouseGesture.MOVEMENTS else None
            rest = moves[1:] if button else moves
            parts.append(_label(_("Gesture"), "sf-caption"))
            if button:
                parts.append(_chip(_button_name(button)))
            parts += [_chip(_ARROWS.get(m, m)) for m in rest] or [_chip(_("click"))]
        else:
            parts.append(_chip(f"{kind}: {value}" if not isinstance(value, (list, dict)) else kind))
    parts.append(_icon("go-next-symbolic", 10))
    for c in actions:
        kind, value = next(iter(c.items()))
        if kind == "KeyPress":
            keys, action = value if isinstance(value, list) and len(value) == 2 else (value, "click")
            keys = keys if isinstance(keys, list) else [keys]
            parts.append(_label(_("Press"), "sf-caption"))
            parts += [_chip(_key_name(k), "key") for k in keys]
            if action != "click":
                parts.append(_label(_(action), "sf-caption"))
        elif kind == "Execute":
            args = value if isinstance(value, list) else [value]
            parts += [_label(_("Run"), "sf-caption"), _chip(" ".join(args), "cmd")]
        else:
            parts.append(_chip(kind))
    return parts


def _rule_icon(components):
    conditions, _actions = _split(components)
    kinds = [next(iter(c)) for c in conditions if isinstance(c, dict) and c]
    if "MouseGesture" in kinds:
        return "input-mouse-symbolic"
    if "Key" in kinds:
        return "input-keyboard-symbolic"
    return "view-list-symbolic"


# ---- the page


class RulesPage(Gtk.ScrolledWindow):
    def __init__(self, on_dirty, open_full_editor):
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.get_style_context().add_class("sf-stage")
        self._on_dirty = on_dirty
        self._open_full_editor = open_full_editor
        self._rules = []
        self._saved = []
        self._editing = None
        self._query = ""

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        column.set_size_request(_WIDTH, -1)
        column.set_halign(Gtk.Align.CENTER)
        column.set_margin_top(24)
        column.set_margin_bottom(24)
        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text(_("Search rules"))
        self._search.get_style_context().add_class("sf-search")
        self._search.connect("search-changed", self._searched)
        column.pack_start(self._search, False, False, 0)
        self._list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        column.pack_start(self._list, False, False, 0)
        self.add(column)
        self.get_child().get_style_context().add_class("sf-stage")
        self.load()

    # data

    def load(self):
        user = self._user_rule()
        self._rules = [[c.data() for c in r.components] for r in (user.components if user else [])]
        self._saved = copy.deepcopy(self._rules)
        self._editing = None
        self.render()
        self._changed()

    @staticmethod
    def _user_rule():
        top = diversion.rules
        for r in getattr(top, "components", []):
            if isinstance(r, diversion.Rule) and r.source == diversion._file_path:
                return r
        return None

    def dirty(self):
        return self._rules != self._saved

    def changes(self):
        if len(self._rules) != len(self._saved):
            return abs(len(self._rules) - len(self._saved)) + sum(a != b for a, b in zip(self._rules, self._saved))
        return sum(a != b for a, b in zip(self._rules, self._saved))

    def save(self):
        user = diversion.Rule([{"Rule": c} for c in self._rules], source=diversion._file_path)
        top = diversion.rules
        components = getattr(top, "components", None)
        if components is None or top is diversion.built_in_rules:
            diversion.rules = diversion.Rule([user, diversion.built_in_rules])
        else:
            for i, r in enumerate(components):
                if isinstance(r, diversion.Rule) and r.source == diversion._file_path:
                    components[i] = user
                    break
            else:
                components.insert(0, user)
        if diversion._save_config_rule_file(diversion._file_path):
            self._saved = copy.deepcopy(self._rules)
            self._changed()
            return True
        return False

    def discard(self):
        diversion.load_config_rule_file()
        self.load()

    def add_rule(self):
        self._rules.append([{"MouseGesture": ["MultiPlatform Gesture Button"]}, {"KeyPress": [["Super_L"], "click"]}])
        self._editing = len(self._rules) - 1
        self._search.set_text("")
        self.render()
        self._changed()

    def _changed(self):
        self._on_dirty(self.changes())

    # view

    def _searched(self, entry):
        self._query = entry.get_text().strip().lower()
        self.render()

    def _matches(self, components):
        if not self._query:
            return True
        return self._query in str(components).lower() or any(
            self._query in _key_name(str(k)).lower() for c in components for k in str(c).split("'")
        )

    def render(self):
        for child in self._list.get_children():
            self._list.remove(child)
        for index, components in enumerate(self._rules):
            if self._matches(components):
                self._list.pack_start(self._card(index, components), False, False, 0)
        if not self._rules:
            empty = _label(_("No rules yet. Add one with +."), "sf-faint", xalign=0.5)
            empty.set_margin_top(48)
            self._list.pack_start(empty, False, False, 0)
        self._list.show_all()

    def _card(self, index, components):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        ctx = card.get_style_context()
        ctx.add_class("sf-rule")
        problem = _problem(components)
        if problem:
            ctx.add_class("problem")
        editing = index == self._editing
        if editing:
            ctx.add_class("editing")

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        icon_box = Gtk.Box()
        icon_box.get_style_context().add_class("sf-rule-icon")
        icon_box.set_valign(Gtk.Align.CENTER)
        icon_box.set_center_widget(_icon(_rule_icon(components)))
        head.pack_start(icon_box, False, False, 0)
        middle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        middle.set_valign(Gtk.Align.CENTER)
        if editing:
            middle.pack_start(_label(_("Rule %(n)d of %(count)d") % {"n": index + 1, "count": len(self._rules)}, "sf-caption"), False, False, 0)
        else:
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            for part in _summary(components):
                part.set_valign(Gtk.Align.CENTER)
                line.pack_start(part, False, False, 0)
            middle.pack_start(line, False, False, 0)
        if problem:
            middle.pack_start(_label(problem, "sf-problem"), False, False, 0)
        if editing:
            head.pack_start(middle, True, True, 0)
        else:
            opener = Gtk.EventBox()
            opener.add(middle)
            opener.connect("button-release-event", lambda *_a, i=index: self._edit(i))
            head.pack_start(opener, True, True, 0)
        head.pack_end(self._menu(index), False, False, 0)
        card.pack_start(head, False, False, 0)

        if editing:
            card.pack_start(self._editor(index, components), False, False, 0)
        return card

    def _menu(self, index):
        button = Gtk.MenuButton()
        button.get_style_context().add_class("sf-icon-button")
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.set_valign(Gtk.Align.CENTER)
        button.add(_icon("view-more-symbolic"))
        popover = Gtk.Popover()
        popover.get_style_context().add_class("sf-popover")
        popover.get_style_context().add_class("sf-menu")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for text, action, sensitive in (
            (_("Edit"), lambda: self._edit(index), True),
            (_("Move up"), lambda: self._move(index, -1), index > 0),
            (_("Move down"), lambda: self._move(index, 1), index < len(self._rules) - 1),
            (_("Duplicate"), lambda: self._duplicate(index), True),
            (_("Delete"), lambda: self._delete(index), True),
        ):
            item = Gtk.ModelButton(text=text)
            item.set_sensitive(sensitive)
            item.connect("clicked", lambda _b, a=action: a())
            box.pack_start(item, False, False, 0)
        box.show_all()
        popover.add(box)
        button.set_popover(popover)
        return button

    # editing

    def _edit(self, index):
        if _simple(self._rules[index]) or _problem(self._rules[index]):
            self._editing = index
            self.render()
        else:
            self._open_full_editor()
        return True

    def _done(self):
        self._editing = None
        self.render()

    def _move(self, index, step):
        j = index + step
        self._rules[index], self._rules[j] = self._rules[j], self._rules[index]
        if self._editing in (index, j):
            self._editing = j if self._editing == index else index
        self.render()
        self._changed()

    def _duplicate(self, index):
        self._rules.insert(index + 1, copy.deepcopy(self._rules[index]))
        self.render()
        self._changed()

    def _delete(self, index):
        del self._rules[index]
        self._editing = None
        self.render()
        self._changed()

    def _set(self, index, components):
        self._rules[index] = components
        self._changed()

    def _editor(self, index, components):
        conditions, actions = _split(components)
        condition = conditions[0] if conditions else {"Key": ["", "pressed"]}
        action = actions[0] if actions else {"KeyPress": [[], "click"]}
        cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        cols.set_size_request(_WIDTH - 30, -1)
        cols.pack_start(self._when_panel(index, condition, action), True, True, 0)
        cols.pack_start(self._then_panel(index, condition, action), True, True, 0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.pack_start(cols, False, False, 0)

        foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        delete = Gtk.Button(label=_("Delete rule"))
        delete.get_style_context().add_class("sf-danger-flat")
        delete.connect("clicked", lambda *_a: self._delete(index))
        foot.pack_start(delete, False, False, 0)
        duplicate = Gtk.Button(label=_("Duplicate"))
        duplicate.get_style_context().add_class("sf-flat")
        duplicate.connect("clicked", lambda *_a: self._duplicate(index))
        foot.pack_start(duplicate, False, False, 0)
        done = Gtk.Button(label=_("Done"))
        done.get_style_context().add_class("sf-pill-button")
        done.connect("clicked", lambda *_a: self._done())
        foot.pack_end(done, False, False, 0)
        box.pack_start(foot, False, False, 0)
        return box

    def _panel(self, title, rows):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panel.pack_start(_label(title, "sf-panel-title"), False, False, 0)
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        listbox.get_style_context().add_class("sf-boxed")
        listbox.get_style_context().add_class("sf-inset")
        for name, control in rows:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            line.pack_start(_label(name), True, True, 0)
            control.set_valign(Gtk.Align.CENTER)
            line.pack_end(control, False, False, 0)
            row.add(line)
            listbox.add(row)
        panel.pack_start(listbox, False, False, 0)
        return panel

    def _dropdown(self, items, current, on_pick):
        """A value pill that opens the design's choice list."""
        button = Gtk.MenuButton()
        button.get_style_context().add_class("sf-dropdown")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        text = dict(items).get(current, str(current) if current else _("Choose"))
        label = _label(text, ellipsize=True)
        label.set_max_width_chars(16)
        box.pack_start(label, False, False, 0)
        box.pack_start(_icon("pan-down-symbolic", 12), False, False, 0)
        button.add(box)
        popover = Gtk.Popover()
        config_panel.choice_list(popover, items, current, on_pick)
        button.set_popover(popover)
        return button

    def _segmented(self, items, current, on_pick):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        box.get_style_context().add_class("sf-segmented")
        group = None
        for text, value in items:
            b = Gtk.RadioButton.new_with_label_from_widget(group, text)
            b.set_mode(False)
            group = group or b
            b.set_active(value == current)
            b.connect("toggled", lambda btn, v=value: btn.get_active() and on_pick(v))
            box.pack_start(b, False, False, 0)
        return box

    def _known_keys(self, current):
        names = {current} if current else set()
        for setting_name in ("divert-keys",):
            for device in config_panel.known_devices():
                setting = config_panel.find_setting(device, setting_name)
                if setting is not None:
                    names.update(str(k) for k in setting.choices)
        return sorted(n for n in names if n)

    def _when_panel(self, index, condition, action):
        kind, value = next(iter(condition.items()))
        rows = []

        def replace(new_condition):
            self._set(index, [new_condition, action])
            self.render()

        kinds = [("MouseGesture", _("Mouse gesture")), ("Key", _("Key press"))]
        if kind == "MouseGesture":
            moves = value if isinstance(value, list) else [value]
            button = moves[0] if moves and moves[0] not in diversion.MouseGesture.MOVEMENTS else ""
            movement = next((m for m in moves if m in _ARROWS), None)
            rows.append(
                (
                    _("Condition"),
                    self._dropdown(kinds, kind, lambda k: replace({"Key": [button or "", "pressed"]} if k == "Key" else condition)),
                )
            )
            keys = [(k, _button_name(k)) for k in self._known_keys(button)]
            rows.append(
                (_("Button"), self._dropdown(keys, button, lambda b: replace({"MouseGesture": [b] + ([movement] if movement else [])})))
            )
            rows.append(
                (
                    _("Movement"),
                    self._segmented(
                        [(t, v) for t, v in _MOVEMENTS],
                        movement,
                        lambda m: self._set(index, [{"MouseGesture": [button] + ([m] if m else [])}, action]),
                    ),
                )
            )
        else:
            name, state = (value + ["pressed"])[:2] if isinstance(value, list) else (value, "pressed")
            rows.append(
                (
                    _("Condition"),
                    self._dropdown(kinds, kind, lambda k: replace({"MouseGesture": [name]} if k == "MouseGesture" else condition)),
                )
            )
            keys = [(k, k) for k in self._known_keys(name if _valid_key(name) else "")]
            rows.append((_("Key"), self._dropdown(keys, name if _valid_key(name) else None, lambda k: replace({"Key": [k, state]}))))
            rows.append(
                (
                    _("When"),
                    self._segmented(
                        [(_("Pressed"), "pressed"), (_("Released"), "released")],
                        state,
                        lambda s: self._set(index, [{"Key": [name, s]}, action]),
                    ),
                )
            )
        return self._panel(_("WHEN"), rows)

    def _then_panel(self, index, condition, action):
        kind, value = next(iter(action.items()))
        rows = []

        def replace(new_action):
            self._set(index, [condition, new_action])
            self.render()

        kinds = [("KeyPress", _("Press keys")), ("Execute", _("Run a command"))]
        if kind == "KeyPress":
            keys, send = value if isinstance(value, list) and len(value) == 2 else (value, "click")
            keys = keys if isinstance(keys, list) else [keys]
            rows.append((_("Action"), self._dropdown(kinds, kind, lambda k: replace({"Execute": []} if k == "Execute" else action))))
            caps = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            for i, k in enumerate(keys):
                if i:
                    caps.pack_start(_label("+", "sf-caption"), False, False, 0)
                caps.pack_start(_chip(_key_name(k), "key"), False, False, 0)
            record = Gtk.Button(label=_("Record"))
            record.get_style_context().add_class("sf-pill-button")
            record.get_style_context().add_class("small")
            record.connect("clicked", lambda b: self._record(b, lambda ks: replace({"KeyPress": [ks, send]})))
            caps.pack_start(record, False, False, 4)
            rows.append((_("Keys"), caps))
            rows.append(
                (
                    _("Send as"),
                    self._segmented(list(_SEND_AS), send, lambda s: self._set(index, [condition, {"KeyPress": [keys, s]}])),
                )
            )
        else:
            args = value if isinstance(value, list) else [value]
            rows.append((_("Action"), self._dropdown(kinds, kind, lambda k: replace({"KeyPress": [[], "click"]} if k == "KeyPress" else action))))
            entry = Gtk.Entry()
            entry.get_style_context().add_class("sf-entry")
            entry.set_text(shlex.join(args) if args else "")
            entry.set_placeholder_text(_("Command"))
            entry.set_width_chars(22)

            def _typed(e):
                try:
                    parts = shlex.split(e.get_text())
                except ValueError:
                    return
                self._set(index, [condition, {"Execute": parts}])

            entry.connect("changed", _typed)
            rows.append((_("Command"), entry))
        return self._panel(_("THEN"), rows)

    def _record(self, button, on_keys):
        """Listen for the next key combination and hand back its key names."""
        popover = Gtk.Popover()
        popover.set_relative_to(button)
        popover.get_style_context().add_class("sf-popover")
        popover.add(_label(_("Press the keys now…  Esc cancels"), "sf-caption"))
        popover.get_child().show()
        toplevel = button.get_toplevel()

        def _pressed(_w, event):
            keysym = Gdk.keyval_name(event.keyval) or ""
            if keysym in ("Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Super_L", "Super_R", "Meta_L"):
                return True  # wait for the key that goes with the modifiers
            toplevel.disconnect(handler)
            popover.popdown()
            if keysym == "Escape":
                return True
            mods = [name for mask, name in _MODIFIER_KEYSYMS if event.state & mask]
            on_keys(mods + [keysym])
            return True

        handler = toplevel.connect("key-press-event", _pressed)
        popover.connect("closed", lambda *_a: toplevel.handler_is_connected(handler) and toplevel.disconnect(handler))
        popover.popup()
