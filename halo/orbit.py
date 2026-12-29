"""Orbit: two lights circling the screen, one in each of the song's colours, on a thin line that marks their path.

They keep to Kepler's law. The near end of the path is the bottom of the screen: a light swings through there large and
fast, then slows and shrinks as it climbs away over the top, where the other one was a moment ago. Each is a crescent
on the edge with a round glow behind it, so it reads as a thing passing by rather than a colour sliding along.

One model draws it twice, as the other per-pixel lights do: a shader, and NumPy where OpenGL 3.3 is missing.
"""
import math
import time

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QVector2D, QVector3D

from .glow_field import (_CPU_PIXEL_BUDGET, _GPU_PIXEL_BUDGET, _TABLE, _geometry, _light_colour, _render_scale, _whiten,
                         strip_layout)
from .glow_field_gpu import FieldRenderer
from .momentum import light_share


_TAU = math.tau
ECCENTRICITY = .20      # how much nearer one end of the path is: a light is 1.5 times as large there as at the far end
START = .11             # where on its lap the first light is at rest, just past the bottom going left
WIDTH = .125            # half width of a light at the near end with an even colour mix, as a share of the rim
WAKE = 1.35             # how much longer a light is behind than ahead
PATH = .36              # brightness of the line between the lights
PATH_GLOW, PATH_REACH = .20, .34    # the little light beside it, and how much of the glow spread that takes
HEART = .26             # how white the middle of a light is


def _solve(mean):
    """Kepler's equation: the angle round the ellipse's own circle at a share of the lap, by Newton's method."""
    angle = mean + ECCENTRICITY * math.sin(mean)
    for _ in range(5):
        angle -= (angle - ECCENTRICITY * math.sin(angle) - mean) / (1. - ECCENTRICITY * math.cos(angle))
    return angle


def place(lap):
    """(where, near) at a share of the lap: how far round from the nearest point, and the size it has there, 1 at most."""
    angle = _solve(_TAU * (lap % 1.))
    true = 2. * math.atan2(math.sqrt(1. + ECCENTRICITY) * math.sin(angle / 2.), math.sqrt(1. - ECCENTRICITY) * math.cos(angle / 2.))
    return true / _TAU % 1., (1. + ECCENTRICITY * math.cos(true)) / (1. + ECCENTRICITY)


_U = (np.arange(_TABLE, dtype=np.float32) + .5) / _TABLE


def _around(w, h, phase, proportion, beat=0.):
    """Per place round the rim: light on the edge, light of the glow, size (0 to 1), and share of the second colour."""
    r = min(16., min(w, h) / 4)
    length = 2 * (w + h - 4 * r) + _TAU * r
    bottom = (w - 2 * r) / 2 / length + .5
    # A mix of one colour alone still has both lights, alike.
    first = .5 if proportion in (0., 1.) else proportion
    lights = []
    for lap, share in ((phase + START, first), (phase + START + .5, 1. - first)):
        where, near = place(lap)
        lights.append((bottom + where, near, share * near))
    # Sized so that the two always give the same light together, wherever they are.
    even = 1.4 * WIDTH / sum(wide * near for _, near, wide in lights) * (1. + .22 * beat)
    dark = size = 0.
    nearness = []
    for where, near, wide in lights:
        off = (_U - where + .5) % 1. - .5
        width = max(.012, wide * even)
        steps = np.abs(off) / np.where(off < 0, width * WAKE, width * (2. - WAKE))
        shape = np.exp(-steps ** 2.2)
        dark = dark + np.log1p(-shape * (.70 + .295 * near))
        size = np.maximum(size, shape * near)
        nearness.append(-(steps * .8) ** 2)
    lit = 1. - np.exp(dark)
    if proportion in (0., 1.):
        amount = np.full_like(_U, 1. - proportion)
    else:
        amount = 1. / (1. + np.exp(np.clip(nearness[0] - nearness[1], -40., 40.)))
    return np.column_stack((PATH + (1. - PATH) * lit, PATH_GLOW + (1. - PATH_GLOW) * lit, size, amount)).astype(np.float32)


