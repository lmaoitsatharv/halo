"""Turns what tools/vinyl_render.py traced into halo/vinyl_light.py.

    .venv-train312/Scripts/python.exe tools/vinyl_pack.py ROOM.npz ARM.npz [--out halo/vinyl_light.py]

Grain is smoothed where the thing seen is one surface, the glare of the bulb is added, and every light is kept as a
JPEG of its own, dark tones stretched (a value is (byte / 255) ** GAMMA * peak).
"""
import argparse
import base64
from pathlib import Path

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage
import torch
import torch.nn.functional as F

GAMMA = 2.8
LIGHTS = 4
# The pictures the app puts in: where they are, in units (left, top, right, bottom).
PRINTS = {"sleeve": (85, 365, 500, 800), "label": (680, 590, 818, 660), "note": (1140, 655, 1600, 860), "print": (822, -330, 1174, 218)}


def blur(x, radius):
    """A soft bell over channels first x."""
    for axis in (2, 3):
        size = max(3, int(radius * 6) | 1)
        k = torch.exp(-.5 * ((torch.arange(size, device=x.device) - size // 2) / radius) ** 2)
        k = (k / k.sum())[None, None].repeat(x.shape[1], 1, 1)
        pad = (size // 2, size // 2, 0, 0) if axis == 3 else (0, 0, size // 2, size // 2)
        k = k[:, :, None, :] if axis == 3 else k[:, :, :, None]
        x = F.conv2d(F.pad(x, pad, mode="replicate"), k, groups=x.shape[1])
    return x


def calm(x):
    """Take out single pixels that a lucky ray made far too bright."""
    p = F.pad(x, (1, 1, 1, 1), mode="replicate")
    around = torch.stack([p[:, :, 1 + i:p.shape[2] - 1 + i, 1 + j:p.shape[3] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j])
    return torch.minimum(x, around.sort(0).values[-3] * 1.12 + 2e-5)


def smooth(light, guide, printed, strength):
    """Average the light with its neighbours on the same surface; its paint is taken off first and put back after."""
    facing, what = guide[:, 3:6], guide[:, 6:7]
    mixed = (guide[:, 7:8] - what * what).clamp(min=0) + printed * (1 - printed) * 20.      # more than one thing in this pixel
    # Only plaster and wood have a pattern to keep: the wall, the desk, the deck's box and the stand.
    grained = sum(((what - k).abs() < .001).float() for k in (15, 16, 0, 9)) * (mixed < .001)
    paint = torch.where(grained > .5, guide[:, :3], torch.ones_like(guide[:, :3])) + .01
    what = what + 30. * printed
    glass = ((guide[:, 6:7] - 13).abs() < 1.6).float()                  # the lamp's own glass and bulb stay as they are
    x = light / paint
    for level, step in enumerate((1, 2, 4)):
        level_of = blur(x.mean(1, keepdim=True), 1.5)
        total, weight = x.clone(), torch.ones_like(what)
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                if not (dx or dy):
                    continue
                move = lambda v: torch.roll(v, (dy * step, dx * step), (2, 3))
                w = math_w(dx, dy) * torch.exp(-((move(facing) - facing) ** 2).sum(1, keepdim=True) * 260.
                                               - (move(what) - what) ** 2 * 90. - (mixed + move(mixed)) * 40.
                                               - ((move(level_of) - level_of) / (level_of * strength + 1e-6)) ** 2)
                total += move(x) * w
                weight += w
        x = total / weight
    return torch.where(glass > .5, light, x * paint)


def math_w(dx, dy):
    return (.75 if abs(dx) == 1 else .3 if abs(dx) == 2 else 1.) * (.75 if abs(dy) == 1 else .3 if abs(dy) == 2 else 1.)


def packed(a, peak=None, quality=90):
    a = np.maximum(np.asarray(a, np.float32), 0.)
    peak = float(peak or max(1e-6, np.percentile(a, 99.97)))
    v = np.ascontiguousarray((np.clip(a / peak, 0., 1.) ** (1 / GAMMA) * 255. + .5).astype(np.uint8))
    grey = v.ndim == 2
    image = QImage(v.data, v.shape[1], v.shape[0], v.shape[1] * (1 if grey else 3),
                   QImage.Format.Format_Grayscale8 if grey else QImage.Format.Format_RGB888)
    buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "JPG", quality)
    return round(peak, 7), base64.b64encode(bytes(buffer.data())).decode()


def chw(a):
    return torch.tensor(np.ascontiguousarray(a), device="cuda", dtype=torch.float32).permute(2, 0, 1)[None]


def hwc(t):
    return t[0].permute(1, 2, 0).cpu().numpy()


def smaller(a, k):
    t = F.interpolate(chw(a if a.ndim == 3 else a[..., None]), scale_factor=k, mode="area" if k <= .5 else "bilinear")
    out = hwc(t)
    return out if a.ndim == 3 else out[..., 0]


def main():
    a = argparse.ArgumentParser(); a.add_argument("room"); a.add_argument("arm"); a.add_argument("--quality", type=int, default=88)
    a.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "halo" / "vinyl_light.py"))
    o = a.parse_args()
    z = np.load(o.room)
    room, guide, scale, view = z["room"], chw(z["guide"]), float(z["scale"]), z["view"]
    planes, lit = {}, []
    peaks = (.20, .20, .30, .10)
    for i in range(LIGHTS):
        x = calm(calm(chw(room[..., 3 * i:3 * i + 3])))
        x = smooth(x, guide, chw(room[..., 16:17]).clamp(0, 1), (.30, .55, .30, .25)[i])
        # A lens is never quite clean: what is bright glows a little into what is next to it.
        glare = ((.05, 6.), (.030, 26.), (.020, 90.)) if i == 2 else ((.03, 6.), (.02, 40.))
        full = x.clone()
        for part, reach in glare:
            small = F.interpolate(x, scale_factor=.25, mode="area")
            full = full + part * F.interpolate(blur(small, reach * scale / 4), size=x.shape[2:], mode="bilinear")
        lit.append(hwc(full))
        planes[f"room_{i}"] = packed(lit[-1], peaks[i], o.quality)
        planes[f"small_{i}"] = packed(smaller(lit[-1], .25), peaks[i], 90)
    prints = {}
    for name, box in PRINTS.items():
        l, t, r, b = (round((v - view[k % 2]) * scale) for k, v in enumerate(box))
        prints[name] = tuple(float(view[k % 2] + q / scale) for k, q in enumerate((l, t, r, b)))
        for i in range(LIGHTS):
            e = calm(calm(chw(room[t:b, l:r, 12 + i:13 + i])))
            c = chw(room[t:b, l:r, 16:17])
            # Its edge stays sharp: only the light on it is smoothed.
            e = blur(e, 2.) / blur(c, 2.).clamp(min=.02) * c * (c > .004)
            planes[f"{name}_{i}"] = packed(hwc(e)[..., 0], None, 90)
            planes[f"small_{name}_{i}"] = packed(smaller(hwc(e)[..., 0], .25), planes[f"{name}_{i}"][0], 90)
    # How bright the wall is where the lyrics go, for every light: the app sets its exposure by that.
    l, t, r, b = (round((v - view[k % 2]) * scale) for k, v in enumerate((77, 100, 745, 370)))
    wall = [[round(float(v), 7) for v in lit[i][t:b, l:r].mean((0, 1))] for i in range(LIGHTS)]

    m = np.load(o.arm)
    spot, angles = m["arm_view"], m["arm_angles"]
    arms = []
    bare = chw(np.dstack([m["arm_bare"][..., 3 * i:3 * i + 3].mean(-1) + m["arm_bare"][..., 12 + i] * .3 for i in range(4)]))
    for k in range(len(angles)):
        cover = m["arm"][k][..., 17]
        light = calm(calm(chw(m["arm"][k][..., :12])))
        rows, cols = np.where(cover > .002)
        t, b, l, r = max(0, rows.min() - 2), rows.max() + 3, max(0, cols.min() - 2), cols.max() + 3
        # Its brass is one colour, so how bright it is under each light and one picture of its paint are enough.
        x = hwc(light)[t:b, l:r].reshape(b - t, r - l, 4, 3)
        paint = x.sum(2); paint = paint / np.maximum(paint.max(-1, keepdims=True), 1e-7)
        seen = cover[t:b, l:r]
        planes[f"arm_{k}_seen"] = packed(seen, 1., 92)
        planes[f"arm_{k}_paint"] = packed(np.where(seen[..., None] > .02, paint, .7), 1., 84)
        for i in range(4):
            planes[f"arm_{k}_{i}"] = packed(x[:, :, i].max(-1) / np.maximum(seen, .06) * (seen > .02), None, 88)
        # What it keeps from the record and the deck.
        behind = chw(np.dstack([m["arm_behind"][k][..., 3 * i:3 * i + 3].mean(-1) + m["arm_behind"][k][..., 12 + i] * .3 for i in range(4)]))
        open_ = chw((1 - cover)[..., None])
        kept = blur(calm(behind), 2.6) / blur(calm(bare) * open_, 2.6).clamp(min=1e-7)
        kept = torch.where(blur(open_, 2.6) > .12, kept, torch.full_like(kept, .6)).clamp(0, 1)
        kept = hwc(F.interpolate(blur(kept, 1.2), scale_factor=.5, mode="area"))
        for i in (0, 2, 3):
            planes[f"arm_{k}_shade_{i}"] = packed(kept[..., i], 1., 82)
        arms.append((round(float(angles[k]), 6), tuple(round(float(v), 3) for v in (spot[0] + l / 1.6, spot[1] + t / 1.6, spot[0] + r / 1.6, spot[1] + b / 1.6))))
    deck = [round(float(v), 7) for v in bare.mean((0, 2, 3))]
    text = ['"""Generated by tools/vinyl_render.py and tools/vinyl_pack.py from a traced room; do not edit."""',
            f"GAMMA = {GAMMA}", f"VIEW = {tuple(float(v) for v in view)}", f"PRINTS = {prints!r}", f"WALL = {wall!r}",
            f"ARM_VIEW = {tuple(float(v) for v in spot)}", f"ARMS = {arms!r}", f"DECK = {deck!r}", "PLANES = {"]
    text += [f"    {name!r}: ({peak}, {data!r})," for name, (peak, data) in planes.items()] + ["}", ""]
    Path(o.out).write_text("\n".join(text), encoding="utf-8", newline="\n")
    sizes = {}
    for name, (_, data) in planes.items():
        sizes[name.split("_")[0]] = sizes.get(name.split("_")[0], 0) + len(data) // 1024
    print("wrote", o.out, round(Path(o.out).stat().st_size / 1024), "KB", sizes)


if __name__ == "__main__":
    main()
