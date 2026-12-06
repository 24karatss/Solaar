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

"""Device pictures and button positions, fetched at runtime from the OpenLogi asset catalog.

Nothing here is shipped with Solaar: files are downloaded the first time a device is seen and kept
in the user's cache directory. Without a network connection the window falls back to icons.
"""

import hashlib
import json
import logging
import os
import threading
import time
import urllib.request

from dataclasses import dataclass
from dataclasses import field

from gi.repository import GLib

from solaar.i18n import _

logger = logging.getLogger(__name__)

CATALOG = "https://assets.openlogi.org"
_INDEX_MAX_AGE = 7 * 24 * 3600
_USER_AGENT = "Solaar (visual fork; +https://github.com/pwr-Solaar/Solaar)"

_lock = threading.Lock()
_index_lock = threading.Lock()
_index = None
_results = {}  # hardware key -> DeviceAssets or None
_pending = {}  # hardware key -> [callbacks]


def _removeprefix(text, prefix):
    return text[len(prefix) :] if text.startswith(prefix) else text


@dataclass
class Hotspot:
    cid: int  # HID++ control ID, matches Solaar's reprogrammable key IDs
    name: str  # e.g. "Middle button" or "F4"
    x: float  # position on the image, 0..1
    y: float
    side: int  # -1 label to the left, 1 to the right, 0 unspecified
    function: str = ""  # what the key does out of the box, e.g. "Backlight down"


@dataclass
class DeviceAssets:
    slug: str
    kind: str  # MOUSE, KEYBOARD, ...
    images: dict = field(default_factory=dict)  # resource key -> local file path
    hotspots: dict = field(default_factory=dict)  # resource key -> [Hotspot]
    panels: dict = field(default_factory=dict)  # resource key -> [(settings group title, x, y)]

    def image(self, *keys):
        for key in keys:
            if key in self.images:
                return key, self.images[key]
        return None, None


def cache_dir():
    return os.path.join(GLib.get_user_cache_dir(), "solaar", "device-assets")


def _fetch(path, dest, sha256=None, force=False):
    if not force and os.path.exists(dest) and (sha256 is None or _sha256(dest) == sha256):
        return dest
    url = f"{CATALOG}/{path}"
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        data = response.read()
    if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"checksum mismatch for {url}")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = f"{dest}.{threading.get_ident()}.part"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    return dest


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _load_index():
    global _index
    with _index_lock:
        if _index is not None:
            return _index
        dest = os.path.join(cache_dir(), "index.json")
        fresh = os.path.exists(dest) and time.time() - os.path.getmtime(dest) < _INDEX_MAX_AGE
        if not fresh:
            try:
                _fetch("index.json", dest, force=True)
            except Exception as e:
                if not os.path.exists(dest):
                    raise
                logger.info("device catalog: using cached index (%s)", e)
        with open(dest) as f:
            _index = json.load(f).get("devices", {})
        return _index


def _device_ids(device):
    """4-digit product ids by which the catalog may know this device."""
    ids = set()
    for value in (getattr(device, "product_id", None), getattr(device, "wpid", None)):
        if value:
            ids.add(str(value).lower()[-4:])
    try:
        model_id = device.modelId
    except Exception:
        model_id = None
    if model_id:
        model_id = str(model_id).lower()
        for i in range(0, len(model_id) - 3, 4):
            chunk = model_id[i : i + 4]
            if chunk != "0000":
                ids.add(chunk)
    return ids


def _find_entry(index, device):
    ids = _device_ids(device)
    for slug, entry in index.items():
        for model_id in entry.get("modelIds", [entry.get("modelId", "")]):
            if model_id and model_id.split("_")[0].lower()[-4:] in ids:
                return slug, entry
    return None, None


_FUNCTION_NAMES = {
    "backlight down": "Backlight −",
    "backlight up": "Backlight +",
    "volume down": "Volume −",
    "volume up": "Volume +",
    "screen capture": "Screenshot",
    "play pause": "Play / pause",
    "mute unmute audio": "Mic mute",
}

_ROOT_NAMES = {
    "THUMB_BUTTON": "Thumb button",
    "TILT_LEFT_BUTTON": "Wheel tilt left",
    "TILT_RIGHT_BUTTON": "Wheel tilt right",
    "FORWARD_BUTTON": "Forward",
    "BACK_BUTTON": "Back",
}


def _slot_name(assignment):
    root = assignment.get("rootName") or ""
    if root in _ROOT_NAMES:
        return _(_ROOT_NAMES[root])
    if root.endswith("_KEY") and root[:-4] and (root[0] == "F" or root[:-4] in ("INS", "DEL")):
        return root[:-4].capitalize() if root[0] != "F" else root[:-4]
    name = _removeprefix(assignment.get("slotName", ""), "SLOT_NAME_").replace("_", " ").lower()
    return name[:1].upper() + name[1:]


