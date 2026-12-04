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

import gi

from . import style

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk  # NOQA: E402
from gi.repository import GdkPixbuf  # NOQA: E402
from gi.repository import Gtk  # NOQA: E402
from gi.repository import Pango  # NOQA: E402

_MARGIN = 28
_DESIGN_H = 686  # stage height in the Figma frames (950×686)
_BUTTONS_IMAGE = (309, 73, 333, 520)
_BUTTONS_CALLOUT_X = 72
_CALLOUT_SPACING = 10
_KEYS_IMAGE = (85, 196, 780, 348)
_KEYS_MARGIN = 22
_KEYS_ROWS = (30, 94)
_KEY_CALLOUT_WIDTH = 146


_pixbufs = {}  # path -> loaded picture; the renders are large, so each is read once
_scaled_cache = {}  # (path, width, height) -> scaled picture


def _load(path):
    if path not in _pixbufs:
        _pixbufs[path] = GdkPixbuf.Pixbuf.new_from_file(path)
    return _pixbufs[path]


def _scaled(path, pixbuf, width, height):
    key = (path, width, height)
    if key not in _scaled_cache:
        if len(_scaled_cache) > 24:
            _scaled_cache.clear()
        _scaled_cache[key] = pixbuf.scale_simple(max(1, width), max(1, height), GdkPixbuf.InterpType.HYPER)
    return _scaled_cache[key]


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
    def __init__(self, label, width):
        super().__init__()
        self.get_style_context().add_class("sf-callout")
        self.set_size_request(width, -1)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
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

    def set_value(self, value, fixed=False):
        self._value.set_text(value)
        self._chevron.set_visible(not fixed)
        self.set_sensitive(not fixed)
        ctx = self.get_style_context()
        (ctx.add_class if fixed else ctx.remove_class)("fixed")

    def set_selected(self, selected):
        ctx = self.get_style_context()
        (ctx.add_class if selected else ctx.remove_class)("selected")


