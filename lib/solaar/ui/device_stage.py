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

"""A device picture with hotspots on its buttons, connected by lines to callouts on either side."""

import math
import threading

import cairo
import gi

from . import style

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk  # NOQA: E402
from gi.repository import GdkPixbuf  # NOQA: E402
from gi.repository import GLib  # NOQA: E402
from gi.repository import Gtk  # NOQA: E402
from gi.repository import Pango  # NOQA: E402

_MARGIN = 24
_DESIGN_H = 686  # stage height in the Figma frames (950×686)
_BUTTONS_IMAGE = (309, 73, 333, 520)
_BUTTONS_CALLOUT_X = 72
_CALLOUT_SPACING = 10
_KEYS_IMAGE = (85, 196, 780, 348)
_KEYS_MARGIN = 22
_KEYS_ROWS = (28, 92)
_KEY_CALLOUT_WIDTH = 146
_KEY_CALLOUT_GAP = 6
_MAX_SOURCE_DIM = 1100  # pre-scaled working cap so Cairo paints in ~1ms with zero UI stalls

# path -> (cairo.ImageSurface, width, height)
_surfaces = {}
# path -> pre-decoded GdkPixbuf (populated off the main thread by device_assets)
_preloaded = {}
# (path, target_w, target_h) -> pre-rendered 1:1 cairo.ImageSurface (populated after resize settles)
_settled_cache = {}


def preload_pixbuf(path):
    """Thread-safe PNG decode at capped resolution so the first paint on the UI thread is instant."""
    if not path or path in _surfaces or path in _preloaded:
        return
    try:
        _preloaded[path] = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, _MAX_SOURCE_DIM, _MAX_SOURCE_DIM, True)
    except Exception:
        pass


def _load(path):
    """Load and pre-decode a device PNG once into a Cairo ImageSurface."""
    entry = _surfaces.get(path)
    if entry is not None:
        return entry
    pixbuf = _preloaded.pop(path, None)
    if pixbuf is None:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, _MAX_SOURCE_DIM, _MAX_SOURCE_DIM, True)
    surf = Gdk.cairo_surface_create_from_pixbuf(pixbuf, 1, None)
    entry = (surf, pixbuf.get_width(), pixbuf.get_height())
    if len(_surfaces) > 16:
        _surfaces.clear()
    _surfaces[path] = entry
    return entry


_settled_lock = threading.Lock()


def _settled_surface(path, src_surf, src_w, src_h, target_w, target_h):
    """Build and cache a 1:1 pre-filtered Cairo surface (safe to call off the main thread)."""
    key = (path, target_w, target_h)
    with _settled_lock:
        surf = _settled_cache.get(key)
        if surf is not None:
            return surf
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, target_w), max(1, target_h))
    cr = cairo.Context(out)
    cr.scale(target_w / max(1, src_w), target_h / max(1, src_h))
    cr.set_source_surface(src_surf, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_GOOD)
    cr.paint()
    with _settled_lock:
        if len(_settled_cache) > 16:
            _settled_cache.clear()
        _settled_cache[key] = out
    return out


def _spread(ideal, sizes, gap, low, high):
    """Place boxes (ideal tops, heights) without overlap, each cluster centred on its ideal spot."""
    clusters = []  # [first index, last index, top]
    for i, top in enumerate(ideal):
        clusters.append([i, i, top])
        while len(clusters) > 1:
            a, b = clusters[-2], clusters[-1]
            end_a = a[2] + sum(sizes[a[0] : a[1] + 1]) + gap * (a[1] - a[0])
            if end_a + gap <= b[2]:
                break
            first, last = a[0], b[1]
            span = sum(sizes[first : last + 1]) + gap * (last - first)
            centres = sum(ideal[j] + sizes[j] / 2 for j in range(first, last + 1)) / (last - first + 1)
            clusters[-2:] = [[first, last, centres - span / 2]]
    tops = []
    for first, last, top in clusters:
        span = sum(sizes[first : last + 1]) + gap * (last - first)
        top = max(low, min(top, high - span))
        for j in range(first, last + 1):
            tops.append(top)
            top += sizes[j] + gap
    return tops


