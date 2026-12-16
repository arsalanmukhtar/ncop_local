"""Draw the GDACS alert markers NCOP serves itself.

GDACS publishes a marker per hazard type and alert level at
`www.gdacs.org/images/gdacs_icons/maps/<Level>/<TYPE>.png`, and every event in
its feed points at one. Those URLs are behind a web application firewall that
rejects the request outright - it answers 200 with a 244-byte "Request
Rejected" HTML page instead of an image, which a browser reports as
ERR_TOO_MANY_REDIRECTS. Measured 16 December 2026 with a browser user agent, a
referer, a bare request and a curl user agent: all four rejected, so the images
cannot be hotlinked and cannot be proxied either.

So NCOP draws its own and serves them from its own static files. The design is
deliberately the one NCOP was already falling back to in the browser - a disc
in GDACS's own alert colour with the two-letter hazard code on it - so nothing
on the map changes appearance. What changes is that it is now a real asset
fetched once, instead of eighteen failed requests per layer followed by a
canvas drawn on the fly.

Re-run after changing a colour or adding a hazard type:

    python manage.py make_gdacs_icons

The output is committed, so a deployment does not need Pillow or the network.
"""

import os

from django.conf import settings
from django.core.management.base import BaseCommand

# GDACS's own three alert levels and their colours, the same ones the map's
# fill sublayers already paint. There is no fourth level: GDACS stops at red.
LEVELS = {
    "Green": (0x00, 0xC8, 0x53),
    "Orange": (0xFF, 0xA5, 0x00),
    "Red": (0xE0, 0x1B, 0x1B),
}

# The six hazard types GDACS publishes, and what the code on the marker means.
TYPES = {
    "EQ": "earthquake",
    "TC": "tropical cyclone",
    "FL": "flood",
    "DR": "drought",
    "WF": "wildfire",
    "VO": "volcano",
}

SIZE = 32          # marker size in pixels, drawn 4x and reduced for clean edges
SUPERSAMPLE = 4


def _draw(code, rgb):
    from PIL import Image, ImageDraw, ImageFont

    s = SIZE * SUPERSAMPLE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    pad = SUPERSAMPLE
    # A dark rim first, so the marker stays visible on a pale basemap, then the
    # alert colour, then a white ring to lift it off a dark one.
    d.ellipse([0, 0, s - 1, s - 1], fill=(0, 0, 0, 90))
    d.ellipse([pad, pad, s - 1 - pad, s - 1 - pad], fill=rgb + (255,),
              outline=(255, 255, 255, 235), width=SUPERSAMPLE + 1)

    font = None
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"):
        try:
            font = ImageFont.truetype(name, int(s * 0.42))
            break
        except OSError:
            continue
    if font is None:                       # no bundled face: Pillow's own
        font = ImageFont.load_default()

    box = d.textbbox((0, 0), code, font=font)
    d.text(((s - (box[2] - box[0])) / 2 - box[0],
            (s - (box[3] - box[1])) / 2 - box[1]),
           code, font=font, fill=(255, 255, 255, 255))

    return img.resize((SIZE, SIZE), Image.LANCZOS)


class Command(BaseCommand):
    help = "Draw the GDACS alert markers that NCOP serves in place of the blocked ones."

    def handle(self, *args, **options):
        root = os.path.join(str(settings.STATICFILES_DIRS[0]), "img", "gdacs")
        written = 0

        for level, rgb in LEVELS.items():
            folder = os.path.join(root, level)
            os.makedirs(folder, exist_ok=True)
            for code in TYPES:
                _draw(code, rgb).save(os.path.join(folder, f"{code}.png"))
                written += 1

        # One neutral marker for anything whose level or type we cannot read off
        # the feed, so a surprise never leaves a feature with no icon at all.
        os.makedirs(root, exist_ok=True)
        _draw("?", (0x6B, 0x72, 0x80)).save(os.path.join(root, "unknown.png"))
        written += 1

        self.stdout.write(self.style.SUCCESS(
            f"Wrote {written} GDACS markers to {root}"
        ))