FRAGMENT = """#version 330 core
out vec4 frag;
uniform vec2 uSize, uOrigin, uScale;
uniform float uBand, uRim, uOpacity, uStrength, uReach, uHeart;
uniform vec3 uA, uB;
uniform sampler2D uAround;      // round the rim: light on the edge, light of the glow, size, share of the second colour
const float TAU = 6.28318530718;

vec3 orbit(float u, float d) {
    vec4 at = texture(uAround, vec2(u, .5));
    float thick = uRim * (.62 + 1.5 * at.z), soft = .7 + .5 * uRim * at.z;
    float edge = at.x * (1. - smoothstep(thick - soft, thick + soft, d));
    float x = min(d / (uBand * (uReach + (1. - uReach) * at.z)), 1.);
    float glow = at.y * exp(-1.7 * x * x) * pow(1. - x, 1.1) * min(uOpacity * (1. + .35 * at.z), 1.);
    vec3 C = mix(uA, uB, at.w);
    C += (max(C.r, max(C.g, C.b)) - C) * (uHeart * at.z * at.z * at.z * edge);
    return C * (1. - (1. - edge) * (1. - glow));
}

void main() {
    vec2 p = uOrigin + gl_FragCoord.xy / uScale;
    float r = min(16., min(uSize.x, uSize.y) / 4.);
    vec2 half_ = uSize * .5;
    vec2 q = abs(p - half_) - (half_ - r);
    float sdf = length(max(q, 0.)) + min(max(q.x, q.y), 0.) - r;
    float depth = max(-sdf, 0.);
    float cover = clamp(.5 - sdf * min(uScale.x, uScale.y), 0., 1.);
    float dh = min(p.y, uSize.y - p.y), dv = min(p.x, uSize.x - p.x);
    float corner = depth - min(dh, dv);
    float dH = max(dh + corner, 0.), dV = max(dv + corner, 0.);
    float arc = .25 * TAU * r, L = 2. * (uSize.x + uSize.y - 4. * r) + TAU * r;
    float cx = clamp(p.x, r, uSize.x - r), cy = clamp(p.y, r, uSize.y - r);
    float sw = uSize.x - 2. * r, shh = uSize.y - 2. * r;
    bool top = p.y < half_.y, left = p.x < half_.x;
    float sH = top ? cx - r : sw + shh + 2. * arc + (uSize.x - r - cx);
    float sV = left ? 2. * sw + shh + 3. * arc + (uSize.y - r - cy) : sw + arc + (cy - r);
    float wH = 1. / (1. + exp(clamp(3. * (dH - dV) / (.4 * uBand), -60., 60.)));
    float fade = clamp((uBand - depth) / (.1 * uBand), 0., 1.);
    vec3 rgb = mix(orbit(sV / L, dV), orbit(sH / L, dH), wH) * (fade * fade * (3. - 2. * fade) * uStrength * cover);
    frag = vec4(rgb, max(rgb.r, max(rgb.g, rgb.b)));
}"""


class OrbitRenderer(FieldRenderer):
    """Orbit on the GPU, sharing the light field's context handling, read back and fallback."""

    label = "Halo orbit"
    fragment = FRAGMENT

    def _draw(self, light, sx, sy, blocks):
        self._vao.bind()
        program = self._program
        program.bind()
        program.setUniformValue("uSize", QVector2D(light["w"], light["h"]))
        program.setUniformValue("uScale", QVector2D(sx, sy))
        for name in ("band", "rim", "opacity", "strength"):
            program.setUniformValue1f("u" + name.capitalize(), float(light[name]))
        program.setUniformValue1f("uReach", PATH_REACH)
        program.setUniformValue1f("uHeart", HEART)
        program.setUniformValue("uA", QVector3D(*map(float, light["a"])))
        program.setUniformValue("uB", QVector3D(*map(float, light["b"])))
        program.setUniformValue1i("uAround", 0)
        images = self._passes(sx, sy, blocks, self._table(light["around"]))
        program.release()
        self._vao.release()
        return images


_shared = None


def shared_orbit_renderer():
    """The one GPU renderer, created on first use; None outside a running Qt application."""
    global _shared
    if _shared is None:
        if QGuiApplication.instance() is None:
            return None
        _shared = OrbitRenderer()
    return _shared


def shutdown_orbit_renderer():
    """Close and forget the shared GPU renderer, if there is one."""
    global _shared
    renderer, _shared = _shared, None
    if renderer is not None:
        renderer.close()