def _parse_hotspots(image):
    spots = []
    for a in image.get("assignments", []):
        slot = a.get("slotId", "")
        _head, sep, tail = slot.rpartition("_c")
        if not sep or not tail.isdigit():
            continue  # not a button (gesture directions, settings panels)
        marker = a.get("marker", {})
        label = a.get("label", {})
        side = label.get("x", 0)  # labels above or below (x == 0) are placed by position
        function = _removeprefix(a.get("slotName", ""), "SLOT_NAME_").replace("_", " ").lower()
        function = _(_FUNCTION_NAMES[function]) if function in _FUNCTION_NAMES else function[:1].upper() + function[1:]
        x, y = marker.get("x", 0) / 100, marker.get("y", 0) / 100
        spots.append(Hotspot(int(tail), _slot_name(a), x, y, int(side), function))
    return spots


def _load_json(base, folder, name, files):
    path = _fetch(base + name, os.path.join(folder, name), files.get(name, {}).get("sha256"))
    with open(path) as f:
        return json.load(f)


def _resolve(device):
    index = _load_index()
    slug, entry = _find_entry(index, device)
    if not slug:
        return None
    files = {f["name"]: f for f in entry.get("files", [])}
    base = entry.get("asset_path", f"v1/devices/{slug}/")
    folder = os.path.join(cache_dir(), slug)
    manifest = _load_json(base, folder, "manifest.json", files)
    metadata = _load_json(base, folder, "metadata.json", files)

    # base model only: colour variants (modelId "..._extN") need the extended model id, which isn't known here
    resources = {}
    for d in manifest.get("devices", []) or [manifest]:
        if "_ext" in d.get("modelId", ""):
            continue
        for r in d.get("resources", []):
            resources.setdefault(r["key"], r["src"])

    assets = DeviceAssets(slug=slug, kind=entry.get("type", ""))
    wanted = ("device_image", "device_buttons_image", "device_keys_image", "device_point_scroll_image")
    for key in wanted:
        src = resources.get(key)
        if src and src.endswith(".png"):
            local_path = _fetch(base + src, os.path.join(folder, src), files.get(src, {}).get("sha256"))
            assets.images[key] = local_path
            try:
                from . import device_stage

                device_stage.preload_pixbuf(local_path)
            except Exception:
                pass
    for image in metadata.get("images", []):
        if image.get("key") in assets.images:
            assets.hotspots[image["key"]] = _parse_hotspots(image)
            assets.panels[image["key"]] = _parse_panels(image)
    return assets


# settings panels the catalog points at, by the end of their slot id, and the group that holds them here
_PANELS = {
    "_mouse_settings": "Pointer",
    "_mouse_scroll_wheel_settings": "Scroll wheel",
    "_thumb_wheel_settings": "Thumb wheel",
    "_backlighting_settings": "Backlight",
}


def _parse_panels(image):
    panels = []
    for a in image.get("assignments", []):
        slot = a.get("slotId", "")
        for suffix, title in _PANELS.items():
            if slot.endswith(suffix):
                marker = a.get("marker", {})
                panels.append((title, marker.get("x", 0) / 100, marker.get("y", 0) / 100))
    return panels


def _key(device):
    # Stable hardware identity without triggering HID++ round trips on the main loop.
    # Avoids id(device) reuse bugs when devices disconnect and new ones are allocated.
    ids = []
    for attr in ("product_id", "wpid"):
        val = getattr(device, attr, None)
        if val:
            ids.append(str(val).lower()[-4:])
    # Only read _modelId if already cached on the device object to avoid blocking I/O.
    cached_model = getattr(device, "_modelId", None)
    if cached_model:
        ids.append(str(cached_model).lower())
    kind = str(getattr(device, "kind", "") or "")
    name = str(getattr(device, "codename", None) or getattr(device, "name", "") or "")
    if ids:
        return (tuple(ids), kind)
    return (name, kind, getattr(device, "number", None))


def lookup(device, callback):
    """Call callback(DeviceAssets or None) in the main loop. Downloads in a background thread."""
    key = _key(device)
    with _lock:
        if key in _results:
            GLib.idle_add(callback, _results[key])
            return
        if key in _pending:
            _pending[key].append(callback)
            return
        _pending[key] = [callback]

    def _work():
        try:
            result = _resolve(device)
        except Exception as e:
            logger.info("device catalog: no assets for %s (%s)", device.name, e)
            result = None
        with _lock:
            _results[key] = result
            callbacks = _pending.pop(key, [])
        for cb in callbacks:
            GLib.idle_add(cb, result)

    threading.Thread(target=_work, name="device-assets", daemon=True).start()


def cached(device):
    """(known, assets): known is False until the first lookup for this device has finished."""
    key = _key(device)
    return key in _results, _results.get(key)
