"""Sidebar thumbnails for the early-warning data layers (ews_layers.py).

    python manage.py ews_layer_thumbs              # all layers, about a minute
    python manage.py ews_layer_thumbs viirs_fires  # just one

Draws each layer from its own Earth Engine tiles over Pakistan (or a city,
for building footprints), on a dark background, and saves a 60x60 WebP in
frontend/src/assets/images/layer_thumbnails/ews_<key>.webp. Run it once after
adding a layer; the pictures are committed with the code.
"""
import io
import math
import os
from pathlib import Path

import numpy as np
import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from PIL import Image, ImageDraw, ImageFilter

from ncop_internal import ews_layers

OUT = Path(settings.BASE_DIR).parent / "frontend" / "src" / "assets" / "images" / "layer_thumbnails"
SIZE = 60
BG = (232, 236, 240, 255)                 # light, like the basemap behind the other thumbnails
# (west, south, east, north, zoom). Buildings only appear when zoomed in, so they use a part of Lahore.
VIEW = {"open_buildings": (74.30, 31.50, 74.36, 31.55, 15)}
# Fires are a few screen pixels wide and vanish when shrunk to 60 px; thicken them first (thumbnail only).
GROW = {"viirs_fires": 5, "ecmwf_cyclone": 7}
DEFAULT_VIEW = (*ews_layers.PAKISTAN, 5)


