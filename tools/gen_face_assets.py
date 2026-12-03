#!/usr/bin/env python3
"""Generate circular face cards from the user's 3x3 character reference.

The nine source panels already contain a coherent expression set for the same
character.  Two extra expressions (angry / sad) are composited from compatible
panels so the firmware has a complete emotional vocabulary without changing
the character's identity.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "assets" / "reference" / "character_reference.jpg"
OUT = ROOT / "assets" / "faces"
SIZE = 360
SCALE = 4


def rounded_line(draw: ImageDraw.ImageDraw, points, fill, width):
    draw.line(points, fill=fill, width=width, joint="curve")
    r = width // 2
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def soft_patch(img: Image.Image, box, color, feather=9):
    """Replace a facial feature with skin-ish paint and a soft edge."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse(box, fill=color + (255,))
    layer = layer.filter(ImageFilter.GaussianBlur(feather))
    return Image.alpha_composite(img.convert("RGBA"), layer)


def angry_variant(base: Image.Image) -> Image.Image:
    im = base.convert("RGBA")
    # Middle-centre panel: face around (193, 170), mouth around (202, 217).
    for box in ((142, 151, 191, 204), (198, 151, 247, 204), (188, 203, 224, 228)):
        im = soft_patch(im, box, (252, 224, 207), 7)
    layer = Image.new("RGBA", (im.width * SCALE, im.height * SCALE), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    s = SCALE

    def P(points):
        return [(int(x * s), int(y * s)) for x, y in points]

    ink = (68, 43, 38, 255)
    # Slanted brows and narrowed eyes.
    rounded_line(d, P([(147, 165), (181, 174)]), ink, 5 * s)
    rounded_line(d, P([(208, 174), (242, 165)]), ink, 5 * s)
    rounded_line(d, P([(154, 184), (180, 179)]), ink, 5 * s)
    rounded_line(d, P([(209, 179), (235, 184)]), ink, 5 * s)
    # Small pupils under the narrowed lids.
    d.ellipse((163 * s, 179 * s, 173 * s, 190 * s), fill=(92, 55, 41, 255))
    d.ellipse((216 * s, 179 * s, 226 * s, 190 * s), fill=(92, 55, 41, 255))
    d.ellipse((166 * s, 181 * s, 169 * s, 185 * s), fill=(255, 255, 255, 230))
    d.ellipse((219 * s, 181 * s, 222 * s, 185 * s), fill=(255, 255, 255, 230))
    # Pout.
    rounded_line(d, P([(193, 216), (202, 222), (212, 216)]), (126, 63, 68, 255), 4 * s)
    # Hot cheeks.
    blush = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(blush)
    bd.ellipse((149 * s, 194 * s, 181 * s, 207 * s), fill=(255, 91, 116, 120))
    bd.ellipse((222 * s, 194 * s, 254 * s, 207 * s), fill=(255, 91, 116, 120))
    blush = blush.filter(ImageFilter.GaussianBlur(9 * s))
    layer = Image.alpha_composite(layer, blush)
    # Classic four-stroke anger vein.
    red = (240, 66, 76, 255)
    d = ImageDraw.Draw(layer)
    cx, cy = 278 * s, 104 * s
    for dx in (-1, 1):
        rounded_line(d, [(cx + dx * 4 * s, cy - 17 * s), (cx + dx * 12 * s, cy - 3 * s)], red, 3 * s)
        rounded_line(d, [(cx + dx * 12 * s, cy - 3 * s), (cx + dx * 4 * s, cy + 8 * s)], red, 3 * s)
    layer = layer.resize(im.size, Image.LANCZOS)
    return Image.alpha_composite(im, layer)


def sad_variant(base: Image.Image) -> Image.Image:
    im = base.convert("RGBA")
    # Upper-left panel: face around (170, 181), mouth around (171, 216).
    for box in ((104, 124, 148, 168), (148, 124, 192, 168), (128, 164, 166, 187)):
        im = soft_patch(im, box, (253, 225, 208), 7)
    layer = Image.new("RGBA", (im.width * SCALE, im.height * SCALE), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    s = SCALE

    def P(points):
        return [(int(x * s), int(y * s)) for x, y in points]

    ink = (67, 43, 38, 255)
    # Worried inward-up brows.
    rounded_line(d, P([(103, 142), (137, 131)]), ink, 5 * s)
    rounded_line(d, P([(157, 131), (191, 142)]), ink, 5 * s)
    # Downcast eyes with teary highlights.
    d.arc((106 * s, 139 * s, 140 * s, 162 * s), 15, 165, fill=ink, width=5 * s)
    d.arc((156 * s, 139 * s, 190 * s, 162 * s), 15, 165, fill=ink, width=5 * s)
    d.ellipse((116 * s, 146 * s, 130 * s, 159 * s), fill=(91, 57, 44, 255))
    d.ellipse((166 * s, 146 * s, 180 * s, 159 * s), fill=(91, 57, 44, 255))
    d.ellipse((120 * s, 148 * s, 124 * s, 153 * s), fill=(255, 255, 255, 245))
    d.ellipse((170 * s, 148 * s, 174 * s, 153 * s), fill=(255, 255, 255, 245))
    # Frown.
    rounded_line(d, P([(132, 179), (146, 172), (160, 179)]), (132, 69, 73, 255), 4 * s)
    # Tear + blush.
    tear = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    td = ImageDraw.Draw(tear)
    td.ellipse((187 * s, 143 * s, 197 * s, 161 * s), fill=(113, 213, 255, 210))
    td.polygon([(192 * s, 133 * s), (185 * s, 149 * s), (199 * s, 149 * s)], fill=(113, 213, 255, 210))
    tear = tear.filter(ImageFilter.GaussianBlur(1 * s))
    layer = Image.alpha_composite(layer, tear)
    blush = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(blush)
    bd.ellipse((105 * s, 160 * s, 137 * s, 174 * s), fill=(244, 111, 132, 95))
    bd.ellipse((157 * s, 160 * s, 189 * s, 174 * s), fill=(244, 111, 132, 95))
    blush = blush.filter(ImageFilter.GaussianBlur(9 * s))
    layer = Image.alpha_composite(layer, blush)
    layer = layer.resize(im.size, Image.LANCZOS)
    return Image.alpha_composite(im, layer)


def circular(img: Image.Image) -> Image.Image:
    img = img.convert("RGBA")
    mask = Image.new("L", (img.width * 4, img.height * 4), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse((2, 2, mask.width - 3, mask.height - 3), fill=255)
    mask = mask.resize(img.size, Image.LANCZOS)
    img.putalpha(mask)
    return img


def main() -> None:
    if not SRC.exists():
        sys.exit(f"missing reference: {SRC}")
    OUT.mkdir(parents=True, exist_ok=True)
    ref = Image.open(SRC).convert("RGB")
    w, h = ref.size
    panels = []
    for r in range(3):
        for c in range(3):
            box = (
                round(c * w / 3), round(r * h / 3),
                round((c + 1) * w / 3), round((r + 1) * h / 3),
            )
            panels.append(ref.crop(box).resize((SIZE, SIZE), Image.LANCZOS))

    # Names are the contract consumed by the firmware.
    mapping = {
        "neutral": panels[0],
        "happy": panels[1],
        "shy": panels[2],
        "thinking": panels[3],
        "listening": panels[4],
        "excited": panels[5],
        "playful": panels[8],
        "angry": angry_variant(panels[4]),
        "sad": sad_variant(panels[0]),
    }
    # Reuse the wonder panel for surprise; the firmware adds the exclamation mark.
    mapping["surprised"] = panels[3]
    for name, img in mapping.items():
        circular(img).save(OUT / f"{name}.png", optimize=True)
    print(f"wrote {len(mapping)} face cards to {OUT}")


if __name__ == "__main__":
    main()
