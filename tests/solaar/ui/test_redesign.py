## Copyright (C) 2026  Solaar Contributors https://pwr-solaar.github.io/Solaar/
##
## This program is free software; you can redistribute it and/or modify
## it under the terms of the GNU General Public License as published by
## the Free Software Foundation; either version 2 of the License, or
## (at your option) any later version.

import json
import os
import sys
import tempfile
import time
import unittest

from types import SimpleNamespace
from unittest import mock

# Allow running directly with `python3 -m unittest` from repo root without editable install
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_LIB_DIR = os.path.join(_REPO_ROOT, "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

from solaar.ui import action_pane  # NOQA: E402
from solaar.ui import config_panel  # NOQA: E402
from solaar.ui import device_assets  # NOQA: E402
from solaar.ui import device_stage  # NOQA: E402
from solaar.ui import osd  # NOQA: E402
from solaar.ui import rules_page  # NOQA: E402
from solaar.ui import style  # NOQA: E402
from solaar.ui import tray  # NOQA: E402
from solaar.ui import window  # NOQA: E402


def _relative_luminance(hex_color):
    hex_color = hex_color.lstrip("#")
    r, g, b = (int(hex_color[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_ratio(fg, bg):
    l1, l2 = _relative_luminance(fg), _relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


class TestDeviceAssets(unittest.TestCase):
    def test_removeprefix_py38_compat(self):
        self.assertEqual(device_assets._removeprefix("SLOT_NAME_MUTE", "SLOT_NAME_"), "MUTE")
        self.assertEqual(device_assets._removeprefix("OTHER", "SLOT_NAME_"), "OTHER")

    def test_cache_key_uses_hardware_identity_not_object_id(self):
        d1 = SimpleNamespace(product_id="405e", wpid="405e", kind="mouse", codename="M720")
        d2 = SimpleNamespace(product_id="405e", wpid="405e", kind="mouse", codename="M720")
        d3 = SimpleNamespace(product_id="b369", wpid="b369", kind="keyboard", codename="MX Keys Mini")
        self.assertEqual(device_assets._key(d1), device_assets._key(d2))
        self.assertNotEqual(device_assets._key(d1), device_assets._key(d3))

    def test_load_index_preserves_stale_cache_when_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "index.json")
            payload = {"devices": {"m720_triathlon": {"modelIds": ["405e"]}}}
            with open(dest, "w") as f:
                json.dump(payload, f)
            # Mark cached index as older than _INDEX_MAX_AGE
            old_ts = time.time() - device_assets._INDEX_MAX_AGE - 100
            os.utime(dest, (old_ts, old_ts))

            orig_index = device_assets._index
            try:
                device_assets._index = None
                with mock.patch.object(device_assets, "cache_dir", return_value=tmp):
                    with mock.patch.object(device_assets, "_fetch", side_effect=OSError("offline")):
                        loaded = device_assets._load_index()
                self.assertIn("m720_triathlon", loaded)
                self.assertTrue(os.path.exists(dest))
            finally:
                device_assets._index = orig_index


class TestRulesPageLogic(unittest.TestCase):
    def test_count_rule_changes_deleting_first_rule_counts_as_one(self):
        saved = [[{"Key": [f"K{i}", "pressed"]}, {"KeyPress": [["a"], "click"]}] for i in range(7)]
        current = saved[1:]
        self.assertEqual(rules_page.count_rule_changes(current, saved), 1)

    def test_simple_rejects_multi_component_rules(self):
        complex_rule = [
            {"Active": "firefox"},
            {"Key": ["0", "pressed"]},
            {"KeyPress": [["Print"], "click"]},
        ]
        self.assertFalse(rules_page._simple(complex_rule))
        self.assertIsNotNone(rules_page._problem(complex_rule))

    def test_problem_detects_empty_execute(self):
        rule = [{"Key": ["Mute Microphone", "pressed"]}, {"Execute": []}]
        self.assertIsNotNone(rules_page._problem(rule))
        ok_rule = [{"Key": ["Mute Microphone", "pressed"]}, {"Execute": ["echo", "hi"]}]
        self.assertIsNone(rules_page._problem(ok_rule))

    def test_update_condition_and_action_do_not_clobber_each_other(self):
        page = rules_page.RulesPage.__new__(rules_page.RulesPage)
        page._rules = [[{"MouseGesture": ["MultiPlatform Gesture Button", "Mouse Up"]}, {"KeyPress": [["Super_L", "a"], "click"]}]]
        page._saved = [[{"MouseGesture": ["MultiPlatform Gesture Button", "Mouse Up"]}, {"KeyPress": [["Super_L", "a"], "click"]}]]
        page._on_dirty = lambda _n: None
        page.render = lambda: None

        # Simulate editing Movement without rerender, then editing Send as without rerender
        page._update_condition(0, {"MouseGesture": ["MultiPlatform Gesture Button", "Mouse Down"]}, rerender=False)
        page._update_action(0, {"KeyPress": [["Super_L", "a"], "depress"]}, rerender=False)

        self.assertEqual(
            page._rules[0],
            [
                {"MouseGesture": ["MultiPlatform Gesture Button", "Mouse Down"]},
                {"KeyPress": [["Super_L", "a"], "depress"]},
            ],
        )

    def test_rules_for_control_and_describe(self):
        sample = [
            [{"Key": ["Mute Microphone", "pressed"]}, {"Execute": ["systemctl", "--user", "kill", "micmute.service"]}],
            [{"MouseGesture": ["MultiPlatform Gesture Button"]}, {"KeyPress": [["Super_L"], "click"]}],
            [{"MouseGesture": ["MultiPlatform Gesture Button", "Mouse Left"]}, {"KeyPress": [["Super_L", "Page_Up"], "click"]}],
        ]
        key_rules, gesture_rules = rules_page.rules_for_control("Mute Microphone", sample)
        self.assertEqual(len(key_rules), 1)
        self.assertEqual(len(gesture_rules), 0)
        self.assertIn("systemctl --user kill micmute.service", rules_page.describe_rule(key_rules[0]))

        key_rules, gesture_rules = rules_page.rules_for_control("MultiPlatform Gesture Button", sample)
        self.assertEqual(len(key_rules), 0)
        self.assertEqual(len(gesture_rules), 2)


class TestStageAndStyleAndTray(unittest.TestCase):
    def test_spread_prevents_overlap(self):
        tops = device_stage._spread([100, 105, 110], [50, 50, 50], gap=10, low=20, high=500)
        self.assertEqual(len(tops), 3)
        for i in range(len(tops) - 1):
            self.assertGreaterEqual(tops[i + 1] - (tops[i] + 50), 9.99)

    def test_style_listeners_unsubscribe_and_dedupe(self):
        called = []
        cb = lambda: called.append(1)  # NOQA: E731
        style.on_change(cb)
        style.on_change(cb)
        self.assertEqual(style._listeners.count(cb), 1)
        style.off_change(cb)
        self.assertNotIn(cb, style._listeners)

    def test_wcag_aa_contrast_for_faint_and_dim_tokens(self):
        # Dark theme: faint & dim against stage (#1d1d20) and sidebar (#2a2a2e)
        dark = style._TOKENS["dark"]
        self.assertGreaterEqual(_contrast_ratio(dark["sf_faint"], dark["sf_stage"]), 4.5)
        self.assertGreaterEqual(_contrast_ratio(dark["sf_faint"], dark["sf_sidebar"]), 4.5)
        self.assertGreaterEqual(_contrast_ratio(dark["sf_dim"], dark["sf_card"]), 4.5)

        # Light theme: faint & dim against card (#ffffff) and stage (#f4f4f6)
        light = style._TOKENS["light"]
        self.assertGreaterEqual(_contrast_ratio(light["sf_faint"], light["sf_card"]), 4.5)
        self.assertGreaterEqual(_contrast_ratio(light["sf_faint"], light["sf_stage"]), 4.5)
        self.assertGreaterEqual(_contrast_ratio(light["sf_dim"], light["sf_sidebar"]), 4.5)

    def test_battery_state_and_tray_icon_dir(self):
        dev = SimpleNamespace(
            online=True,
            battery_info=SimpleNamespace(level=80, voltage=None, charging=lambda: False),
        )
        text, pct, grade, charging, _icon = window.battery_state(dev)
        self.assertEqual((text, pct, grade, charging), ("80%", 80, "good", False))
        self.assertEqual(tray._tray_icon_name(dev), "solaar-tray-full-symbolic")

        low_dev = SimpleNamespace(
            online=True,
            battery_info=SimpleNamespace(level=15, voltage=None, charging=lambda: False),
        )
        self.assertEqual(tray._tray_icon_name(low_dev), "solaar-tray-low-symbolic")
        self.assertTrue(os.path.isdir(tray._icon_dir()))

    def test_config_panel_placement_and_action_pane_helpers(self):
        self.assertEqual(config_panel._placement("hires-smooth-invert"), ("tuning", "Scroll wheel"))
        self.assertEqual(config_panel._placement("pointer_speed"), ("tuning", "Pointer"))
        self.assertEqual(config_panel._placement("change-host"), ("device", "Easy-Switch"))
        self.assertTrue(action_pane._is_scroll_action("Scroll left"))
        self.assertFalse(action_pane._is_scroll_action("Middle click"))

    def test_action_pane_caps_huge_persistent_choice_lists(self):
        from logitech_receiver import special_keys
        from logitech_receiver.common import NamedInt

        cid = 86
        remap_targets = [NamedInt(82, "Middle Button"), NamedInt(86, "Forward Button")]
        persist_targets = list(special_keys.KEYS_KEYS_MOUSE_HSCROLL)
        self.assertGreater(len(persist_targets), 1000)

        dev = SimpleNamespace(
            online=True,
            settings=[
                SimpleNamespace(name="reprogrammable-keys", choices={NamedInt(cid, "Forward Button"): remap_targets}, _value={cid: cid}),
                SimpleNamespace(name="persistent-remappable-keys", choices={NamedInt(cid, "Forward Button"): persist_targets}, _value={cid: cid}),
            ],
        )
        pane = action_pane.ActionPane(lambda s: s, lambda *a: None, lambda *a: None, lambda *a: None)
        spot = device_assets.Hotspot(cid=cid, name="Forward", x=0.5, y=0.5, side=-1)
        pane.open_for(dev, spot, keyboard=False)
        # Must NOT eagerly build 1,879 buttons in _body
        self.assertLess(len(pane._body.get_children()), 20)
        self.assertIsNotNone(pane._persist_box)
        self.assertFalse(pane._persist_box.get_visible())
        # Searching lazily populates capped matches
        pane._query = "copy"
        pane._apply_filter()
        self.assertLessEqual(len(pane._persist_box.get_children()), action_pane._MAX_SEARCH_PERSIST + 1)


class TestOSD(unittest.TestCase):
    def test_backlight_osd_scales_against_device_range(self):
        dev = SimpleNamespace(settings=[SimpleNamespace(name="backlight_level", range=(0, 7))])
        with mock.patch.object(osd, "show", return_value=True) as mocked:
            osd.show_backlight(dev, 0)
            mocked.assert_called_with("keyboard-brightness-symbolic", "Off", level=0.0, active=False)
            osd.show_backlight(dev, 7)
            mocked.assert_called_with("keyboard-brightness-symbolic", "Level 7", level=1.0, active=True)
            osd.show_backlight(dev, 4)
            args, kwargs = mocked.call_args
            self.assertEqual(args, ("keyboard-brightness-symbolic", "Level 4"))
            self.assertAlmostEqual(kwargs["level"], 4 / 7, places=4)
            self.assertTrue(kwargs["active"])

    def test_backlight_on_setting_changed_is_oneshot_and_filters_auto_als(self):
        from gi.repository import GLib

        setting_cls = SimpleNamespace(name="backlight_level")
        dev = SimpleNamespace(settings=[SimpleNamespace(name="backlight_level", range=(0, 7))])

        # Automatic ALS / proximity / low-battery status codes must NOT pop up the OSD
        for auto_status in (0x01, 0x02, 0x03):
            dev._last_backlight_info = (8, 3, auto_status)
            with mock.patch.object(osd.GLib, "idle_add") as idle_mock:
                osd.on_setting_changed(dev, setting_cls, [3])
                idle_mock.assert_not_called()

        # Manual F4/F5 key press (0x04), user off (0x00), software (0x05), or missing status MUST show once
        for manual_status in (0x00, 0x04, 0x05, None):
            dev._last_backlight_info = (8, 5, manual_status) if manual_status is not None else None
            scheduled = []
            with mock.patch.object(osd.GLib, "idle_add", side_effect=lambda fn, *a: scheduled.append((fn, a))):
                osd.on_setting_changed(dev, setting_cls, [5])
            self.assertEqual(len(scheduled), 1)
            fn, args = scheduled[0]
            with mock.patch.object(osd, "show", return_value=True) as show_mock:
                ret = fn(*args)
                show_mock.assert_called_once()
                # CRITICAL: GLib.idle_add callback MUST return False (GLib.SOURCE_REMOVE) so it never loops
                self.assertFalse(ret)
                self.assertEqual(ret, GLib.SOURCE_REMOVE)

    def test_capslock_read_and_poll_transitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            led = os.path.join(tmp, "brightness")
            with open(led, "w") as f:
                f.write("0\n")
            self.assertFalse(osd._read_capslock([led]))

            orig_paths, orig_last = osd._led_paths, osd._last_caps
            try:
                osd._led_paths = [led]
                osd._last_caps = False
                with mock.patch.object(osd, "show_capslock") as mocked:
                    osd._poll_capslock()
                    mocked.assert_not_called()
                    with open(led, "w") as f:
                        f.write("1\n")
                    osd._poll_capslock()
                    mocked.assert_called_once_with(True)
                    with open(led, "w") as f:
                        f.write("0\n")
                    osd._poll_capslock()
                    mocked.assert_called_with(False)
            finally:
                osd._led_paths, osd._last_caps = orig_paths, orig_last


class TestGestureReliability(unittest.TestCase):
    def test_gesture_deadzone_ignores_small_click_nudges(self):
        from logitech_receiver import settings_templates

        g = settings_templates.MouseGesturesXY.__new__(settings_templates.MouseGesturesXY)
        g.initialize_data()
        g.data = [208]
        # Side thumb-button push nudge (~7mm: dx=4.0, dy=2.0 -> hypot=4.47 < 5.5) stays a clean click
        g.dx, g.dy = 4.0, 2.0
        g.push_mouse_event()
        self.assertEqual(g.data, [208])

        # Intentional downward swipe (dy=12.0) pushes a movement event
        g.dx, g.dy = 1.0, 12.0
        g.push_mouse_event()
        self.assertEqual(g.data, [208, 0, 1, 12])

    def test_quick_click_wobble_stays_click_on_release(self):
        from logitech_receiver import diversion
        from logitech_receiver import settings_templates

        g = settings_templates.MouseGesturesXY.__new__(settings_templates.MouseGesturesXY)
        g.device = SimpleNamespace()
        g.fsmState = settings_templates.State.IDLE
        g.press_action(SimpleNamespace(key=208))
        # Rapid click (<200ms) with ~1.2cm wobble (dx=6.5, dy=2.5 -> hypot=6.96 < 9.0)
        g.dx, g.dy = 6.5, 2.5
        with mock.patch.object(diversion, "process_notification") as mocked:
            g.release_action()
            self.assertEqual(g.data, [208])
            mocked.assert_called_once()

    def test_solo_super_click_prefers_gnome_overview_toggle(self):
        from logitech_receiver import diversion

        kp = diversion.KeyPress(["Super_L", "click"])
        with mock.patch.object(diversion, "_toggle_gnome_overview", return_value=True) as toggled:
            with mock.patch.object(diversion, "simulate_key") as sim:
                kp.evaluate(None, None, None, None)
                toggled.assert_called_once()
                sim.assert_not_called()

    def test_xy_direction_forgiving_cardinal_cone(self):
        from logitech_receiver import diversion

        # Slightly angled downward swipe (~30° off vertical) still resolves cleanly to Mouse Down
        self.assertEqual(diversion.xy_direction(5, 9), "Mouse Down")
        self.assertEqual(diversion.xy_direction(-5, 9), "Mouse Down")
        # Intentional 45° diagonal still resolves to diagonal
        self.assertEqual(diversion.xy_direction(10, 10), "Mouse Down-right")


if __name__ == "__main__":
    unittest.main()