class DeviceStage(Gtk.Overlay):
    """Shows a device picture. With hotspots, adds callouts that call on_click(cid, callout)."""

    def __init__(self, callout_width=168):
        super().__init__()
        self.get_style_context().add_class("sf-stage")
        self._area = Gtk.DrawingArea()
        self._area.connect("draw", self._draw)
        self.add(self._area)
        self.connect("get-child-position", self._child_position)
        self._pixbuf = None
        self._path = None
        self._scaled = None
        self._spots = []
        self._callouts = {}
        self._layout = None
        self._layout_size = None
        self._callout_width = callout_width
        self._frame = None
        self._on_click = None
        self.hint = None
        style.on_change(self._area.queue_draw)

    def set_picture(self, path, hotspots=(), on_click=None, frame=None):
        """frame: (x, y, width, height) of the picture in the design's 950×686 stage, for pages
        where other widgets sit beside it; x of None centres it. Without one the picture is placed
        as on the Buttons and Keys frames."""
        for callout in self._callouts.values():
            callout.destroy()
        self._callouts = {}
        self._path = path
        self._pixbuf = _load(path) if path else None
        self._scaled = None
        self._spots = []  # stays empty until every callout exists, as adding one runs the layout
        self._on_click = on_click
        self._frame = frame
        self._layout = None
        landscape = self._pixbuf is not None and self._pixbuf.get_width() > 1.4 * self._pixbuf.get_height()
        width = _KEY_CALLOUT_WIDTH if landscape else self._callout_width
        callouts = {}
        for spot in hotspots:
            callout = Callout(spot.name, width)
            callout.connect("clicked", self._clicked, spot.cid)
            callouts[spot.cid] = callout
        self._callouts = callouts
        self._spots = list(hotspots)
        for callout in callouts.values():
            self.add_overlay(callout)
        self._layout = None
        self.queue_resize()
        self._area.queue_draw()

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
        return self._pixbuf is not None

    def _clicked(self, button, cid):
        if self._on_click:
            self._on_click(cid, button)

    # layout

    def _compute(self, width, height):
        if self._layout_size == (width, height) and self._layout is not None:
            return self._layout
        self._layout_size = (width, height)
        layout = {"image": None, "callouts": {}, "lines": [], "spots": []}
        self._layout = layout
        if self._pixbuf is None:
            return layout
        pw, ph = self._pixbuf.get_width(), self._pixbuf.get_height()
        landscape = pw > 1.4 * ph
        heights = {cid: c.get_preferred_height()[1] for cid, c in self._callouts.items()}
        # the design is drawn on a 950×686 stage: keep its sizes, centre any extra height
        dy = (height - _DESIGN_H) / 2

        if self._frame is not None:
            fx, fy, fw, fh = self._frame
            scale = min(fw / pw, fh / ph, max(0.05, (height - 16) / ph))
            iw, ih = pw * scale, ph * scale
            ix = (width - iw) / 2 if fx is None else fx + (fw - iw) / 2
            iy = max(8, fy + dy + (fh - ih) / 2)
        elif landscape:
            # Keys frame: picture 780 wide at y=196, callouts in two rows at y=30 and y=94
            iw = min(_KEYS_IMAGE[2], width - 2 * _KEYS_MARGIN)
            ih = iw * ph / pw
            ix, iy = (width - iw) / 2, _KEYS_IMAGE[1]
        else:
            # Buttons frame: picture 520 high at y=73, centred
            ih = min(_BUTTONS_IMAGE[3], height - 2 * _MARGIN)
            iw = ih * pw / ph
            ix, iy = (width - iw) / 2, max(_MARGIN, _BUTTONS_IMAGE[1] + dy)
        layout["image"] = (ix, iy, iw, ih)

        spots = [(s, ix + s.x * iw, iy + s.y * ih) for s in self._spots]
        layout["spots"] = [(hx, hy) for _s, hx, hy in spots]
        if not spots:
            return layout

        if landscape:
            spots.sort(key=lambda t: t[1])
            cw = _KEY_CALLOUT_WIDTH
            n = len(spots)
            step = (width - 2 * _KEYS_MARGIN - cw) / max(1, n - 1)
            elbow_y = iy - 24
            for i, (spot, hx, hy) in enumerate(spots):
                cx = _KEYS_MARGIN + cw / 2 + i * step if n > 1 else width / 2
                y = _KEYS_ROWS[i % 2]
                layout["callouts"][spot.cid] = (cx - cw / 2, y, cw, heights[spot.cid])
                layout["lines"].append(((cx, y + heights[spot.cid]), (cx, elbow_y), (hx, hy)))
            return layout

        cw = self._callout_width
        for side in (-1, 1):
            group = [t for t in spots if (t[0].side or (-1 if t[0].x < 0.5 else 1)) == side]
            group.sort(key=lambda t: t[2])
            ys = _spread([hy - heights[t[0].cid] / 2 for t, hy in ((t, t[2]) for t in group)],
                         [heights[t[0].cid] for t in group], _CALLOUT_SPACING, _MARGIN, height - _MARGIN)
            x = _BUTTONS_CALLOUT_X if side < 0 else width - _BUTTONS_CALLOUT_X - cw
            x = min(x, ix - 40 - cw) if side < 0 else max(x, ix + iw + 40)
            for (spot, hx, hy), y in zip(group, ys):
                layout["callouts"][spot.cid] = (x, y, cw, heights[spot.cid])
                ay = y + heights[spot.cid] / 2
                ax = x + cw if side < 0 else x
                ex = ax + 40 if side < 0 else ax - 40
                layout["lines"].append(((ax, ay), (ex, ay), (hx, hy)))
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

    # drawing

    def _draw(self, area, cr):
        width, height = area.get_allocated_width(), area.get_allocated_height()
        layout = self._compute(width, height)
        if layout["image"] is None:
            return False
        ix, iy, iw, ih = layout["image"]

        scale_factor = area.get_scale_factor()
        target = (int(iw * scale_factor), int(ih * scale_factor))
        if self._scaled is None or (self._scaled.get_width(), self._scaled.get_height()) != target:
            self._scaled = _scaled(self._path, self._pixbuf, target[0], target[1])
        cr.save()
        cr.translate(ix, iy)
        cr.scale(1 / scale_factor, 1 / scale_factor)
        Gdk.cairo_set_source_pixbuf(cr, self._scaled, 0, 0)
        cr.paint()
        cr.restore()

        line = style.color("line")
        cr.set_source_rgba(line.red, line.green, line.blue, 1)
        cr.set_line_width(1)
        for (ax, ay), (ex, ey), (hx, hy) in layout["lines"]:
            cr.move_to(round(ax) + 0.5, round(ay) + 0.5)
            cr.line_to(round(ex) + 0.5, round(ey) + 0.5)
            cr.line_to(hx, hy)
            cr.stroke()

        accent = style.color("accent_bg")
        for hx, hy in layout.get("spots", []):
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.3)
            cr.arc(hx, hy, 7, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 1)
            cr.arc(hx, hy, 4, 0, 2 * math.pi)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 1)
            cr.set_line_width(1.5)
            cr.stroke()
        return False

    def do_size_allocate(self, allocation):
        self._layout = None
        Gtk.Overlay.do_size_allocate(self, allocation)