class Callout(Gtk.Button):
    def __init__(self, label, _width=0):
        super().__init__()
        self.get_style_context().add_class("sf-callout")
        self.set_size_request(0, -1)
        self._fixed = False
        self._compact = False
        self._cached_height = None
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self._label = Gtk.Label(label=label, xalign=0)
        self._label.get_style_context().add_class("sf-callout-label")
        self._label.set_ellipsize(Pango.EllipsizeMode.END)
        self._value = Gtk.Label(label="…", xalign=0)
        self._value.get_style_context().add_class("sf-callout-value")
        self._value.set_ellipsize(Pango.EllipsizeMode.END)
        text.pack_start(self._label, False, False, 0)
        text.pack_start(self._value, False, False, 0)
        box.pack_start(text, True, True, 0)
        self._chevron = Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.MENU)
        self._chevron.set_pixel_size(12)
        box.pack_end(self._chevron, False, False, 0)
        self.add(box)
        self.show_all()

    def cached_height(self):
        if self._cached_height is None:
            self._cached_height = max(46, self.get_preferred_height()[1])
        return self._cached_height

    def set_label_text(self, text):
        if self._label.get_text() != text:
            self._label.set_text(text)

    def set_value(self, value, fixed=False):
        if self._value.get_text() != value:
            self._value.set_text(value)
        if self._fixed != fixed:
            self._fixed = fixed
            self._chevron.set_visible(not fixed and not self._compact)
            self.set_sensitive(not fixed)
            ctx = self.get_style_context()
            (ctx.add_class if fixed else ctx.remove_class)("fixed")

    def set_compact(self, compact):
        if self._compact == compact:
            return
        self._compact = compact
        self._cached_height = None
        self._chevron.set_visible(not self._fixed and not compact)
        ctx = self.get_style_context()
        (ctx.add_class if compact else ctx.remove_class)("compact")

    def set_selected(self, selected):
        ctx = self.get_style_context()
        (ctx.add_class if selected else ctx.remove_class)("selected")