def _orbit(light, index, d):
    """The shader's orbit() in NumPy."""
    on_edge, of_glow, size, amount = light["around"][index].T
    rim, band = light["rim"], light["band"]
    thick, soft = rim * (.62 + 1.5 * size), .7 + .5 * rim * size
    t = np.clip((d - thick + soft) / (2. * soft), 0., 1.)
    edge = on_edge * (1. - t * t * (3. - 2. * t))
    x = np.minimum(d / (band * (PATH_REACH + (1. - PATH_REACH) * size)), 1.)
    glow = of_glow * np.exp(-1.7 * x * x) * (1. - x) ** 1.1 * np.minimum(light["opacity"] * (1. + .35 * size), 1.)
    colour = light["a"] + (light["b"] - light["a"]) * amount[..., None]
    colour = _whiten(colour, colour.max(axis=-1, keepdims=True), (HEART * size ** 3 * edge)[..., None])
    return colour * (1. - (1. - edge) * (1. - glow))[..., None]


def _cpu_images(light, scale):
    """The light strips drawn with NumPy: (logical rect, image, pixel buffer) for each."""
    images = []
    for strip in _geometry(light["w"], light["h"], light["band"], scale)[2]:
        share = strip["w_h"]
        rgb = np.zeros((*share.shape, 3), dtype=np.float32)
        # Only near a corner does a pixel take light from both edges beside it.
        for index, depth, weight in ((strip["i_h"], strip["d_h"], share), (strip["i_v"], strip["d_v"], 1. - share)):
            seen = weight > .004
            if seen.any():
                rgb[seen] += _orbit(light, index[seen], depth[seen]) * weight[seen][:, None]
        rgb *= (light["strength"] * strip["fade"] * strip["cover"])[..., None]
        rows, cols = rgb.shape[:2]
        pixels = np.empty((rows, cols, 4), dtype=np.uint8)
        pixels[..., 3] = np.rint(rgb.max(axis=2) * 255)
        pixels[..., :3] = np.rint(rgb[..., ::-1] * 255)
        images.append((strip["rect"], QImage(pixels.data, cols, rows, cols * 4, QImage.Format.Format_ARGB32_Premultiplied),
                       pixels))
    return images


def paint_orbit(p, w, h, c, phase=0., beat=0., music=False, strength=1.):
    """Draw Orbit with the shared animation phase, beat and strength, as every halo light receives them."""
    if strength <= 0 or min(w, h) < 4:
        return
    w, h = float(w), float(h)
    band = max(4., min(float(getattr(c, "glow_width", 40)), min(w, h) / 2))
    a = _light_colour(getattr(c, "halo_primary", c.primary), getattr(c, "primary_brightness", 100))
    b = _light_colour(getattr(c, "halo_secondary", c.secondary), getattr(c, "secondary_brightness", 100))
    if max(a.max(), b.max()) <= 1e-6:
        return
    light = dict(w=w, h=h, band=band, a=a, b=b, strength=strength,
                 around=_around(w, h, phase, light_share(c, float(a.max()), float(b.max())), beat if music else 0.),
                 rim=max(1., min(12., float(getattr(c, "rim_width", 3)))),
                 opacity=max(0., min(1., getattr(c, "glow_opacity", 65) / 100)))
    dpr = max(1., p.device().devicePixelRatioF())
    drawn = None
    renderer = shared_orbit_renderer()
    if renderer is not None and renderer.available:
        sx, sy, blocks = strip_layout(w, h, band, _render_scale(w, h, band, dpr * renderer.budget.scale, _GPU_PIXEL_BUDGET))
        started = time.perf_counter()
        images = renderer.render(light, sx, sy, blocks)
        if images is not None:
            renderer.budget.record((time.perf_counter() - started) * 1000)
            drawn = [(QRectF(c0 / sx, r0 / sy, (c1 - c0) / sx, (r1 - r0) / sy), image, pixels)
                     for (c0, c1, r0, r1), (image, pixels) in zip(blocks, images)]
    if drawn is None:
        drawn = _cpu_images(light, _render_scale(w, h, band, dpr, _CPU_PIXEL_BUDGET))
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for rect, image, _ in drawn:
        p.drawImage(rect, image)
    p.restore()
