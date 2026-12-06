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
import difflib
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
_MODIFIER_NAMES = frozenset(
    {
        "Shift_L",
        "Shift_R",
        "Control_L",
        "Control_R",
        "Alt_L",
        "Alt_R",
        "Super_L",
        "Super_R",
        "Meta_L",
        "Meta_R",
        "Hyper_L",
        "Hyper_R",
        "ISO_Level3_Shift",
    }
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
        if not isinstance(c, dict):
            continue
        if "Key" in c:
            name = c["Key"][0] if isinstance(c["Key"], list) and c["Key"] else c["Key"]
            if not _valid_key(name):
                return _("“%s” isn’t a key Solaar knows, so this rule never runs") % name
        elif "Execute" in c:
            args = c["Execute"]
            if not args or (isinstance(args, list) and not any(str(a).strip() for a in args)):
                return _("Command is empty, so this rule won’t run")
    return None


def _user_rule():
    top = diversion.rules
    for r in getattr(top, "components", []):
        if isinstance(r, diversion.Rule) and r.source == diversion._file_path:
            return r
    return None


def user_rules_data():
    """List of user rule component lists, read from Solaar's live diversion rules."""
    user = _user_rule()
    return [[c.data() for c in r.components] for r in (user.components if user else [])]


def save_user_rules_data(rules_list):
    """Write a list of rule component lists through Solaar's rule-file persistence."""
    user = diversion.Rule([{"Rule": c} for c in rules_list], source=diversion._file_path)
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
    return bool(diversion._save_config_rule_file(diversion._file_path))


def _rule_matches_control(components, control_name):
    """Return 'gesture', 'key', or None depending on whether a rule is triggered by control_name."""
    if not control_name:
        return None
    conditions, _actions = _split(components)
    for c in conditions:
        if not isinstance(c, dict) or not c:
            continue
        kind, value = next(iter(c.items()))
        if kind == "Key":
            name = value[0] if isinstance(value, list) and value else value
            if str(name) == control_name:
                return "key"
        elif kind == "MouseGesture":
            moves = value if isinstance(value, list) else [value]
            if moves and str(moves[0]) == control_name:
                return "gesture"
    return None


def rules_for_control(control_name, rules_list=None):
    """Return (key_rules, gesture_rules) matching a Solaar control name."""
    key_rules, gesture_rules = [], []
    for comps in user_rules_data() if rules_list is None else rules_list:
        hit = _rule_matches_control(comps, control_name)
        if hit == "key":
            key_rules.append(comps)
        elif hit == "gesture":
            gesture_rules.append(comps)
    return key_rules, gesture_rules


def describe_rule(components):
    """Plain-language one-line summary for the side pane (e.g. 'when pressed, run ...')."""
    conditions, actions = _split(components)
    when_text = ""
    if conditions:
        kind, value = next(iter(conditions[0].items()))
        if kind == "Key":
            _name, state = (value + ["pressed"])[:2] if isinstance(value, list) else (value, "pressed")
            when_text = _("when %s") % _(state)
        elif kind == "MouseGesture":
            moves = value if isinstance(value, list) else [value]
            rest = [m for m in moves[1:] if m in _ARROWS]
            when_text = _("on %s") % ", ".join(_ARROWS[m] for m in rest) if rest else _("on click")
    then_text = ""
    if actions:
        kind, value = next(iter(actions[0].items()))
        if kind == "Execute":
            args = value if isinstance(value, list) else [value]
            then_text = _("run %s") % " ".join(str(a) for a in args)
        elif kind == "KeyPress":
            keys, _send = value if isinstance(value, list) and len(value) == 2 else (value, "click")
            keys = keys if isinstance(keys, list) else [keys]
            then_text = _("press %s") % " + ".join(_key_name(str(k)) for k in keys)
        else:
            then_text = str(kind)
    if when_text and then_text:
        return f"{when_text}, {then_text}"
    return then_text or when_text


def upsert_control_rule(control_name, action_dict, gesture=False):
    """Replace the first simple rule for control_name (or append a new one) and save."""
    rules_list = user_rules_data()
    new_rule = (
        [{"MouseGesture": [control_name]}, action_dict]
        if gesture
        else [{"Key": [control_name, "pressed"]}, action_dict]
    )
    target_kind = "gesture" if gesture else "key"
    for idx, comps in enumerate(rules_list):
        if _rule_matches_control(comps, control_name) == target_kind and _simple(comps):
            rules_list[idx] = new_rule
            break
    else:
        rules_list.append(new_rule)
    return save_user_rules_data(rules_list)


def _normalize_recorded_keysym(event):
    keysym = Gdk.keyval_name(event.keyval) or ""
    # When Shift is held, GDK reports uppercase letters (e.g. "H"); Solaar rules use lowercase ("h") + Shift_L.
    if len(keysym) == 1 and keysym.isupper() and (event.state & Gdk.ModifierType.SHIFT_MASK):
        lower = Gdk.keyval_name(Gdk.keyval_to_lower(event.keyval))
        if lower:
            keysym = lower
    return keysym


def record_keys(button, on_keys):
    """Listen for the next key combination (or standalone modifier tap) and hand back its key names."""
    popover = Gtk.Popover()
    popover.set_relative_to(button)
    popover.get_style_context().add_class("sf-popover")
    popover.add(_label(_("Press the keys now…  Esc cancels"), "sf-caption"))
    popover.get_child().show()
    toplevel = button.get_toplevel()
    pending_mod = [None]
    finished = [False]

    def _cleanup():
        for h in (press_handler, release_handler):
            if toplevel.handler_is_connected(h):
                toplevel.disconnect(h)

    def _finish(keys):
        if finished[0]:
            return
        finished[0] = True
        _cleanup()
        popover.popdown()
        if keys:
            on_keys(keys)

    def _pressed(_w, event):
        keysym = _normalize_recorded_keysym(event)
        if not keysym:
            return True
        if keysym == "Escape":
            _finish(None)
            return True
        if keysym in _MODIFIER_NAMES:
            pending_mod[0] = keysym
            return True  # allow either combo or standalone modifier tap on release
        pending_mod[0] = None
        mods = [name for mask, name in _MODIFIER_KEYSYMS if event.state & mask]
        _finish(mods + [keysym])
        return True

    def _released(_w, event):
        keysym = Gdk.keyval_name(event.keyval) or ""
        if pending_mod[0] and keysym == pending_mod[0]:
            _finish([keysym])
            return True
        return False

    press_handler = toplevel.connect("key-press-event", _pressed)
    release_handler = toplevel.connect("key-release-event", _released)
    popover.connect("closed", lambda *_a: _cleanup())
    popover.popup()


def count_rule_changes(current_rules, saved_rules):
    """Minimal edit count between saved_rules and current_rules (so deleting rule #1 counts as 1)."""
    a = [repr(r) for r in saved_rules]
    b = [repr(r) for r in current_rules]
    matcher = difflib.SequenceMatcher(None, a, b)
    total = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            total += max(i2 - i1, j2 - j1)
        elif tag == "delete":
            total += i2 - i1
        elif tag == "insert":
            total += j2 - j1
    return total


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
        self._cards = {}  # rule index -> rendered card widget for fast in-place swaps

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        column.set_halign(Gtk.Align.CENTER)
        column.set_margin_top(24)
        column.set_margin_bottom(24)
        column.set_margin_start(24)
        column.set_margin_end(24)
        self._column = column
        self.connect("size-allocate", self._on_resize)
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

    def _on_resize(self, _widget, alloc):
        target = max(480, min(_WIDTH, alloc.width - 48))
        if self._column.get_size_request()[0] != target:
            self._column.set_size_request(target, -1)

    def load(self):
        self._rules = user_rules_data()
        self._saved = copy.deepcopy(self._rules)
        self._editing = None
        self.render()
        self._changed()

    def dirty(self):
        return self._rules != self._saved

    def changes(self):
        return count_rule_changes(self._rules, self._saved)

    def save(self):
        if save_user_rules_data(self._rules):
            self._saved = copy.deepcopy(self._rules)
            self._changed()
            return True
        return False

    def discard(self):
        diversion.load_config_rule_file()
        self.load()

    def focus_control(self, control_name):
        """Filter/open the first rule matching control_name (called from 'Edit in Rules')."""
        self.load()
        self._search.set_text("")
        self._query = ""
        for idx, comps in enumerate(self._rules):
            if _rule_matches_control(comps, control_name) is not None:
                if _simple(comps):
                    self._editing = idx
                break
        self.render()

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
        self._cards = {}
        for index, components in enumerate(self._rules):
            if self._matches(components):
                card = self._card(index, components)
                self._cards[index] = card
                self._list.pack_start(card, False, False, 0)
        if not self._rules:
            empty = _label(_("No rules yet. Add one with +."), "sf-faint", xalign=0.5)
            empty.set_margin_top(48)
            self._list.pack_start(empty, False, False, 0)
        self._list.show_all()

    def _rerender_cards(self, *indices):
        """Swap only the changed rule card(s) in-place instead of rebuilding the whole list."""
        for index in indices:
            if index is None or not (0 <= index < len(self._rules)):
                continue
            old = self._cards.get(index)
            if old is None:
                self.render()
                return
            pos = self._list.get_children().index(old)
            self._list.remove(old)
            new_card = self._card(index, self._rules[index])
            new_card.show_all()
            self._cards[index] = new_card
            self._list.pack_start(new_card, False, False, 0)
            self._list.reorder_child(new_card, pos)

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
        populated = [False]

        def _populate(*_args):
            if populated[0]:
                return
            populated[0] = True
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

        popover.connect("show", _populate)
        button.set_popover(popover)
        return button

    # editing

    def _edit(self, index):
        # Only open the 2-column inline editor for simple 1-condition -> 1-action rules;
        # multi-component rules open in the full editor so extra parts are never truncated.
        if _simple(self._rules[index]):
            prev = self._editing
            self._editing = index
            if prev != index:
                self._rerender_cards(prev, index)
        else:
            self._open_full_editor()
        return True

    def _done(self):
        prev = self._editing
        self._editing = None
        if prev is not None:
            self._rerender_cards(prev)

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

    def _current_pair(self, index):
        conditions, actions = _split(self._rules[index])
        condition = conditions[0] if conditions else {"Key": ["", "pressed"]}
        action = actions[0] if actions else {"KeyPress": [[], "click"]}
        return condition, action

    def _update_condition(self, index, new_condition, rerender=False):
        _condition, action = self._current_pair(index)
        self._set(index, [new_condition, action])
        if rerender:
            self._rerender_cards(index)

    def _update_action(self, index, new_action, rerender=False):
        condition, _action = self._current_pair(index)
        self._set(index, [condition, new_action])
        if rerender:
            self._rerender_cards(index)

    def _editor(self, index, components):
        conditions, actions = _split(components)
        condition = conditions[0] if conditions else {"Key": ["", "pressed"]}
        action = actions[0] if actions else {"KeyPress": [[], "click"]}
        cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        cols.pack_start(self._when_panel(index, condition), True, True, 0)
        cols.pack_start(self._then_panel(index, action), True, True, 0)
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
        """A value pill that lazily populates its choice list when opened."""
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
        populated = [False]

        def _populate(*_args):
            if not populated[0]:
                populated[0] = True
                config_panel.choice_list(popover, items, current, on_pick)

        popover.connect("show", _populate)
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

    def _when_panel(self, index, condition):
        kind, value = next(iter(condition.items()))
        rows = []

        def replace(new_condition):
            self._update_condition(index, new_condition, rerender=True)

        kinds = [("MouseGesture", _("Mouse gesture")), ("Key", _("Key press"))]
        if kind == "MouseGesture":
            moves = value if isinstance(value, list) else [value]
            button = moves[0] if moves and moves[0] not in diversion.MouseGesture.MOVEMENTS else ""
            movement = next((m for m in moves if m in _ARROWS), None)
            rows.append(
                (
                    _("Condition"),
                    self._dropdown(kinds, kind, lambda k: replace({"Key": [button or "", "pressed"]} if k == "Key" else self._current_pair(index)[0])),
                )
            )
            keys = [(k, _button_name(k)) for k in self._known_keys(button)]
            rows.append(
                (
                    _("Button"),
                    self._dropdown(
                        keys,
                        button,
                        lambda b: replace(
                            {"MouseGesture": [b] + ([m] if (m := self._current_gesture_movement(index)) else [])}
                        ),
                    ),
                )
            )
            rows.append(
                (
                    _("Movement"),
                    self._segmented(
                        [(t, v) for t, v in _MOVEMENTS],
                        movement,
                        lambda m: self._update_condition(
                            index,
                            {"MouseGesture": ([button] if button else []) + ([m] if m else [])},
                            rerender=False,
                        ),
                    ),
                )
            )
        else:
            name, state = (value + ["pressed"])[:2] if isinstance(value, list) else (value, "pressed")
            rows.append(
                (
                    _("Condition"),
                    self._dropdown(kinds, kind, lambda k: replace({"MouseGesture": [name]} if k == "MouseGesture" else self._current_pair(index)[0])),
                )
            )
            keys = [(k, k) for k in self._known_keys(name if _valid_key(name) else "")]
            rows.append(
                (
                    _("Key"),
                    self._dropdown(
                        keys,
                        name if _valid_key(name) else None,
                        lambda k: replace({"Key": [k, self._current_key_state(index)]}),
                    ),
                )
            )
            rows.append(
                (
                    _("When"),
                    self._segmented(
                        [(_("Pressed"), "pressed"), (_("Released"), "released")],
                        state,
                        lambda s: self._update_condition(index, {"Key": [name, s]}, rerender=False),
                    ),
                )
            )
        return self._panel(_("WHEN"), rows)

    def _current_gesture_movement(self, index):
        cond, _action = self._current_pair(index)
        val = cond.get("MouseGesture", [])
        moves = val if isinstance(val, list) else [val]
        return next((m for m in moves if m in _ARROWS), None)

    def _current_key_state(self, index):
        cond, _action = self._current_pair(index)
        val = cond.get("Key", ["", "pressed"])
        return val[1] if isinstance(val, list) and len(val) > 1 else "pressed"

    def _current_keypress_send(self, index):
        _cond, act = self._current_pair(index)
        val = act.get("KeyPress", [[], "click"])
        return val[1] if isinstance(val, list) and len(val) == 2 else "click"

    def _then_panel(self, index, action):
        kind, value = next(iter(action.items()))
        rows = []

        def replace(new_action):
            self._update_action(index, new_action, rerender=True)

        kinds = [("KeyPress", _("Press keys")), ("Execute", _("Run a command"))]
        if kind == "KeyPress":
            keys, send = value if isinstance(value, list) and len(value) == 2 else (value, "click")
            keys = keys if isinstance(keys, list) else [keys]
            rows.append(
                (
                    _("Action"),
                    self._dropdown(kinds, kind, lambda k: replace({"Execute": []} if k == "Execute" else self._current_pair(index)[1])),
                )
            )
            caps = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            for i, k in enumerate(keys):
                if i:
                    caps.pack_start(_label("+", "sf-caption"), False, False, 0)
                caps.pack_start(_chip(_key_name(k), "key"), False, False, 0)
            record = Gtk.Button(label=_("Record"))
            record.get_style_context().add_class("sf-pill-button")
            record.get_style_context().add_class("small")
            record.connect("clicked", lambda b: record_keys(b, lambda ks: replace({"KeyPress": [ks, self._current_keypress_send(index)]})))
            caps.pack_start(record, False, False, 4)
            rows.append((_("Keys"), caps))
            rows.append(
                (
                    _("Send as"),
                    self._segmented(
                        list(_SEND_AS),
                        send,
                        lambda s: self._update_action(index, {"KeyPress": [keys, s]}, rerender=False),
                    ),
                )
            )
        else:
            args = value if isinstance(value, list) else [value]
            rows.append(
                (
                    _("Action"),
                    self._dropdown(kinds, kind, lambda k: replace({"KeyPress": [[], "click"]} if k == "KeyPress" else self._current_pair(index)[1])),
                )
            )
            entry = Gtk.Entry()
            entry.get_style_context().add_class("sf-entry")
            entry.set_text(shlex.join(args) if args else "")
            entry.set_placeholder_text(_("Command"))
            entry.set_width_chars(22)

            def _typed(e):
                ctx = e.get_style_context()
                text = e.get_text().strip()
                if not text:
                    ctx.add_class("sf-entry-error")
                    e.set_tooltip_text(_("Command cannot be empty"))
                    self._update_action(index, {"Execute": []}, rerender=False)
                    return
                try:
                    parts = shlex.split(text)
                except ValueError as err:
                    ctx.add_class("sf-entry-error")
                    e.set_tooltip_text(str(err))
                    return
                ctx.remove_class("sf-entry-error")
                e.set_tooltip_text(None)
                self._update_action(index, {"Execute": parts}, rerender=False)

            entry.connect("changed", _typed)
            rows.append((_("Command"), entry))
        return self._panel(_("THEN"), rows)
