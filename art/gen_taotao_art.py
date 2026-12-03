"""Generate 桃桃 face cards + kaomoji stickers from the 3x3 reference sheet.

The character art is never repainted: each expression is a circular crop of the
exact reference tile, with only a subtle colour grade for sad/angry.  Kaomoji
are pre-rendered PNGs so the firmware needs no CJK font subset.
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "assets" / "reference" / "character_reference.jpg"
OUT = ROOT / "assets" / "faces"
KOUT = ROOT / "assets" / "kaomoji"
PREVIEW = ROOT / "art" / "preview"
for d in (OUT, KOUT, PREVIEW):
    d.mkdir(parents=True, exist_ok=True)

FONT = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
FONT_SYM = "/System/Library/Fonts/Apple Symbols.ttf"
CELL = 418
FACE = 340          # visible circle diameter inside the 360 canvas
CANVAS = 360

# emotion -> (row, col, tint rgb, tint alpha, kaomoji, ring colour)
SPEC = {
    "neutral":   (1, 1, None,            0.00, "(・ω・)",           "#A9E7FF"),
    "listening": (0, 0, None,            0.00, "(´・ω・`)",         "#77F2DF"),
    "thinking":  (1, 0, (120, 150, 255), 0.06, "(￣～￣)",          "#C6A7FF"),
    "surprised": (1, 0, (255, 190, 90),  0.05, "(⊙o⊙)",            "#FFB657"),
    "happy":     (0, 1, None,            0.00, "(≧▽≦)",            "#FFD86A"),
    "shy":       (0, 2, (255, 130, 170), 0.05, "(〃▽〃)",    "#FF9DBB"),
    "excited":   (1, 2, None,            0.00, "(✧▽✧)",       "#FFB657"),
    "playful":   (2, 2, None,            0.00, "(¬‿¬)",             "#FFA8C7"),
    "angry":     (2, 0, (255, 70, 70),   0.10, "(╬ Ò﹏Ó)",          "#FF5D62"),
    "sad":       (2, 0, (70, 130, 220),  0.12, "(｡•́︿•̀｡)",        "#82C8FF"),
}
ORDER = list(SPEC)


def circle_mask(size: int, feather: int = 2) -> Image.Image:
    scale = 4
    m = Image.new("L", (size * scale, size * scale), 0)
    d = ImageDraw.Draw(m)
    d.ellipse((0, 0, size * scale - 1, size * scale - 1), fill=255)
    m = m.resize((size, size), Image.LANCZOS)
    if feather:
        m = m.filter(ImageFilter.GaussianBlur(feather / 2))
    return m


def face_card(row: int, col: int, tint, alpha: float) -> Image.Image:
    src = Image.open(REF).convert("RGB")
    tile = src.crop((col * CELL, row * CELL, (col + 1) * CELL, (row + 1) * CELL))
    # cover-crop the square to the circle box, then downscale
    tile = tile.resize((FACE, FACE), Image.LANCZOS)
    if tint and alpha:
        solid = Image.new("RGB", tile.size, tint)
        tile = Image.blend(tile, solid, alpha)
    # soft vignette so the round badge reads as glass, not a pasted square
    vig = Image.new("L", (FACE, FACE), 0)
    vd = ImageDraw.Draw(vig)
    vd.ellipse((-FACE * 0.10, -FACE * 0.10, FACE * 1.10, FACE * 1.10), fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(FACE * 0.045))
    dark = Image.new("RGB", (FACE, FACE), (4, 12, 20))
    tile = Image.composite(tile, Image.blend(tile, dark, 0.55), vig)
    # thin warm rim just inside the glass edge
    rim = Image.new("RGBA", (FACE, FACE), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.ellipse((1, 1, FACE - 2, FACE - 2), outline=(255, 255, 255, 62), width=2)
    tile = Image.alpha_composite(tile.convert("RGBA"), rim)
    card = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    card.paste(tile, ((CANVAS - FACE) // 2, (CANVAS - FACE) // 2), circle_mask(FACE))
    return card


def kaomoji(text: str, color: str) -> Image.Image:
    s = 3
    W, H = 240 * s, 62 * s
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # drop shadow
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        (3 * s, 5 * s, W - 3 * s, H - 3 * s), radius=H // 2, fill=(0, 0, 0, 110)
    )
    img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(3 * s)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2 * s, 2 * s, W - 2 * s, H - 4 * s), radius=H // 2,
                        fill=(7, 19, 29, 208), outline=color, width=2 * s)
    font = ImageFont.truetype(FONT, 34 * s)
    # shrink until it fits
    for size in range(34 * s, 16 * s, -2):
        font = ImageFont.truetype(FONT, size)
        box = d.textbbox((0, 0), text, font=font)
        if box[2] - box[0] <= W - 30 * s:
            break
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text(((W - tw) / 2 - box[0], (H - th) / 2 - box[1] - 2 * s), text,
           font=font, fill=(255, 255, 255, 255))
    return img.resize((240, 62), Image.LANCZOS)


def hexrgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def main():
    meta = {}
    cards = {}
    for emo in ORDER:
        row, col, tint, alpha, kao, ring = SPEC[emo]
        card = face_card(row, col, tint, alpha)
        card.save(OUT / f"{emo}.png", optimize=True)
        cards[emo] = card
        k = kaomoji(kao, ring)
        k.save(KOUT / f"kao_{emo}.png", optimize=True)
        meta[emo] = {"tile": [row, col], "kaomoji": kao, "ring": ring}
    (OUT.parent / "expression_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # preview: 5 x 2 cards with kaomoji composited
    pw, ph = 300, 330
    sheet = Image.new("RGB", (pw * 5, ph * 2 + 24), (8, 16, 24))
    d = ImageDraw.Draw(sheet)
    try:
        label_font = ImageFont.truetype(FONT, 18)
    except Exception:
        label_font = ImageFont.load_default()
    for i, emo in enumerate(ORDER):
        x = (i % 5) * pw + 10
        y = (i // 5) * ph + 10
        face = cards[emo].resize((274, 274), Image.LANCZOS)
        sheet.paste(face, (x + 13, y), face)
        k = Image.open(KOUT / f"kao_{emo}.png").resize((240, 62), Image.LANCZOS)
        sheet.paste(k, (x + 30, y + 208), k)
        d.text((x + 12, y + 290), f"{emo}", fill=(150, 220, 255), font=label_font)
    sheet.save(PREVIEW / "taotao-expressions.png")
    print("generated", len(ORDER), "faces", sheet.size)


if __name__ == "__main__":
    main()