def _xy(lon, lat, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def outline_url():
    """Country borders drawn by Earth Engine, laid over every thumbnail."""
    ee = ews_layers._ee()
    fc = ee.FeatureCollection("USDOS/LSIB_SIMPLE/2017")
    return ews_layers._tile(fc.style(color="475569", fillColor="00000000", width=1), {})


def _merc_y(lat):
    return math.asinh(math.tan(math.radians(lat)))


# Layers whose thumbnail shows the whole frame (South & Southeast Asia) and its busiest day,
# because their subject (sea cyclones) is rarely over Pakistan itself.
WHOLE = {"ecmwf_cyclone"}


def from_frame(path, coords, border_img, grow=0, whole=False):
    """Thumbnail from a saved slider frame (web-mercator PNG over coords), cropped to Pakistan unless whole."""
    (w, n), (e, _), _, (_, s) = coords
    base = Image.open(path).convert("RGBA")
    if grow:
        base = base.filter(ImageFilter.MaxFilter(grow))
    canvas = Image.new("RGBA", base.size, BG)
    canvas.alpha_composite(base)
    canvas.alpha_composite(border_img.resize(base.size))
    pw, ps, pe, pn = ews_layers.PAKISTAN
    W, H = base.size
    fx = lambda lon: (lon - w) / (e - w) * W
    fy = lambda lat: (_merc_y(n) - _merc_y(lat)) / (_merc_y(n) - _merc_y(s)) * H
    crop = canvas if whole else canvas.crop((round(fx(pw)), round(fy(pn)), round(fx(pe)), round(fy(ps))))
    crop.thumbnail((SIZE, SIZE), Image.LANCZOS)
    out = Image.new("RGBA", (SIZE, SIZE), BG)
    out.alpha_composite(crop, ((SIZE - crop.width) // 2, (SIZE - crop.height) // 2))
    ImageDraw.Draw(out).rectangle([0, 0, SIZE - 1, SIZE - 1], outline=(71, 85, 105, 255))
    return out.convert("RGB")


def border_over(coords, width):
    """Country borders as one PNG over the same area and projection as a slider frame."""
    ee = ews_layers._ee()
    (w, n), (e, _), _, (_, s) = coords
    img = ee.FeatureCollection("USDOS/LSIB_SIMPLE/2017").style(color="475569", fillColor="00000000", width=1)
    url = img.getThumbURL({"region": ee.Geometry.Rectangle([w, s, e, n], None, False), "dimensions": width,
                           "crs": "EPSG:3857", "format": "png"})
    return Image.open(io.BytesIO(requests.get(url, timeout=120).content)).convert("RGBA")


def picture(urls, view, grow=0):
    w, s, e, n, z = view
    x0, y0 = _xy(w, n, z)
    x1, y1 = _xy(e, s, z)
    tiles = range(int(x0), int(x1) + 1), range(int(y0), int(y1) + 1)
    canvas = Image.new("RGBA", (256 * len(tiles[0]), 256 * len(tiles[1])), BG)
    for i, tx in enumerate(tiles[0]):
        for j, ty in enumerate(tiles[1]):
            for n, url in enumerate(urls):
                r = requests.get(url.format(z=z, x=tx, y=ty), timeout=60)
                if r.ok and r.content:
                    tile = Image.open(io.BytesIO(r.content)).convert("RGBA")
                    if grow and n == 0:
                        tile = tile.filter(ImageFilter.MaxFilter(grow))
                    canvas.alpha_composite(tile, (256 * i, 256 * j))
    box = [round((x0 - int(x0)) * 256), round((y0 - int(y0)) * 256),
           round((x1 - int(x0)) * 256), round((y1 - int(y0)) * 256)]
    crop = canvas.crop(box)
    crop.thumbnail((SIZE, SIZE), Image.LANCZOS)
    out = Image.new("RGBA", (SIZE, SIZE), BG)
    out.alpha_composite(crop, ((SIZE - crop.width) // 2, (SIZE - crop.height) // 2))
    ImageDraw.Draw(out).rectangle([0, 0, SIZE - 1, SIZE - 1], outline=(71, 85, 105, 255))
    return out.convert("RGB")


class Command(BaseCommand):
    help = "Make the sidebar thumbnails of the early-warning data layers"

    def add_arguments(self, p):
        p.add_argument("keys", nargs="*")

    def handle(self, *a, keys=(), **o):
        bad = [k for k in keys if k not in ews_layers.LAYERS]
        if bad:
            raise CommandError(f"unknown layer(s): {bad}")
        OUT.mkdir(parents=True, exist_ok=True)
        border = outline_url()
        borders = {}
        for k in keys or [k for k, v in ews_layers.LAYERS.items() if not v.get("own_entry")]:
            data = ews_layers.get(k)
            frames = data["frames"]
            if ews_layers.LAYERS[k]["temporal"]:
                pick = -2 if len(frames) > 1 else -1           # yesterday: today's satellite passes are still coming in
                if k == "heat_index_fc":                      # the hottest forecast day
                    pick = max(range(len(frames)), key=lambda i: int("".join(c for c in frames[i].get("note") or "0" if c.isdigit() or c == "-") or 0))
                if k in WHOLE:                                # the day with the most colour on it
                    def painted(f):
                        with Image.open(os.path.join(ews_layers.frame_dir(k), f["url"].rsplit("/", 1)[-1])) as im:
                            return int((np.asarray(im.convert("RGBA"))[..., 3] > 0).sum())
                    pick = max(range(len(frames)), key=lambda i: painted(frames[i]))
                path = os.path.join(ews_layers.frame_dir(k), frames[pick]["url"].rsplit("/", 1)[-1])
                width = Image.open(path).width
                if width not in borders:
                    borders[width] = {}
                key = tuple(map(tuple, data["coordinates"]))
                if key not in borders[width]:
                    borders[width][key] = border_over(data["coordinates"], width)
                img = from_frame(path, data["coordinates"], borders[width][key], GROW.get(k, 0), whole=k in WHOLE)
            else:
                urls = [frames[0]["tile_url"]] + ([] if k == "open_buildings" else [border])
                img = picture(urls, VIEW.get(k, DEFAULT_VIEW))
            path = OUT / f"ews_{k}.webp"
            img.save(path, "WEBP", quality=85)
            self.stdout.write(f"{k}: {path.name} ({path.stat().st_size} bytes)")
