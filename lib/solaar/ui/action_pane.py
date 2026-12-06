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

"""Right-hand collapsible side pane for configuring a selected button or key."""

import shlex

import gi

from solaar.i18n import _
from solaar.i18n import ngettext

from . import config_panel
from . import rules_page

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # NOQA: E402
from gi.repository import Pango  # NOQA: E402

_PANE_WIDTH = 276
_MAX_VISIBLE_CHOICES = 40  # never eagerly create 1,800+ GTK buttons for persistent-remappable-keys
_MAX_SEARCH_PERSIST = 25


def _label(text, *classes, xalign=0, wrap=False, ellipsize=False):
    lbl = Gtk.Label(label=text, xalign=xalign)
    for c in classes:
        lbl.get_style_context().add_class(c)
    if wrap:
        lbl.set_line_wrap(True)
        lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if ellipsize:
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
    return lbl


def _icon(name, size=14):
    img = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.MENU)
    img.set_pixel_size(size)
    return img


def control_name_for_cid(device, cid):
    """Return Solaar's canonical control name (e.g. 'Mute Microphone') for a HID++ CID."""
    for setting_name in ("divert-keys", "reprogrammable-keys", "persistent-remappable-keys"):
        setting = config_panel.find_setting(device, setting_name)
        if setting is None:
            continue
        for key in setting.choices:
            if int(key) == int(cid):
                return str(key)
    return ""


def _is_scroll_action(pretty_text):
    return pretty_text.lower().startswith("scroll ")


def _divert_choice(divert_setting, cid, target_int):
    if divert_setting is None or cid not in divert_setting.choices:
        return None
    for choice in divert_setting.choices[cid]:
        if int(choice) == target_int:
            return choice
    return None


