"""Build the bitmap font the screen show uses: firmware/masoud_esp32/show_font.h.

    python tools/make_show_font.py                       # Segoe UI Black, 13 px cells
    python tools/make_show_font.py --preview font.png    # also save a picture of every glyph

Printable ASCII (32..126), 1 bit per pixel, proportional widths. Each glyph is
stored column by column, one uint16 per column (bit 0 = top row), so the
firmware can draw it at any scale with plain loops.
"""
import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--font", default="C:/Windows/Fonts/seguibl.ttf")
ap.add_argument("--weight", default="Bold", help="named instance of a variable font")
ap.add_argument("--size", type=int, default=14)
ap.add_argument("--height", type=int, default=13, help="cell height in pixels (max 16)")
ap.add_argument("--out", default=str(ROOT / "firmware" / "masoud_esp32" / "show_font.h"))
ap.add_argument("--preview")
ap.add_argument("--name", default="showfont", help="C++ namespace (inkfont for the lyrics font)")
ap.add_argument("--glyph-gap", type=int, default=1, help="empty columns after each glyph")
args = ap.parse_args()

font = ImageFont.truetype(args.font, args.size)
try:
    font.set_variation_by_name(args.weight)
except (OSError, ValueError, AttributeError):
    pass                                    # not a variable font
ascent, _ = font.getmetrics()
top = ascent - font.getbbox("H")[1] - font.getbbox("H")[3] + font.getbbox("H")[1]   # cap height
cap = font.getbbox("H")[3] - font.getbbox("H")[1]
base_y = (args.height - cap) // 2 + cap     # baseline row: caps centered in the cell, room for descenders below

glyphs, cols = [], []
for code in range(32, 127):
    ch = chr(code)
    img = Image.new("L", (80, args.height), 0)
    d = ImageDraw.Draw(img)
    d.text((2, base_y), ch, font=font, fill=255, anchor="ls")
    bits = img.point(lambda v: 255 if v > 120 else 0)
    box = bits.getbbox()
    adv = round(font.getlength(ch))
    if ch == " " or not box:
        glyphs.append((len(cols), 0, max(3, adv)))
        continue
    x0, x1 = box[0], box[2]
    start = len(cols)
    px = bits.load()
    for x in range(x0, x1):
        cols.append(sum(1 << y for y in range(args.height) if px[x, y]))
    glyphs.append((start, x1 - x0, x1 - x0 + args.glyph_gap))   # tight spacing

ctype, digits = ("uint16_t", 4) if args.height <= 16 else ("uint32_t", 8)
lines = [
    "// Bitmap font for the screen show, made by tools/make_show_font.py",
    f"// from {Path(args.font).name} {args.weight} {args.size} px. Printable ASCII 32..126.",
    f"// Each glyph: columns of {ctype} (bit 0 = top row), width, advance.",
    "#pragma once",
    "#include <stdint.h>",
    f"namespace {args.name} {{",
    f"const uint8_t HEIGHT = {args.height};",
    "struct Glyph { uint16_t start; uint8_t width, advance; };",
    f"const {ctype} COLS[] = {{",
]
for i in range(0, len(cols), 12):
    lines.append("  " + ", ".join(f"0x{c:0{digits}X}" for c in cols[i:i + 12]) + ",")
lines += ["};", "const Glyph GLYPHS[95] = {"]
for code, (s, w, a) in zip(range(32, 127), glyphs):
    lines.append(f"  {{{s}, {w}, {a}}},  // {chr(code) if code != 92 else 'backslash'}")
lines += ["};", f"}}  // namespace {args.name}", ""]
Path(args.out).write_text("\n".join(lines), encoding="ascii")
print(f"wrote {args.out}: {len(cols)} columns, {len(cols) * (2 if ctype == 'uint16_t' else 4) + 95 * 4} bytes")

if args.preview:
    text = "MASOUD OS  LOVE ME NOT  YOU'RE HOLDING ME TIGHT? Kol nhar, mas3oud!"
    w = sum(glyphs[ord(c) - 32][2] for c in text)
    img = Image.new("L", (w + 4, args.height + 4), 0)
    px, x = img.load(), 2
    for c in text:
        s, gw, a = glyphs[ord(c) - 32]
        for i in range(gw):
            for y in range(args.height):
                if cols[s + i] >> y & 1:
                    px[x + i, y + 2] = 255
        x += a
    img.resize((img.width * 4, img.height * 4), Image.NEAREST).save(args.preview)
    print(f"preview: {args.preview}")