class DeviceStage(Gtk.Overlay):
    """Shows a device picture. With hotspots, adds callouts that call on_click(cid, callout)."""

    def __init__(self, callout_width=168):
        super().__init__()
        self.get_style_context().add_class("sf-stage")
        self._area = Gtk.DrawingArea()
        self._area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self._area.connect("draw", self._draw)
        self._area.connect("button-press-event", self._background_clicked)
        self.add(self._area)
        self.connect("get-child-position", self._child_position)
        self._surface = None
        self._src_size = (0, 0)
        self._path = None
        self._settled = None
        self._settled_size = None
        self._settle_timer = None
        self._spots = []
        self._callouts = {}
        self._layout = None
        self._layout_size = None
        self._callout_width = callout_width
        self._frame = None
        self._on_click = None
        self._on_background_click = None
        self._selected_cid = None
        self.hint = None
        self._style_cb = self._area.queue_draw
        style.on_change(self._style_cb)
        self.connect("destroy", self._on_destroy)

    def _on_destroy(self, *_args):
        style.off_change(self._style_cb)
        if self._settle_timer is not None:
            GLib.source_remove(self._settle_timer)
            self._settle_timer = None

    def set_picture(self, path, hotspots=(), on_click=None, frame=None, on_background_click=None):
        """frame: (x, y, width, height) of the picture in the design's 950×686 stage, for pages
        where other widgets sit beside it; x of None centres it. Without one the picture is placed
        as on the Buttons and Keys frames."""
        for callout in self._callouts.values():
            callout.destroy()
        self._callouts = {}
        self._path = path
        if path:
            surf, sw, sh = _load(path)
            self._surface = surf
            self._src_size = (sw, sh)
        else:
            self._surface = None
            self._src_size = (0, 0)
        self._settled = None
        self._settled_size = None
        self._spots = []  # stays empty until every callout exists, as adding one runs the layout
        self._on_click = on_click
        self._on_background_click = on_background_click
        self._selected_cid = None
        self._frame = frame
        self._layout = None
        callouts = {}
        for spot in hotspots:
            callout = Callout(spot.name)
            callout.connect("clicked", self._clicked, spot.cid)
            callouts[spot.cid] = callout
        self._callouts = callouts
        self._spots = list(hotspots)
        for callout in callouts.values():
            self.add_overlay(callout)
        self._layout = None
        self.queue_resize()
        self._area.queue_draw()

    def set_selected(self, cid):
        """Highlight a callout and its leader line in accent blue (or None to clear)."""
        if self._selected_cid == cid:
            return
        self._selected_cid = cid
        for spot_cid, callout in self._callouts.items():
            callout.set_selected(spot_cid == cid)
        self._area.queue_draw()

    def selected_cid(self):
        return self._selected_cid

    def image_point(self, x, y):
        """Widget coordinates of a point given as 0..1 on the picture, or None."""
        layout = self._compute(self.get_allocated_width(), self.get_allocated_height())
        if layout["image"] is None:
            return None
        ix, iy, iw, ih = layout["image"]
        return ix + x * iw, iy + y * ih

    def callout(self, cid):
        return self._callouts.get(cid)

    def has_picture(self):
        return self._surface is not None

    def _clicked(self, button, cid):
        if self._on_click:
            self._on_click(cid, button)

    def _background_clicked(self, _area, _event):
        if self._on_background_click:
            self._on_background_click()
        return False

    # layout

    def _compute(self, width, height):
        if self._layout_size == (width, height) and self._layout is not None:
            return self._layout
        self._layout_size = (width, height)
        layout = {"image": None, "callouts": {}, "lines": [], "spots": []}
        self._layout = layout
        if self._surface is None or width <= 0 or height <= 0:
            return layout
        pw, ph = self._src_size
        landscape = pw > 1.4 * ph
        heights = {cid: c.cached_height() for cid, c in self._callouts.items()}
        dy = (height - _DESIGN_H) / 2

        if self._frame is not None:
            fx, fy, fw, fh = self._frame
            scale_x = min(1.0, width / 950.0)
            if fx is None:
                # Stacked layout (e.g. MX Keys Mini Backlight): vertically centre the whole
                # keyboard + card composition when the window is taller than the 686px design frame.
                eff_fw = fw * scale_x
                eff_fh = min(fh, max(120, height * 0.42))
                scale = min(eff_fw / pw, eff_fh / ph, max(0.05, (height - 24) / ph))
                iw, ih = pw * scale, ph * scale
                ix = (width - iw) / 2
                stack_dy = max(0.0, (height - _DESIGN_H) / 2)
                iy = max(16, stack_dy + fy * min(1.0, height / _DESIGN_H) + (eff_fh - ih) / 2)
            else:
                # Cap effective canvas width to 950px on wide/maximized screens so device and settings stay paired
                eff_w = min(950, width)
                origin_x = (width - eff_w) / 2
                pad = 24 if eff_w < 820 else 48
                col_reserve = min(420, max(388, int(eff_w * 0.52))) + pad + 20
                max_left_w = max(110, eff_w - col_reserve - 20)
                eff_fw = min(fw * min(1.0, eff_w / 950.0), max_left_w)
                eff_fh = fh * min(1.0, eff_fw / max(1.0, fw))
                scale = min(eff_fw / pw, eff_fh / ph, max(0.05, (height - 24) / ph))
                iw, ih = pw * scale, ph * scale
                ix = origin_x + max(16, (eff_w - col_reserve - iw) / 2)
                iy = max(12, (height - ih) / 2)
            layout["image"] = (ix, iy, iw, ih)
            return layout

        if landscape:
            # Cap effective canvas width to 950px on wide/maximized screens so callouts stay framed above the keyboard
            eff_w = min(950, width)
            origin_x = (width - eff_w) / 2
            margin = 12 if eff_w < 680 else (16 if eff_w < 780 else _KEYS_MARGIN)
            gap = 4 if eff_w < 680 else _KEY_CALLOUT_GAP
            n = len(self._spots)
            top_count = max(1, (n + 1) // 2)
            usable_w = max(200, eff_w - 2 * margin)
            max_cw = (usable_w - gap * max(0, top_count - 1)) / top_count
            cw = max(56, min(_KEY_CALLOUT_WIDTH, int(max_cw)))

            row_h = max(heights.values(), default=50)
            stack_dy = max(0, int((height - _DESIGN_H) / 2))
            row0_y = max(16, _KEYS_ROWS[0] + stack_dy)
            row1_y = row0_y + row_h + 10
            bottom_reserve = 112 + stack_dy
            top_img_y = row1_y + row_h + 36
            avail_h = max(130, height - top_img_y - bottom_reserve)
            avail_w = min(_KEYS_IMAGE[2], max(200, eff_w - 2 * margin))
            scale = min(avail_w / pw, avail_h / ph)
            iw, ih = pw * scale, ph * scale
            ix = (width - iw) / 2
            iy = top_img_y + max(0, (avail_h - ih) / 2)
            layout["image"] = (ix, iy, iw, ih)

            spots = [(s, ix + s.x * iw, iy + s.y * ih) for s in self._spots]
            layout["spots"] = [(s.cid, hx, hy) for s, hx, hy in spots]
            if not spots:
                return layout

            spots.sort(key=lambda t: t[1])
            elbow_y = iy - 22
            if n > 1:
                step = (usable_w - cw) / (n - 1)
                if 2 * step < cw + gap:
                    cw = max(48, int(2 * step - gap))
                    step = (usable_w - cw) / (n - 1)
            else:
                step = 0
            for i, (spot, hx, hy) in enumerate(spots):
                cx = origin_x + margin + cw / 2 + i * step if n > 1 else width / 2
                y = row0_y if i % 2 == 0 else row1_y
                ch = heights[spot.cid]
                layout["callouts"][spot.cid] = (cx - cw / 2, y, cw, ch)
                layout["lines"].append((spot.cid, (cx, y + ch), (cx, elbow_y), (hx, hy)))
            return layout

        # Portrait / mouse Buttons frame: cap effective canvas width to 950px so callouts stay close to the mouse
        eff_w = min(950, width)
        origin_x = (width - eff_w) / 2
        cw = max(112, min(self._callout_width, int((eff_w - 200) / 2.2))) if eff_w < 780 else self._callout_width
        side_margin = max(12, min(_BUTTONS_CALLOUT_X, int((eff_w - 2 * cw - 260) / 2)))
        side_gap = 16 if eff_w < 780 else 36
        avail_w = max(120, min(_BUTTONS_IMAGE[2], eff_w - 2 * (side_margin + cw + side_gap)))
        avail_h = max(160, min(_BUTTONS_IMAGE[3], height - 2 * _MARGIN - 42))
        scale = min(avail_w / pw, avail_h / ph)
        iw, ih = pw * scale, ph * scale
        ix = (width - iw) / 2
        iy = max(_MARGIN, (height - ih - 28) / 2)
        layout["image"] = (ix, iy, iw, ih)

        spots = [(s, ix + s.x * iw, iy + s.y * ih) for s in self._spots]
        layout["spots"] = [(s.cid, hx, hy) for s, hx, hy in spots]
        if not spots:
            return layout

        for side in (-1, 1):
            group = [t for t in spots if (t[0].side or (-1 if t[0].x < 0.5 else 1)) == side]
            group.sort(key=lambda t: t[2])
            ys = _spread(
                [hy - heights[t[0].cid] / 2 for t, hy in ((t, t[2]) for t in group)],
                [heights[t[0].cid] for t in group],
                _CALLOUT_SPACING,
                _MARGIN,
                max(_MARGIN + 60, height - _MARGIN - 42),
            )
            x = origin_x + side_margin if side < 0 else origin_x + eff_w - side_margin - cw
            x = min(x, ix - side_gap - cw) if side < 0 else max(x, ix + iw + side_gap)
            x = max(8, min(x, width - cw - 8))
            for (spot, hx, hy), y in zip(group, ys):
                ch = heights[spot.cid]
                layout["callouts"][spot.cid] = (x, y, cw, ch)
                ay = y + ch / 2
                ax = x + cw if side < 0 else x
                elbow_len = max(10, min(36, abs(hx - ax) * 0.35))
                ex = ax + elbow_len if side < 0 else ax - elbow_len
                layout["lines"].append((spot.cid, (ax, ay), (ex, ay), (hx, hy)))
        return layout

    def _child_position(self, _overlay, widget, rect):
        alloc = self.get_allocation()
        layout = self._compute(alloc.width, alloc.height)
        for cid, callout in self._callouts.items():
            if callout is widget and cid in layout["callouts"]:
                x, y, w, h = layout["callouts"][cid]
                rect.x, rect.y, rect.width, rect.height = int(x), int(y), int(w), int(h)
                return True
        return False

    def _schedule_settle(self, target_w, target_h):
        if self._settle_timer is not None:
            GLib.source_remove(self._settle_timer)

        def _do_settle():
            self._settle_timer = None
            path, surf, (sw, sh) = self._path, self._surface, self._src_size
            if surf is None or not path:
                return False

            def _worker():
                rendered = _settled_surface(path, surf, sw, sh, target_w, target_h)

                def _apply():
                    if self._path == path and self._surface is surf:
                        self._settled = rendered
                        self._settled_size = (target_w, target_h)
                        self._area.queue_draw()
                    return False

                GLib.idle_add(_apply)

            threading.Thread(target=_worker, name="stage-settle", daemon=True).start()
            return False

        self._settle_timer = GLib.timeout_add(120, _do_settle)

    # drawing

    def _draw(self, area, cr):
        width, height = area.get_allocated_width(), area.get_allocated_height()
        layout = self._compute(width, height)
        if layout["image"] is None:
            return False
        ix, iy, iw, ih = layout["image"]

        scale_factor = area.get_scale_factor()
        target = (max(1, int(round(iw * scale_factor))), max(1, int(round(ih * scale_factor))))
        sw, sh = self._src_size

        cr.save()
        cr.translate(ix, iy)
        if self._settled is not None and self._settled_size == target:
            # 1:1 cached surface: sub-millisecond blit at resting quality
            cr.scale(1.0 / scale_factor, 1.0 / scale_factor)
            cr.set_source_surface(self._settled, 0, 0)
            cr.get_source().set_filter(cairo.FILTER_FAST)
            cr.paint()
        else:
            # Fast live bilinear paint during animations/resizes, then upgrade once settled
            cached = _settled_cache.get((self._path, target[0], target[1]))
            if cached is not None:
                self._settled = cached
                self._settled_size = target
                cr.scale(1.0 / scale_factor, 1.0 / scale_factor)
                cr.set_source_surface(cached, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_FAST)
                cr.paint()
            else:
                cr.scale(iw / max(1, sw), ih / max(1, sh))
                cr.set_source_surface(self._surface, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_BILINEAR)
                cr.paint()
                self._schedule_settle(target[0], target[1])
        cr.restore()

        line_color = style.color("line")
        accent = style.color("accent")
        accent_bg = style.color("accent_bg")

        selected_lines = []
        cr.set_source_rgba(line_color.red, line_color.green, line_color.blue, 1)
        cr.set_line_width(1)
        for cid, (ax, ay), (ex, ey), (hx, hy) in layout["lines"]:
            if cid == self._selected_cid:
                selected_lines.append(((ax, ay), (ex, ey), (hx, hy)))
                continue
            cr.move_to(round(ax) + 0.5, round(ay) + 0.5)
            cr.line_to(round(ex) + 0.5, round(ey) + 0.5)
            cr.line_to(hx, hy)
            cr.stroke()

        if selected_lines:
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 1)
            cr.set_line_width(1.5)
            for (ax, ay), (ex, ey), (hx, hy) in selected_lines:
                cr.move_to(round(ax) + 0.5, round(ay) + 0.5)
                cr.line_to(round(ex) + 0.5, round(ey) + 0.5)
                cr.line_to(hx, hy)
                cr.stroke()

        for cid, hx, hy in layout.get("spots", []):
            is_sel = cid == self._selected_cid
            halo_r = 9 if is_sel else 7
            halo_a = 0.45 if is_sel else 0.3
            cr.set_source_rgba(accent_bg.red, accent_bg.green, accent_bg.blue, halo_a)
            cr.arc(hx, hy, halo_r, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgba(accent_bg.red, accent_bg.green, accent_bg.blue, 1)
            cr.arc(hx, hy, 4.5 if is_sel else 4, 0, 2 * math.pi)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 1)
            cr.set_line_width(1.5)
            cr.stroke()
        return False

    def do_size_allocate(self, allocation):
        self._layout = None
        if self._surface is not None and self._callouts:
            pw, ph = self._src_size
            landscape = pw > 1.4 * ph
            if landscape:
                top_count = max(1, (len(self._spots) + 1) // 2)
                max_cw = (max(200, allocation.width - 32) - 4 * max(0, top_count - 1)) / top_count
                compact = max_cw < 126
            else:
                compact = allocation.width < 700
            for callout in self._callouts.values():
                callout.set_compact(compact)
        Gtk.Overlay.do_size_allocate(self, allocation)
