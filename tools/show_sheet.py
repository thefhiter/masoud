"""Pictures of the screen show from tools/show_preview.exe's output.

    python tools/show_sheet.py out_dir                     # out_dir/show-scenes.png (2 frames per scene)
    python tools/show_sheet.py out_dir --gif show.gif      # also a GIF: a few seconds of every scene
"""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

W, H = 160, 128


def load(out):
    raw = np.fromfile(out / "frames.raw", dtype="<u2").reshape(-1, H, W)
    names = [l.split() for l in (out / "index.txt").read_text().splitlines()]
    return raw, [(n, float(t)) for n, t in names]


def to_rgb(f):
    r = ((f >> 11) & 31) * 255 // 31
    g = ((f >> 5) & 63) * 255 // 63
    b = (f & 31) * 255 // 31
    return Image.fromarray(np.dstack([r, g, b]).astype(np.uint8), "RGB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--gif")
    ap.add_argument("--scale", type=int, default=2)
    args = ap.parse_args()
    out = Path(args.out)
    frames, names = load(out)
    scenes = []
    for i, (n, _) in enumerate(names):
        if not scenes or scenes[-1][0] != n:
            scenes.append([n, []])
        scenes[-1][1].append(i)
    sc, pad = args.scale, 8
    cell_w, cell_h = W * sc, H * sc
    sheet = Image.new("RGB", (pad + 2 * (cell_w + pad), pad + len(scenes) * (cell_h + pad + 14)), (24, 26, 32))
    d = ImageDraw.Draw(sheet)
    for row, (n, idx) in enumerate(scenes):
        y = pad + row * (cell_h + pad + 14)
        d.text((pad, y), n, fill=(220, 220, 220))
        for col, frac in enumerate((0.35, 0.75)):
            f = idx[min(len(idx) - 1, int(len(idx) * frac))]
            sheet.paste(to_rgb(frames[f]).resize((cell_w, cell_h), Image.NEAREST), (pad + col * (cell_w + pad), y + 14))
    sheet.save(out / "show-scenes.png")
    print(f"{out / 'show-scenes.png'}: {len(scenes)} scenes")
    if args.gif:
        pick = []
        for n, idx in scenes:
            start = idx[min(len(idx) - 1, 4)]            # skip the glitch-in
            pick += list(range(start, min(start + 28, idx[-1] + 1)))
        imgs = [to_rgb(frames[i]).resize((W * 2, H * 2), Image.NEAREST) for i in pick]
        imgs[0].save(args.gif, save_all=True, append_images=imgs[1:], duration=100, loop=0, optimize=True)
        print(f"{args.gif}: {len(imgs)} frames")


if __name__ == "__main__":
    main()