class ActionPane(Gtk.Revealer):
    """Smoothly sliding collapsible right side pane for editing a selected button/key."""

    def __init__(self, pretty_action, on_edit_rules, on_rules_changed, on_close):
        super().__init__()
        self.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self.set_transition_duration(150)
        self.set_reveal_child(False)

        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        panel.get_style_context().add_class("sf-action-pane")
        panel.set_size_request(_PANE_WIDTH, -1)
        self._panel = panel
        self.add(panel)

        self._pretty_action = pretty_action
        self._on_edit_rules = on_edit_rules
        self._on_rules_changed = on_rules_changed
        self._on_close = on_close

        self._device = None
        self._spot = None
        self._keyboard = False
        self._query = ""
        self._adding_cmd = False
        self._rows_by_section = []  # [(header_widget, [(row_widget, search_text)])]
        self._persist_source = None  # (setting, cid, divert, current_val, is_diverted) for lazy search
        self._persist_box = None

        # Header
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        head.get_style_context().add_class("sf-pane-head")
        self._title = _label("", "sf-pane-title", ellipsize=True)
        self._subtitle = _label(_("Choose what pressing it does"), "sf-caption")
        head.pack_start(self._title, False, False, 0)
        head.pack_start(self._subtitle, False, False, 0)

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text(_("Search actions"))
        self._search.get_style_context().add_class("sf-search")
        self._search.set_margin_top(10)
        self._search.connect("search-changed", self._on_search)
        head.pack_start(self._search, False, False, 0)
        panel.pack_start(head, False, False, 0)

        # Scrollable action sections
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._body.get_style_context().add_class("sf-pane-body")
        scroll.add(self._body)
        scroll.get_child().get_style_context().add_class("sf-stage")
        panel.pack_start(scroll, True, True, 0)

        # Pinned footer with Reset to default
        foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        foot.get_style_context().add_class("sf-pane-foot")
        self._reset_btn = Gtk.Button(label=_("Reset to default"))
        self._reset_btn.get_style_context().add_class("sf-flat")
        self._reset_btn.set_halign(Gtk.Align.START)
        self._reset_btn.connect("clicked", lambda *_a: self._reset_to_default())
        foot.pack_start(self._reset_btn, False, False, 0)
        panel.pack_end(foot, False, False, 0)
        panel.show_all()

    def is_open(self):
        return self.get_reveal_child()

    def current_cid(self):
        return self._spot.cid if self._spot is not None and self.get_reveal_child() else None

    def open_for(self, device, spot, keyboard=False):
        self._device = device
        self._spot = spot
        self._keyboard = keyboard
        self._adding_cmd = False
        self._query = ""
        if self._search.get_text():
            self._search.set_text("")
        title = spot.name
        if keyboard and spot.function and spot.function.lower() != spot.name.lower():
            title = f"{spot.name} · {spot.function}"
        self._title.set_text(title)
        self.refresh()
        self.set_reveal_child(True)

    def close(self):
        self._spot = None
        self._device = None
        self._adding_cmd = False
        if self.get_reveal_child():
            self.set_reveal_child(False)
            if self._on_close:
                self._on_close()

    def refresh(self):
        if self._device is None or self._spot is None:
            return
        for child in self._body.get_children():
            self._body.remove(child)
        self._rows_by_section = []
        self._persist_source = None
        self._persist_box = None

        device = self._device
        spot = self._spot
        cid = spot.cid
        control_name = control_name_for_cid(device, cid)
        key_rules, gesture_rules = rules_page.rules_for_control(control_name)

        divert = config_panel.find_setting(device, "divert-keys")
        remap = config_panel.find_setting(device, "reprogrammable-keys")
        persist = config_panel.find_setting(device, "persistent-remappable-keys")

        divert_mode = None
        if divert is not None and divert._value and divert._value.get(cid) is not None:
            divert_mode = int(divert._value.get(cid))
        is_diverted = divert_mode is not None and divert_mode != 0

        # Primary action section (reprogrammable-keys, or capped persistent-remappable-keys if no remap)
        primary_name = None
        primary_setting = None
        if remap is not None and cid in remap.choices:
            primary_name, primary_setting = "reprogrammable-keys", remap
        elif persist is not None and cid in persist.choices:
            primary_name, primary_setting = "persistent-remappable-keys", persist

        if primary_setting is not None:
            current_remap = primary_setting._value.get(cid) if primary_setting._value else None
            all_choices = list(primary_setting.choices[cid])
            # If the primary list is huge (e.g. 1,800+ persistent keycodes), only render a small
            # subset upfront and let Search actions filter the full set lazily.
            if len(all_choices) > _MAX_VISIBLE_CHOICES:
                shown = []
                if current_remap is not None:
                    for c in all_choices:
                        if int(c) == int(current_remap):
                            shown.append(c)
                            break
                for c in all_choices:
                    if len(shown) >= _MAX_VISIBLE_CHOICES:
                        break
                    if c not in shown:
                        shown.append(c)
                self._persist_source = (primary_name, primary_setting, cid, divert, current_remap, is_diverted)
                all_choices = shown

            action_items = []
            scroll_items = []
            for choice in all_choices:
                pretty = self._pretty_action(_(str(choice)))
                is_default = int(choice) == int(cid)
                display = f"{pretty} ({_('default')})" if (self._keyboard and is_default) else pretty
                is_selected = (not is_diverted) and current_remap is not None and int(choice) == int(current_remap)
                item = (choice, display, pretty.lower(), is_selected)
                if _is_scroll_action(pretty):
                    scroll_items.append(item)
                else:
                    action_items.append(item)

            if action_items:
                sec_title = _("Key action") if self._keyboard else _("Button action")
                self._add_choice_section(sec_title, primary_name, primary_setting, cid, action_items, divert)
            if scroll_items:
                self._add_choice_section(_("Scroll"), primary_name, primary_setting, cid, scroll_items, divert)

        # Handled by Solaar section
        if divert is not None and cid in divert.choices:
            self._add_solaar_section(device, cid, control_name, divert, divert_mode, key_rules, gesture_rules)

        # Persistent remapping has ~1,800+ choices on mice like M720: never build all those buttons
        # upfront; instead expose them lazily when the user types in Search actions.
        if remap is not None and cid in remap.choices and persist is not None and cid in persist.choices:
            current_persist = persist._value.get(cid) if persist._value else None
            self._persist_source = ("persistent-remappable-keys", persist, cid, divert, current_persist, is_diverted)
            self._persist_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            self._persist_box.set_no_show_all(True)
            self._persist_box.set_visible(False)
            self._body.pack_start(self._persist_box, False, False, 0)

        # Reset button sensitivity
        has_resettable = (divert is not None and cid in divert.choices) or primary_setting is not None
        self._reset_btn.set_sensitive(has_resettable and bool(device.online))

        self._body.show_all()
        self._apply_filter()

    def _add_section_header(self, title):
        header = _label(title, "sf-pane-section")
        self._body.pack_start(header, False, False, 0)
        return header

    def _add_choice_section(self, title, setting_name, setting, cid, items, divert):
        header = self._add_section_header(title)
        rows = []
        for choice, display, search_key, is_selected in items:
            btn = Gtk.Button()
            btn.get_style_context().add_class("sf-pane-item")
            if is_selected:
                btn.get_style_context().add_class("current")
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row_box.pack_start(_label(display, ellipsize=True), True, True, 0)
            if is_selected:
                tick = _icon("object-select-symbolic", 14)
                tick.get_style_context().add_class("sf-pane-tick")
                row_box.pack_end(tick, False, False, 0)
            btn.add(row_box)
            btn.connect("clicked", lambda _b, c=choice, s=setting, n=setting_name, d=divert: self._pick_action(s, n, cid, c, d))
            self._body.pack_start(btn, False, False, 0)
            rows.append((btn, search_key + " " + display.lower()))
        self._rows_by_section.append((header, rows))

    def _add_solaar_section(self, device, cid, control_name, divert, divert_mode, key_rules, gesture_rules):
        header = self._add_section_header(_("Handled by Solaar"))
        rows = []

        divert_1 = _divert_choice(divert, cid, 1)
        divert_2 = _divert_choice(divert, cid, 2)
        supports_gestures = (not self._keyboard) and (
            divert_2 is not None
            or bool(gesture_rules)
            or "gesture" in control_name.lower()
            or "thumb" in (self._spot.name or "").lower()
        )
        gesture_active = supports_gestures and (divert_mode == 2 or (divert_mode == 1 and bool(gesture_rules) and not key_rules))
        rules_active = divert_mode == 1 and not gesture_active

        # Row 1: Keyboard shortcut [Record]
        shortcut_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        shortcut_row.get_style_context().add_class("sf-pane-action-row")
        shortcut_row.pack_start(_label(_("Keyboard shortcut")), True, True, 0)
        rec_btn = Gtk.Button(label=_("Record"))
        rec_btn.get_style_context().add_class("sf-pane-pill")
        rec_btn.connect(
            "clicked",
            lambda b: rules_page.record_keys(b, lambda keys: self._save_shortcut(device, cid, control_name, divert, keys)),
        )
        shortcut_row.pack_end(rec_btn, False, False, 0)
        self._body.pack_start(shortcut_row, False, False, 0)
        rows.append((shortcut_row, "keyboard shortcut record"))

        # Row 2: Run a command [Add]
        cmd_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        cmd_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cmd_row.get_style_context().add_class("sf-pane-action-row")
        cmd_row.pack_start(_label(_("Run a command")), True, True, 0)
        add_btn = Gtk.Button(label=_("Cancel") if self._adding_cmd else _("Add"))
        add_btn.get_style_context().add_class("sf-pane-pill")
        add_btn.connect("clicked", lambda *_a: self._toggle_cmd_form())
        cmd_row.pack_end(add_btn, False, False, 0)
        cmd_wrap.pack_start(cmd_row, False, False, 0)

        if self._adding_cmd:
            cmd_form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            cmd_form.get_style_context().add_class("sf-pane-inline-form")
            entry = Gtk.Entry()
            entry.get_style_context().add_class("sf-entry")
            entry.set_placeholder_text(_("e.g. systemctl --user ..."))
            # Pre-fill from existing Execute rule if present
            for comps in key_rules:
                _conds, acts = rules_page._split(comps)
                if acts and "Execute" in acts[0]:
                    args = acts[0]["Execute"]
                    args = args if isinstance(args, list) else [args]
                    entry.set_text(shlex.join(str(a) for a in args))
                    break
            err_lbl = _label("", "sf-problem", wrap=True)
            err_lbl.set_no_show_all(True)
            err_lbl.set_visible(False)

            def _submit(*_a):
                text = entry.get_text().strip()
                if not text:
                    err_lbl.set_text(_("Enter a command to run"))
                    err_lbl.set_visible(True)
                    return
                try:
                    parts = shlex.split(text)
                except ValueError as err:
                    err_lbl.set_text(str(err))
                    err_lbl.set_visible(True)
                    return
                self._adding_cmd = False
                self._save_command(device, cid, control_name, divert, parts)

            entry.connect("activate", _submit)
            save_btn = Gtk.Button(label=_("Save command"))
            save_btn.get_style_context().add_class("sf-suggested")
            save_btn.get_style_context().add_class("small")
            save_btn.set_halign(Gtk.Align.END)
            save_btn.connect("clicked", _submit)
            cmd_form.pack_start(entry, False, False, 0)
            cmd_form.pack_start(err_lbl, False, False, 0)
            cmd_form.pack_start(save_btn, False, False, 0)
            cmd_wrap.pack_start(cmd_form, False, False, 0)

        self._body.pack_start(cmd_wrap, False, False, 0)
        rows.append((cmd_wrap, "run a command execute script add"))

        # Row 3: Send to my rules (divert = 1)
        if divert_1 is not None:
            rules_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            rules_btn = Gtk.Button()
            rules_btn.get_style_context().add_class("sf-pane-item")
            if rules_active:
                rules_btn.get_style_context().add_class("current")
            rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            rbox.pack_start(_label(_("Send to my rules")), True, True, 0)
            if rules_active:
                tick = _icon("object-select-symbolic", 14)
                tick.get_style_context().add_class("sf-pane-tick")
                rbox.pack_end(tick, False, False, 0)
            rules_btn.add(rbox)
            rules_btn.connect("clicked", lambda *_a: self._set_divert(device, divert, cid, divert_1))
            rules_wrap.pack_start(rules_btn, False, False, 0)

            if key_rules and (rules_active or not gesture_active):
                info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                info.get_style_context().add_class("sf-pane-rule-note")
                summary = rules_page.describe_rule(key_rules[0])
                if len(key_rules) == 1:
                    note_text = _("Your rule: %s") % summary
                else:
                    note_text = ngettext("%d matching rule", "%d matching rules", len(key_rules)) % len(key_rules)
                    if summary:
                        note_text += f" ({summary})"
                info.pack_start(_label(note_text, "sf-caption", wrap=True), False, False, 0)
                edit_link = Gtk.Button(label=_("Edit in Rules"))
                edit_link.get_style_context().add_class("sf-pane-link")
                edit_link.set_halign(Gtk.Align.START)
                edit_link.connect("clicked", lambda *_a: self._on_edit_rules(control_name))
                info.pack_start(edit_link, False, False, 0)
                rules_wrap.pack_start(info, False, False, 0)

            self._body.pack_start(rules_wrap, False, False, 0)
            rows.append((rules_wrap, "send to my rules diverted"))

        # Row 4: Mouse gestures
        if supports_gestures:
            g_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            g_btn = Gtk.Button()
            g_btn.get_style_context().add_class("sf-pane-item")
            if gesture_active:
                g_btn.get_style_context().add_class("current")
            gbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            gbox.pack_start(_label(_("Mouse gestures")), True, True, 0)
            if gesture_active:
                tick = _icon("object-select-symbolic", 14)
                tick.get_style_context().add_class("sf-pane-tick")
                gbox.pack_end(tick, False, False, 0)
            g_btn.add(gbox)
            target_choice = divert_2 if divert_2 is not None else divert_1
            if target_choice is not None:
                g_btn.connect("clicked", lambda *_a, tc=target_choice: self._set_divert(device, divert, cid, tc))
            g_wrap.pack_start(g_btn, False, False, 0)

            if gesture_rules:
                g_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                g_info.get_style_context().add_class("sf-pane-rule-note")
                count = len(gesture_rules)
                g_info.pack_start(
                    _label(ngettext("%d gesture in your rules", "%d gestures in your rules", count) % count, "sf-caption", wrap=True),
                    False,
                    False,
                    0,
                )
                edit_link = Gtk.Button(label=_("Edit in Rules"))
                edit_link.get_style_context().add_class("sf-pane-link")
                edit_link.set_halign(Gtk.Align.START)
                edit_link.connect("clicked", lambda *_a: self._on_edit_rules(control_name))
                g_info.pack_start(edit_link, False, False, 0)
                g_wrap.pack_start(g_info, False, False, 0)

            self._body.pack_start(g_wrap, False, False, 0)
            rows.append((g_wrap, "mouse gestures raw xy"))

        self._rows_by_section.append((header, rows))

    def _on_search(self, entry):
        self._query = entry.get_text().strip().lower()
        self._apply_filter()

    def _apply_filter(self):
        q = self._query
        for header, rows in self._rows_by_section:
            any_visible = False
            for widget, text in rows:
                match = (not q) or (q in text)
                widget.set_visible(match)
                if match:
                    any_visible = True
            header.set_visible(any_visible)

        # Lazily populate matching "Stored on the device" choices only when searching (2+ chars)
        if self._persist_box is not None and self._persist_source is not None:
            for child in self._persist_box.get_children():
                self._persist_box.remove(child)
            if len(q) >= 2:
                setting_name, setting, cid, divert, current_val, is_diverted = self._persist_source
                matches = []
                for choice in setting.choices.get(cid, ()):
                    raw = str(choice)
                    if q in raw.lower():
                        pretty = self._pretty_action(_(raw))
                        is_sel = (not is_diverted) and current_val is not None and int(choice) == int(current_val)
                        matches.append((choice, pretty, is_sel))
                        if len(matches) >= _MAX_SEARCH_PERSIST:
                            break
                if matches:
                    self._persist_box.pack_start(_label(_("Stored on the device"), "sf-pane-section"), False, False, 0)
                    for choice, display, is_selected in matches:
                        btn = Gtk.Button()
                        btn.get_style_context().add_class("sf-pane-item")
                        if is_selected:
                            btn.get_style_context().add_class("current")
                        row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        row_box.pack_start(_label(display, ellipsize=True), True, True, 0)
                        if is_selected:
                            tick = _icon("object-select-symbolic", 14)
                            tick.get_style_context().add_class("sf-pane-tick")
                            row_box.pack_end(tick, False, False, 0)
                        btn.add(row_box)
                        btn.connect(
                            "clicked",
                            lambda _b, c=choice, s=setting, n=setting_name, d=divert: self._pick_action(s, n, cid, c, d),
                        )
                        self._persist_box.pack_start(btn, False, False, 0)
                    self._persist_box.show_all()
                    self._persist_box.set_visible(True)
                    return
            self._persist_box.set_visible(False)

    def _toggle_cmd_form(self):
        self._adding_cmd = not self._adding_cmd
        self.refresh()

    def _pick_action(self, setting, setting_name, cid, choice, divert):
        device = self._device
        if device is None:
            return
        # If currently diverted, switch back to Regular so the hardware button action fires
        if divert is not None and cid in divert.choices:
            current_div = divert._value.get(cid) if divert._value else 0
            if current_div is not None and int(current_div) != 0:
                reg = _divert_choice(divert, cid, 0)
                if reg is not None:
                    config_panel.unlock_setting(device, "divert-keys")
                    config_panel.change_setting(device, divert, [cid, reg])
        config_panel.unlock_setting(device, setting_name)
        config_panel.change_setting(device, setting, [cid, choice])

    def _set_divert(self, device, divert, cid, choice):
        config_panel.unlock_setting(device, "divert-keys")
        config_panel.change_setting(device, divert, [cid, choice])

    def _save_shortcut(self, device, cid, control_name, divert, keys):
        if not control_name or not keys:
            return
        divert_1 = _divert_choice(divert, cid, 1)
        if divert_1 is not None:
            self._set_divert(device, divert, cid, divert_1)
        rules_page.upsert_control_rule(control_name, {"KeyPress": [keys, "click"]})
        if self._on_rules_changed:
            self._on_rules_changed()
        self.refresh()

    def _save_command(self, device, cid, control_name, divert, parts):
        if not control_name or not parts:
            return
        divert_1 = _divert_choice(divert, cid, 1)
        if divert_1 is not None:
            self._set_divert(device, divert, cid, divert_1)
        rules_page.upsert_control_rule(control_name, {"Execute": parts})
        if self._on_rules_changed:
            self._on_rules_changed()
        self.refresh()

    def _reset_to_default(self):
        device = self._device
        spot = self._spot
        if device is None or spot is None:
            return
        cid = spot.cid
        divert = config_panel.find_setting(device, "divert-keys")
        if divert is not None and cid in divert.choices:
            reg = _divert_choice(divert, cid, 0)
            if reg is not None:
                config_panel.unlock_setting(device, "divert-keys")
                config_panel.change_setting(device, divert, [cid, reg])
        for name in ("reprogrammable-keys", "persistent-remappable-keys"):
            setting = config_panel.find_setting(device, name)
            if setting is not None and cid in setting.choices:
                choices = list(setting.choices[cid])
                default_choice = next((c for c in choices if int(c) == int(cid)), choices[0] if choices else None)
                if default_choice is not None:
                    config_panel.unlock_setting(device, name)
                    config_panel.change_setting(device, setting, [cid, default_choice])
