"""Deep space: a ringed giant made of the cover, adrift in a nebula, and a sun that comes up from behind it as the song goes on.

The song is one sunrise. At the first note the planet stands between you and its sun: a dark disc in a thin ring
of lit air. The sun breaks over the edge, climbs, and daylight runs across the clouds and the rings until the last
note. Where the sun stands follows the song's own place, so a seek carries it there and a pause holds it; only the
turning of the planet, its moons and the slow drift run on Halo's motion clock.

Everything on the planet comes from the cover: its rows from top to bottom are the bands of cloud from pole to
pole, its columns the rings from the innermost out. The nebulas were worked out beforehand, as volumes of gas and
dust with stars inside them, and are kept as four slabs in depth (deep_space_sky.py). Here they only take on the
song's colours and slide past each other as we drift, so a frame stays cheap. The GPU draws it at display resolution;
without OpenGL 3.3 the same maths runs in NumPy on a small grid. The nearer stars are painted on top in both.

Lengths are the planet's radius in space, and window heights from the middle of the picture on the screen (x to the
right, y down, z away from us).
"""
import base64
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import math
import threading
import time
import weakref
import zlib

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader, QPainter, QPixmap, QRadialGradient, QVector2D, QVector3D, QVector4D
from PySide6.QtOpenGL import QOpenGLTexture

from .glow_field_gpu import FieldRenderer
from .room_light import cover_texture, moving, progress, swell, vivid


LENS = 1.40                     # focal length, in window heights
RADIUS_NEAR, RADIUS_FAR = 1.30, 2.14        # the rings, from the planet's middle
LEAN, OPEN = -17., (8., 10.)    # degrees: how the rings lean, and how far down on them we look, first and last
SPIN = .012                     # the planet's turn, radians a second
SUNRISE = .09                   # how far into the song the sun breaks over the edge
UNKNOWN = .42                   # where the sun stands when nobody knows how long the song is
GLIDE, JUMP = 1.5, .012         # seconds the sun takes to a new place in the song, and how far off counts as one
BREATH = .9                     # seconds the light takes to follow a swell in the music
FADE = 1.6                      # seconds for the next cover's clouds to roll in
CEILING = .084                  # nothing behind the words is brighter than this (white then reads at 4.5:1 and better)
GPU_PIXELS, CPU_COLUMNS = 2_100_000, 360       # 1920 x 1080 goes to the screen pixel for pixel
FRAME_RATE, CPU_RATE = 30, 8    # pictures a second: everything here moves slowly
STARS, GREAT_STARS = 260, 15    # those painted on top; the shader has thousands more, further off
SKY_HALF = (1.38, .776)         # how far a nebula reaches from the middle, in window heights
SKY_DEPTHS = (2.35, 3.2, 4.2, 6.)       # where its four slabs stand, nearest first
WARM = (1., .80, .54)           # sunlight, before the song's first colour tints it
LUMA = (.2126, .7152, .0722)


def smooth(low, high, value):
    value = np.clip((value - low) / (high - low), 0., 1.)
    return value * value * (3. - 2. * value)


def _unit(vector):
    vector = np.asarray(vector, dtype=np.float64)
    return vector / np.linalg.norm(vector)


# --- the layout ----------------------------------------------------------------------------

def space_layout(w, h, margin, top, bottom):
    """The words in the dark sky on the left, the song's credits small under them; the planet has the rest."""
    def rect(x, y, width, height):
        return QRect(round(x), round(y), max(1, round(width)), max(1, round(height)))
    credit_y = bottom - 52
    width = min(w * .40, 440)
    return {
        "cover": rect(margin + 6, credit_y, 48, 48),
        "canvas": rect(margin, top + 2, w * .60 - margin, credit_y - top - 22),
        "song": rect(margin + 68, credit_y, width, 19),
        "artist": rect(margin + 68, credit_y + 21, width, 16),
        "album": rect(margin + 68, credit_y + 38, width, 14),
        "status": rect(w - margin - 210, credit_y + 30, 210, 18),
        "alignment": "left",
    }


# --- what is the same in every song: weather, rings, stars ---------------------------------

def _planes(text, count):
    """Grey pictures out of deep_space_sky, which keeps them under each other in one JPEG: (rows, columns, count)."""
    buffer = QBuffer()
    buffer.setData(base64.b85decode(text))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    image = QImageReader(buffer).read().convertToFormat(QImage.Format.Format_Grayscale8)
    tall, wide = image.height() // count, image.width()
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:tall * count, :wide]
    return pixels.reshape(count, tall, wide).copy()         # the picture itself goes when we return


@lru_cache(maxsize=1)
def weather():
    """The planet's weather: which of the cover's rows a cloud came from, how bright it is, the storms, and an even
    noise for whatever else needs one."""
    from . import deep_space_sky
    return np.ascontiguousarray(_planes(deep_space_sky.WEATHER, 4).transpose(1, 2, 0))


class Nebula:
    """One baked sky, nearest slab first. Channels: hot gas, lit dust, thin gas (as square roots), and how much it hides."""

    def __init__(self, name):
        from . import deep_space_sky
        planes = _planes(deep_space_sky.SKIES[name], 16)
        self.name, self.gain = name, deep_space_sky.BRIGHTEST
        self.slabs = [np.ascontiguousarray(planes[i * 4:i * 4 + 4].transpose(1, 2, 0)) for i in range(4)]
        self._small = None

    def small(self):
        """The slabs at the NumPy grid's own detail, 0 to 1."""
        if self._small is None:
            rows, columns = self.slabs[0].shape[:2]
            rows, columns = rows // 5, columns // 5
            self._small = [slab[:rows * 5, :columns * 5].reshape(rows, 5, columns, 5, 4).mean(axis=(1, 3), dtype=np.float32) / 255. for slab in self.slabs]
        return self._small


NEBULAS = ("heart", "cliffs", "veil")
_nebulas, _nebula_lock = OrderedDict(), threading.Lock()


def nebula(name):
    """A sky, unpacked on first use (a few tenths of a second); the last two are kept."""
    with _nebula_lock:
        found = _nebulas.get(name)
        if found is None:
            found = _nebulas[name] = Nebula(name)
        _nebulas.move_to_end(name)
        while len(_nebulas) > 2:
            _nebulas.popitem(last=False)
        return found


@lru_cache(maxsize=1)
def rings():
    """The rings from the innermost out, once: how much they cover, and how bright they are."""
    count = 1024
    at = np.linspace(0., 1., count, dtype=np.float32)
    rng = np.random.default_rng(5)
    noise = np.zeros(count, np.float32)
    for bumps, much in ((9, .30), (27, .26), (80, .22), (240, .18)):
        knots = rng.uniform(-1., 1., bumps + 2)
        noise += much * np.interp(at * bumps, np.arange(bumps + 2), knots).astype(np.float32)
    cover = .62 + .55 * noise
    cover *= .30 + .70 * smooth(.16, .30, at)                       # thin and dusty near the planet
    for middle, half, left in ((.655, .022, .03), (.905, .006, .05), (.435, .004, .35)):      # the gaps
        cover *= 1. - (1. - left) * (1. - smooth(half * .75, half * 1.25, np.abs(at - middle)))
    cover *= smooth(0., .05, at) * (1. - smooth(.975, .995, at))
    light = np.clip(.62 + .60 * noise, .15, 1.)
    pixels = np.dstack((np.clip(cover, 0., .96), light, light, np.ones(count, np.float32)))
    return np.ascontiguousarray((pixels * 255. + .5).astype(np.uint8))


@lru_cache(maxsize=1)
def _stars():
    """Directions, brightnesses, colours and nearness of the painted stars; the first few are great ones."""
    rng = np.random.default_rng(41)
    x, y = rng.uniform(-1.3, 1.3, STARS), rng.uniform(-.7, .7, STARS)
    bright = rng.uniform(0., 1., STARS) ** 3.2
    bright[:GREAT_STARS] = rng.uniform(.35, 1., GREAT_STARS)
    # Great stars keep apart from each other: each has its own cell of the sky.
    cells = rng.permutation(24)[:GREAT_STARS]
    x[:GREAT_STARS] = -1.3 + (cells % 6 + rng.uniform(.15, .85, GREAT_STARS)) * 2.6 / 6
    y[:GREAT_STARS] = -.7 + (cells // 6 + rng.uniform(.15, .85, GREAT_STARS)) * 1.4 / 4
    return x, y, bright, rng.uniform(0., 1., STARS), rng.uniform(2.4, 5., STARS)


def star_colour(heat):
    """The colour of a star from its place among them, 0 to 1: orange, yellow, white, blue."""
    return tuple(np.interp(heat, (0., .22, .50, .72, 1.), tones) for tones in ((1., 1., 1., .76, .52), (.56, .84, .97, .89, .71), (.30, .62, .96, 1., 1.)))


# --- where everything is --------------------------------------------------------------------

def sway(seconds, speed):
    return math.sin(speed * seconds)


def sky(place, seconds, aspect):
    """The planet, its rings and the sun at this place in the song (0 to 1), seen from where we have drifted to."""
    wide = min(1.12, max(.70, aspect / (16 / 9)))         # a narrower window brings everything closer together
    # We drift on a long, slow path that never quite repeats; the nearer a thing is, the more it slides past.
    eye = np.array([.46 * math.sin(.056 * seconds + .4), .19 * math.sin(.041 * seconds + 1.9), .26 * math.sin(.033 * seconds)])
    middle = np.array([(.50 - .045 * place) * wide - .030 * eye[0] / .46, .185 - .020 * place - .014 * eye[1] / .19])
    distance = 3.75 - .50 * place - .10 * eye[2] / .26
    planet = _unit((middle[0], middle[1], LENS)) * distance
    seen = LENS * math.tan(math.asin(1. / distance))       # its radius on the screen, near enough
    # The sun comes up over the upper right edge and goes on up.
    early, late = min(place / SUNRISE, 1.), max(0., (place - SUNRISE) / (1. - SUNRISE))
    angle = math.radians(-90. + (15. + 17. * place) * min(1., wide))
    reach = seen * (.76 + .25 * early + .30 * late)
    sun = middle + np.array([math.cos(angle), math.sin(angle)]) * reach
    # The daylight runs ahead of what the eye would work out from there, so that the song ends in full day.
    behind = .93 - 1.12 * smooth(-.05, 1.05, place)
    across = math.sqrt(1. - behind ** 2)
    light = np.array([math.cos(angle) * across, math.sin(angle) * across, behind])
    # We look a little down on the rings, and they lean; as we pass they open.
    ahead = planet / distance
    level = _unit(np.array([0., -1., 0.]) + ahead * ahead[1])
    lean, over = math.radians(LEAN), math.radians(OPEN[0] + (OPEN[1] - OPEN[0]) * place)
    axis = (level * math.cos(lean) + np.cross(ahead, level) * math.sin(lean)) * math.cos(over) - ahead * math.sin(over)
    # Two moons: one passes between us and the planet in the course of the song, the other goes round far behind it.
    east = _unit(np.cross(axis, planet))
    south = np.cross(axis, east)
    turn = 3.75 + .0036 * seconds + 1.1 * place
    moons = [(*(planet + np.array([-1.08 + 1.05 * place + .05 * sway(seconds, .021), -.40 + .16 * place + .03 * sway(seconds, .017), -1.55])), .036),
             (*(planet + (east * math.cos(turn) + south * math.sin(turn)) * 3.05 - axis * .16), .026)]
    return dict(planet=planet, middle=middle, eye=eye, east=east, south=south, moons=moons, seen=seen, sun=sun, light=light, axis=axis,
                risen=float(smooth(-.030, .035, reach - seen * 1.004)), dawn=float(smooth(0., SUNRISE * 1.1, place)),
                place=place, spin=(SPIN * seconds + .9) % math.tau, orbit=(.020 * seconds) % math.tau, seconds=seconds)


# --- the picture on the GPU -----------------------------------------------------------------

FRAGMENT = f"""#version 330 core
out vec4 frag;
uniform vec2 uSize, uOrigin, uScale, uSun;
uniform float uSpin, uOrbit, uRisen, uDawn, uEnergy, uQuiet, uTurn, uGas, uBillow;
uniform vec3 uPlanet, uLight, uAxis, uEast, uSouth, uA, uB, uEye, uHot, uBody, uCool;
uniform vec4 uMoon, uMoonlet;         // middle in space, and size
uniform vec4 uWords, uCredits;       // middle and half size, in window heights
uniform sampler2D uWeather, uRings, uNew, uOld, uSlab0, uSlab1, uSlab2, uSlab3;
const vec3 LUMA = vec3({LUMA[0]}, {LUMA[1]}, {LUMA[2]});
const float LENS = {LENS}, INNER = {RADIUS_NEAR}, OUTER = {RADIUS_FAR}, PI = 3.14159265;
const vec2 REACH = vec2({SKY_HALF[0]}, {SKY_HALF[1]});

// The cover is a few soft pixels: read smoothly through them, so none is ever seen.
vec3 soft(sampler2D cover, vec2 at) {{
    vec2 size = vec2(textureSize(cover, 0)), x = at * size - .5, f = fract(x);
    return texture(cover, (floor(x) + f * f * (3. - 2. * f) + .5) / size).rgb;
}}
vec3 cover(vec2 at) {{
    vec3 colour = soft(uNew, at);
    if (uTurn < 1.) colour = mix(soft(uOld, at), colour, uTurn);
    return colour * colour;
}}
vec4 ring(float r, float blur) {{
    float at = (r - INNER) / (OUTER - INNER);
    if (at <= 0. || at >= 1.) return vec4(0.);
    float level = max(0., log2(blur / (OUTER - INNER) * 1024.));
    vec2 lit = textureLod(uRings, vec2(at, .5), level).rg;
    // Close by, every ring is made of finer ones.
    float near = 1. - smoothstep(0., 3., level + 3.2);
    vec2 finer = textureLod(uRings, vec2(fract(at * 9.7), .5), level + 3.3).rg;
    lit = mix(lit, lit * (.55 + .75 * finer), near);
    return vec4(lit, at, 1.);
}}
float inside(vec2 p, vec4 box, float edge) {{
    vec2 q = abs(p - box.xy) - box.zw;
    return 1. - smoothstep(0., edge, length(max(q, 0.)));
}}


// Where we look on a sheet this deep in the sky, from where we have drifted to.
vec2 onto(vec2 p, float depth) {{ return p * (1. - uEye.z / depth) + uEye.xy * LENS / depth; }}

// One sheet of stars: at most one in each cell, most of them faint, each with its own colour.
vec3 stars(vec2 p, float depth, float cell, float many, float faint, float pixel, uint seed) {{
    vec2 q = onto(p, depth) / cell, i = floor(q);
    uvec2 u = uvec2(ivec2(i) + 4096);
    uint h = (u.x * 1597334677u) ^ (u.y * 3812015801u) ^ (seed * 2798796415u);
    h ^= h >> 15; h *= 2246822519u; h ^= h >> 13; h *= 3266489917u; h ^= h >> 16;
    if (float(h & 1023u) > many * 1023.) return vec3(0.);
    vec2 at = .12 + .76 * vec2(float((h >> 10) & 255u), float((h >> 18) & 255u)) / 255.;
    float heat = float((h >> 5) & 255u) / 255., much = float((h * 48271u) >> 22) / 1023.;
    much = faint * (.25 + 1.5 * fract(heat * 7.)) + (1. - faint) * much * much * much * much * sqrt(much);
    float r = max(pixel * .62, .00050) * (.85 + .75 * much), d = length(q - i - at) * cell;
    if (d > r * 9.) return vec3(0.);
    vec3 tone = heat < .5 ? mix(vec3(1., .42, .14), vec3(1., .94, .88), heat * 2.) : mix(vec3(.96, .97, 1.), vec3(.24, .46, 1.), heat * 2. - 1.);
    return tone * much * (exp(-d * d / (r * r)) + .05 * much * exp(-d / (r * 3.)));
}}

// One slab of the nebula laid over what lies behind it.
void slab(sampler2D gas, vec2 p, float depth, vec2 billow, inout vec3 light, inout vec3 far) {{
    vec4 g = texture(gas, (onto(p, depth) + billow) / (2. * REACH) + .5);
    float hides = g.a;
    g *= g;
    light = light * (1. - hides) + g.r * uHot + g.g * uBody + g.b * uCool;
    far *= 1. - hides;
}}

// A moon: a rough little ball in the same sunlight.
void moon(vec4 m, vec3 ray, float pixel, float hit, float disc, float cut, float veil, inout vec3 colour) {{
    float along = dot(ray, m.xyz);
    if (along <= 0.) return;
    float off = sqrt(max(dot(m.xyz, m.xyz) - along * along, 0.)) / m.w, edge = pixel * along / LENS / m.w;
    float much = clamp((1. - off) / edge + .5, 0., 1.);
    if (much <= 0.) return;
    vec3 n = normalize(ray * (along - sqrt(max(1. - off * off, 0.)) * m.w) - m.xyz);
    float rough = textureLod(uWeather, vec2(atan(n.x, n.z) / PI, n.y * .5 + .3) * .8 + m.w * 7., 2.5).a;
    float relief = rough - textureLod(uWeather, vec2(atan(n.x - uLight.x * .05, n.z) / PI, (n.y - uLight.y * .05) * .5 + .3) * .8 + m.w * 7., 2.5).a;
    vec3 from = m.xyz - uPlanet;
    float t = dot(from, uLight), dark = t < 0. ? smoothstep(.97, 1.03, length(from - uLight * t)) : 1.;
    vec3 tone = mix(vec3(.62, .58, .54), uB + .25, .25) * (.35 + 1.1 * rough);
    vec3 body = tone * (max(dot(n, uLight) + relief * 1.1, 0.) * smoothstep(-.05, .1, dot(n, uLight)) * dark * 1.3 + .05 * uCool * uGas + .012);
    if (along > hit) much *= 1. - disc;
    if (along > cut && cut > 0.) much *= 1. - veil;
    colour = mix(colour, body, much);
}}

void main() {{
    float pixel = 1. / (uSize.y * uScale.y);
    vec2 p = (uOrigin + gl_FragCoord.xy / uScale) / uSize.y - .5 * vec2(uSize.x / uSize.y, 1.);
    vec3 ray = normalize(vec3(p, LENS));
    float grain = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - .5;

    float along = dot(ray, uPlanet), closest = sqrt(max(dot(uPlanet, uPlanet) - along * along, 0.));
    float wide = pixel * length(uPlanet) / LENS;
    float disc = clamp((1. - closest) / wide + .5, 0., 1.);

    // Far off: thousands of stars, and between their sheets the nebula, slab by slab towards us.
    vec3 gas = vec3(0.), far = vec3(0.), colour = vec3(0.);
    if (disc < 1.) {{
        float crowd = textureLod(uWeather, p * .23 + .37, 2.).a;
        crowd = .10 + 1.5 * smoothstep(.36, .70, crowd);            // they gather in clouds of their own
        far += stars(p, 40., .0077, .42 * crowd, .035, pixel, 1u) + stars(p + .31, 11., .0205, .52 * crowd, .08, pixel, 2u);
        // It billows, barely, each slab its own way.
        vec2 b = .0050 * vec2(sin(p.y * 6.3 + uBillow), cos(p.x * 5.1 - uBillow));
        slab(uSlab3, p, {SKY_DEPTHS[3]:.2f}, b, gas, far);
        slab(uSlab2, p, {SKY_DEPTHS[2]:.2f}, -b, gas, far);
        slab(uSlab1, p, {SKY_DEPTHS[1]:.2f}, b.yx, gas, far);
        far += .9 * stars(p + .13, 3., .0700, .30, .07, pixel, 4u);
        slab(uSlab0, p, {SKY_DEPTHS[0]:.2f}, -b.yx, gas, far);
        float thick = max(dot(gas, LUMA), 1e-5), glows = .90 * (1. - exp(-pow(thick * uGas, 1.22)));
        gas = max(mix(vec3(thick), gas, 1.30), 0.) * glows / thick;
        float over = max(max(gas.r, max(gas.g, gas.b)) - 1., 0.);
        colour = gas + over * .14 + vec3(.0022, .0026, .0045);
    }}

    // The planet, and the air round its edge.
    vec3 edge = normalize(ray * along - uPlanet);
    float toSun = length(p - uSun);
    float forward = exp(-toSun * toSun / .055) + .30 * exp(-toSun * toSun / .5);
    float lit = smoothstep(-.52, .62, dot(edge, uLight));
    vec3 sky_ = mix(uB, uA, .65), hot = mix(uA, vec3({WARM[0]}, {WARM[1]}, {WARM[2]}), .74);
    float high = max(closest - 1., 0.);
    vec3 air = (sky_ * 1.15 * exp(-high / .034) + mix(sky_, hot, .6) * 1.5 * exp(-high / .008)) * lit
             * (.34 + 1.9 * forward) * (1. + .22 * uEnergy);
    colour += air * (1. - disc);
    far *= (1. - disc) * smoothstep(0., .035, high);

    float hit = 1e9;
    if (disc > 0.) {{
        float depth = sqrt(max(1. - closest * closest, 0.));
        hit = along - depth;
        vec3 n = normalize(ray * hit - uPlanet);
        float facing = max(dot(n, -ray), 0.);
        float up = dot(n, uAxis), v = acos(clamp(up, -1., 1.)) / PI;
        float u = atan(dot(n, uSouth), dot(n, uEast)) / (2. * PI) + uSpin / (2. * PI);
        float level = log2(max(1., wide / max(facing, .12) * 768. / PI));
        vec4 clouds = textureLod(uWeather, vec2(u, v), level);
        // From pole to pole the cover's rows; round the planet its columns, there and back.
        float row = clamp((v - .5) * 1.06 + .5 + (clouds.r - .5) * .92, .02, .98);
        vec3 ground = cover(vec2(.5 + .40 * sin(2. * PI * u + 2.4 * (clouds.r - .5)), row));
        ground = mix(ground, mix(uA, uB, .5 + .5 * sin(9. * v + 5. * (clouds.r - .5))) * .8, .24);
        ground = max(mix(vec3(dot(ground, LUMA)), ground, 1.06), 0.) * (.46 + 1.06 * smoothstep(.08, .92, clouds.g));
        ground = mix(ground, (uB * .85 + .10) * (.45 + 1.1 * clouds.g), .55 * clouds.b);
        float sun = dot(n, uLight);
        // The rings' shadow lies across the clouds.
        float shade = 1.;
        float slope = dot(uLight, uAxis), t = -dot(n, uAxis) / (abs(slope) < .02 ? .02 * sign(slope + 1e-5) : slope);
        if (t > 0.) shade = 1. - .82 * ring(length(n + uLight * t), .012).r;
        // A moon's shadow, too.
        for (int i = 0; i < 2; i++) {{
            vec4 m = i == 0 ? uMoon : uMoonlet;
            vec3 to = m.xyz - uPlanet - n;
            float ahead = dot(to, uLight);
            if (ahead > 0.) shade *= .10 + .90 * smoothstep(m.w * .62, m.w * 1.25, length(to - uLight * ahead));
        }}
        // Low sunlight picks out the tops of the clouds.
        vec2 lean = vec2(dot(uLight, uSouth) * dot(n, uEast) - dot(uLight, uEast) * dot(n, uSouth), -dot(uLight, uAxis));
        float tops = clouds.g - textureLod(uWeather, vec2(u, v) + lean * .0026, level).g;
        float day = smoothstep(-.10, .22, sun) * (.16 + .94 * max(sun, 0.)) * shade * max(0., 1. + 1.0 * tops * (1. - .6 * max(sun, 0.)));
        vec3 warm = mix(hot * vec3(1.15, .72, .5), vec3(1.), smoothstep(-.05, .42, sun));
        vec3 body = ground * warm * day * 1.6;
        float glare = max(body.r, max(body.g, body.b));
        body = mix(body, vec3(glare), .32 * smoothstep(.45, 1.3, glare)) / (1. + .42 * glare * glare);      // the brightest clouds go pale, not neon
        // The night side lies in the light of the nebula, and of the lit rings.
        float heart = .5 + .5 * dot(n, vec3(-.50, -.62, -.60));
        body += (ground + .04) * (mix(uCool, uHot, .35) * .30 * heart * heart * min(uGas, 2.) * .5 + .003 + .011 * (.5 + .5 * dot(n, -uAxis)));
        // Its air thickens towards the edge.
        float rim = pow(1. - facing, 3.2);
        body = mix(body, body * .55 + sky_ * day * .9, rim * .75);
        body += mix(sky_, hot, .45) * pow(1. - facing, 9.) * smoothstep(-.42, .5, dot(edge, uLight)) * (.45 + 2.1 * forward);
        colour = mix(colour, body, disc);
    }}

    // The rings, before it and behind it.
    float tilt = dot(ray, uAxis), cut = dot(uPlanet, uAxis) / tilt;
    float veil = 0.;
    if (cut > 0. && (cut < hit || disc < 1.)) {{
        vec3 q = ray * cut - uPlanet;
        float r = length(q), blur = pixel / LENS * cut / max(abs(tilt), .02);
        vec4 band = ring(r, blur * .7);
        if (band.w > 0.) {{
            float t = dot(q, uLight), off = length(q - uLight * t);
            float sunlit = 1. - (t < 0. ? smoothstep(1.035, .965, off) : 0.);
            float about = atan(dot(q, uSouth), dot(q, uEast)) / (2. * PI);
            float clump = textureLod(uWeather, vec2(about * 2. + uOrbit / (2. * PI), band.z * .8), 3.).g;
            vec3 ice = mix(cover(vec2(.06 + .88 * band.z, .5)), mix(uB, uA, band.z), .45) * .95 + .08;
            // Light from behind comes through the thin ones, and brighter the nearer the sun.
            float through = 1.35 * pow(max(dot(ray, uLight), 0.), 5.) * (1. - .55 * band.r) + 2.2 * forward * uDawn;
            float glow = .30 + .62 * abs(dot(uLight, uAxis)) + .30 * max(-uLight.z, 0.) + through;
            vec3 lit_ = ice * (.10 + 1.45 * band.g * band.g) * (.78 + .5 * clump) * (glow * sunlit + .012);
            veil = band.r * smoothstep(.12, .40, cut) * (cut < hit ? 1. : 1. - disc);
            colour = mix(colour, lit_, veil);
        }}
    }}

    far *= 1. - veil;
    moon(uMoonlet, ray, pixel, hit, disc, cut, veil, colour);
    moon(uMoon, ray, pixel, hit, disc, cut, veil, colour);

    // The sun, and what the lens makes of it.
    float core = uRisen * (1. - disc) * (1. - .55 * veil);
    colour += hot * 9. * core * smoothstep(.0135, .002, toSun);
    float flare = uRisen * (1. + .16 * uEnergy);
    vec2 s = p - uSun;
    colour += mix(hot, vec3(1.), .25) * flare * .0010 / (toSun * toSun + .0010) + mix(hot, sky_ + .08, .62) * flare * .017 / (toSun + .02) * exp(-toSun * 7.);
    float round_ = atan(s.y, s.x), rays = pow(abs(cos(round_ * 3. + .42)), 70.) + .55 * pow(abs(cos(round_ * 4. + 1.3)), 160.);
    colour += mix(hot, vec3(1.), .3) * flare * rays * .030 / (toSun + .035) * exp(-toSun * 6.5);
    colour += uA * flare * .030 * exp(-toSun * 2.6);
    // Just before it comes up, the edge catches fire where it will be.
    float ember = uDawn * (1. - uRisen);
    colour += hot * ember * exp(-toSun * toSun / .010) * exp(-abs(closest - 1.) / .012) * 2.2;

    // Behind the words nothing gets past a set brightness; the shapes stay.
    float light = max(dot(colour, LUMA), 1e-5);
    float shown = light < .45 ? light : .45 + .55 * (1. - exp((.45 - light) / .55));
    float quiet = max(uQuiet * inside(p, uWords, .33), inside(p, uCredits, .16));
    shown *= pow({CEILING} * (1. - exp(-.34 * pow(shown, 1.12) / {CEILING})) / shown, quiet);       // in stops, so no edge shows
    colour = mix(colour * (shown / light), vec3(shown), smoothstep(.75, 1.6, light) * .75 * (1. - quiet));
    colour = max(mix(vec3(shown), colour, 1. + .38 * quiet), 0.);          // darker there, but no greyer
    // The stars keep their points of light, only softer behind the words.
    colour += far * 1.25 * (1. - .50 * quiet) * (1. - .55 * uRisen * exp(-toSun * 3.)) * min(1., .6 + uGas);
    frag = vec4(sqrt(clamp(colour, 0., 1.)) + grain / 200., 1.);
}}"""


class SpaceRenderer(FieldRenderer):
    """The picture on the GPU, sharing the light field's context handling, read back and fallback."""

    label = "Halo deep space"
    fragment = FRAGMENT
    max_targets = 3
    COVERS = 4

    def __init__(self):
        self._fixed = {}
        self._covers = OrderedDict()
        self._skies, self._empty = OrderedDict(), None
        super().__init__()

    @staticmethod
    def _texture(pixels, mips, across, sharp=False):
        """pixels: a uint8 array (rows, columns, 4)."""
        rows, columns = pixels.shape[:2]
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
        texture.setFormat(QOpenGLTexture.TextureFormat.RGBA8_UNorm)
        texture.setSize(columns, rows)
        texture.setMipLevels(texture.maximumMipLevels() if mips else 1)
        texture.allocateStorage(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8)
        texture.setMinMagFilters(QOpenGLTexture.Filter.LinearMipMapNearest if sharp else QOpenGLTexture.Filter.LinearMipMapLinear if mips else QOpenGLTexture.Filter.Linear,
                                 QOpenGLTexture.Filter.Linear)
        texture.setWrapMode(QOpenGLTexture.CoordinateDirection.DirectionS, across)
        texture.setWrapMode(QOpenGLTexture.CoordinateDirection.DirectionT, QOpenGLTexture.WrapMode.MirroredRepeat)
        texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8, pixels.tobytes())
        return texture

    def _cover(self, skin):
        texture = self._covers.get(skin.key)
        if texture is None:
            pixels = np.dstack((skin.pixels, np.ones(skin.pixels.shape[:2], np.float32)))
            texture = self._texture((np.clip(pixels, 0., 1.) * 255. + .5).astype(np.uint8), False,
                                    QOpenGLTexture.WrapMode.ClampToEdge)
            self._covers[skin.key] = texture
        self._covers.move_to_end(skin.key)
        while len(self._covers) > self.COVERS:
            self._covers.popitem(last=False)[1].destroy()
        return texture

    def _sky(self, sky):
        """The slabs of a nebula; empty ones until there is one."""
        if sky is None:
            if self._empty is None:
                self._empty = self._texture(np.zeros((2, 2, 4), np.uint8), False, QOpenGLTexture.WrapMode.MirroredRepeat)
            return (self._empty,) * 4
        textures = self._skies.get(sky.name)
        if textures is None:
            textures = self._skies[sky.name] = [self._texture(slab, True, QOpenGLTexture.WrapMode.MirroredRepeat, True) for slab in sky.slabs]
        self._skies.move_to_end(sky.name)
        while len(self._skies) > 2:
            for texture in self._skies.popitem(last=False)[1]:
                texture.destroy()
        return textures

    def _draw(self, view, sx, sy, blocks):
        if not self._fixed:
            self._fixed = {"weather": self._texture(weather(), True, QOpenGLTexture.WrapMode.Repeat),
                           "rings": self._texture(rings(), True, QOpenGLTexture.WrapMode.ClampToEdge)}
        textures = (self._fixed["weather"], self._fixed["rings"], self._cover(view["new"]), self._cover(view["old"]), *self._sky(view["nebula"]))
        self._vao.bind()
        program = self._program
        program.bind()
        program.setUniformValue("uSize", QVector2D(view["w"], view["h"]))
        program.setUniformValue("uScale", QVector2D(sx, sy))
        program.setUniformValue("uSun", QVector2D(*view["sun"]))
        for name in ("spin", "orbit", "risen", "dawn", "energy", "quiet", "turn", "gas", "billow"):
            program.setUniformValue1f("u" + name.capitalize(), float(view[name]))
        for name in ("planet", "light", "axis", "east", "south", "a", "b", "eye", "hot", "body", "cool"):
            program.setUniformValue("u" + name.capitalize(), QVector3D(*(float(v) for v in view[name])))
        for name in ("words", "credits", "moon", "moonlet"):
            program.setUniformValue("u" + name.capitalize(), QVector4D(*view[name]))
        for unit, name in enumerate(("uWeather", "uRings", "uNew", "uOld", "uSlab0", "uSlab1", "uSlab2", "uSlab3")):
            program.setUniformValue1i(name, unit)
        images = self._passes(sx, sy, blocks, *textures)
        program.release()
        self._vao.release()
        return images

    def _free(self):
        super()._free()
        for texture in (*self._fixed.values(), *self._covers.values(), *(t for sky in self._skies.values() for t in sky),
                        *([self._empty] if self._empty else [])):
            texture.destroy()
        self._skies.clear()
        self._empty = None
        self._fixed = {}
        self._covers.clear()


_shared = None


def shared_space_renderer():
    """The one GPU renderer, created on first use; None outside a running Qt application."""
    global _shared
    if _shared is None:
        if QGuiApplication.instance() is None:
            return None
        _shared = SpaceRenderer()
    return _shared


def shutdown_space_renderer():
    """Close and forget the shared GPU renderer, if there is one, and every surface's last frame."""
    global _shared
    _ROOMS.clear()
    renderer, _shared = _shared, None
    if renderer is not None:
        renderer.close()


# --- the same picture in NumPy ----------------------------------------------------------------

@lru_cache(maxsize=1)
def _small_weather():
    """The weather at the grid's own detail, 0 to 1."""
    pixels = weather().astype(np.float32) / 255.
    rows, columns = pixels.shape[0] // 4, pixels.shape[1] // 4
    return pixels.reshape(rows, 4, columns, 4, 4).mean(axis=(1, 3))


def _look(texture, u, v, soft=False):
    """Between the pixels of a texture; endless across unless it is a cover (soft), and mirrored down."""
    rows, columns = texture.shape[:2]
    pixels = texture.reshape(-1, texture.shape[2])
    v = 1. - np.abs(np.mod(v, 2.) - 1.)
    x, y = u * columns - .5, np.clip(v * rows - .5, 0., rows - 1.)
    if soft:
        x = np.clip(x, 0., columns - 1.)
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = (x - x0)[..., None].astype(np.float32), (y - y0)[..., None].astype(np.float32)
    if soft:
        fx, fy = fx * fx * (3. - 2. * fx), fy * fy * (3. - 2. * fy)
    x0, y0 = x0.astype(np.int64), y0.astype(np.int64)
    x1, y1 = x0 + 1, np.minimum(y0 + 1, rows - 1)
    x0, x1 = (np.minimum(x1 - 1, columns - 1), np.minimum(x1, columns - 1)) if soft else (x0 % columns, x1 % columns)
    top = pixels[y0 * columns + x0] * (1. - fx) + pixels[y0 * columns + x1] * fx
    foot = pixels[y1 * columns + x0] * (1. - fx) + pixels[y1 * columns + x1] * fx
    return top * (1. - fy) + foot * fy


def _wears(view, u, v):
    colour = _look(view["new"].pixels, u, v, True)
    if view["turn"] < 1.:
        colour = _look(view["old"].pixels, u, v, True) * (1. - view["turn"]) + colour * view["turn"]
    return colour * colour


def _band(r, blur):
    """How much the rings cover at r, how bright they are, and how far out that is, softened by about blur."""
    at = (r - RADIUS_NEAR) / (RADIUS_FAR - RADIUS_NEAR)
    width = np.clip(blur / (RADIUS_FAR - RADIUS_NEAR) * .5, .001, .5)
    sums = _ring_sums()
    low, high = np.clip(at - width, 0., 1.), np.clip(at + width, 0., 1.)
    first, last = (low * 1024).astype(np.int64), np.minimum((high * 1024).astype(np.int64) + 1, 1024)
    lit = (sums[last] - sums[first]) / np.maximum(last - first, 1)[..., None]
    lit = lit * ((at > 0.) & (at < 1.))[..., None]
    return lit[..., 0], lit[..., 1], at


@lru_cache(maxsize=1)
def _ring_sums():
    return np.concatenate((np.zeros((1, 2)), np.cumsum(rings()[0, :, :2] / 255., axis=0)))


def _inside(x, y, box, edge):
    return 1. - smooth(0., edge, np.hypot(np.maximum(np.abs(x - box[0]) - box[2], 0.), np.maximum(np.abs(y - box[1]) - box[3], 0.)))


def _blend(low, high, much):
    return low + (high - low) * (much[..., None] if isinstance(much, np.ndarray) else much)


def _ball(colour, moon, ray, planet, light, b, glow, pixel, hit, disc, veil):
    """One moon, painted into colour; smooth, as the grid is too coarse for its rocks."""
    middle, size = np.float32(moon[:3]), moon[3]
    along = ray @ middle
    off = np.sqrt(np.maximum(middle @ middle - along * along, 0.)) / size
    much = np.where(along > 0., np.clip((1. - off) / np.maximum(pixel * along / LENS / size, 1e-6) + .5, 0., 1.), 0.)
    on = much > 0.
    if not on.any():
        return
    n = ray[on] * (along[on] - np.sqrt(np.maximum(1. - off[on] ** 2, 0.)) * size)[:, None] - middle
    n /= np.linalg.norm(n, axis=1)[:, None]
    from_ = middle - planet
    t = float(from_ @ light)
    dark = float(smooth(.97, 1.03, np.linalg.norm(from_ - light * t))) if t < 0 else 1.
    body = (np.float32([.62, .58, .54]) * .75 + (b + .25) * .25) * .90 * (np.maximum(n @ light, 0.) * dark * 1.3)[:, None] + .05 * glow * .9 + .011
    much = much[on] * np.where(along[on] > hit[on], 1. - disc[on], 1.)
    if float(np.linalg.norm(middle)) > float(np.linalg.norm(planet)):
        much = much * (1. - veil[on])
    colour[on] = _blend(colour[on], body, much)


def space_pixels(view, columns, rows):
    """One frame as a uint8 (rows, columns, 3) array; the shader's maths on a small grid."""
    aspect, pixel = view["w"] / view["h"], 1. / rows
    y, x = np.mgrid[0:rows, 0:columns].astype(np.float32)
    x, y = ((x + .5) / columns - .5) * aspect, (y + .5) / rows - .5
    ray = np.dstack((x, y, np.full_like(x, LENS)))
    ray /= np.linalg.norm(ray, axis=2)[..., None]
    planet, light, axis, east, south, a, b = (np.float32(view[name]) for name in ("planet", "light", "axis", "east", "south", "a", "b"))
    sky_, hot = b + (a - b) * .65, a + (np.float32(WARM) - a) * .74
    clouds = _small_weather()

    gas = np.zeros((rows, columns, 3), np.float32)
    hot_, body_, cool_ = (np.float32(view[name]) for name in ("hot", "body", "cool"))
    eye = view["eye"]
    if view["nebula"] is not None:
        bx, by = .0050 * np.sin(y * 6.3 + view["billow"]), .0050 * np.cos(x * 5.1 - view["billow"])
        for slab, depth, (wave_x, wave_y) in zip(reversed(view["nebula"].small()), reversed(SKY_DEPTHS), ((bx, by), (-bx, -by), (by, bx), (-by, -bx))):
            at_x = x * (1. - eye[2] / depth) + eye[0] * LENS / depth + wave_x
            at_y = y * (1. - eye[2] / depth) + eye[1] * LENS / depth + wave_y
            g = _look(slab, 1. - np.abs(np.mod(at_x / (2. * SKY_HALF[0]) + .5, 2.) - 1.), at_y / (2. * SKY_HALF[1]) + .5)
            gas *= 1. - g[..., 3:]
            gas += g[..., :1] ** 2 * hot_ + g[..., 1:2] ** 2 * body_ + g[..., 2:3] ** 2 * cool_
    thick = np.maximum(gas @ np.float32(LUMA), 1e-5)
    gas = np.maximum(thick[..., None] + (gas - thick[..., None]) * 1.30, 0.) * (.90 * (1. - np.exp(-(thick * view["gas"]) ** 1.22)) / thick)[..., None]
    colour = gas + np.maximum(gas.max(axis=2) - 1., 0.)[..., None] * .14 + np.float32([.0022, .0026, .0045])

    along = ray @ planet
    closest = np.sqrt(np.maximum(planet @ planet - along * along, 0.))
    wide = pixel * float(np.linalg.norm(planet)) / LENS
    disc = np.clip((1. - closest) / wide + .5, 0., 1.)
    edge = ray * along[..., None] - planet
    edge /= np.maximum(np.linalg.norm(edge, axis=2), 1e-6)[..., None]
    from_x, from_y = x - view["sun"][0], y - view["sun"][1]
    to_sun = np.hypot(from_x, from_y)
    forward = np.exp(-to_sun ** 2 / .055) + .30 * np.exp(-to_sun ** 2 / .5)
    beside = edge @ light
    high = np.maximum(closest - 1., 0.)
    air = (sky_ * 1.15 * np.exp(-high / .034)[..., None] + (sky_ + (hot - sky_) * .6) * 1.5 * np.exp(-high / .008)[..., None])
    colour += air * (smooth(-.52, .62, beside) * (.34 + 1.9 * forward) * (1. + .22 * view["energy"]) * (1. - disc))[..., None]

    hit = np.full_like(x, 1e9)
    on = disc > 0.
    if on.any():
        d = ray[on]
        hit[on] = along[on] - np.sqrt(np.maximum(1. - closest[on] ** 2, 0.))
        n = d * hit[on][:, None] - planet
        n /= np.linalg.norm(n, axis=1)[:, None]
        facing, up = np.maximum(-(n * d).sum(axis=1), 0.), n @ axis
        v = np.arccos(np.clip(up, -1., 1.)) / math.pi
        u = (np.arctan2(n @ south, n @ east) + view["spin"]) / math.tau
        there = _look(clouds, u, v)
        row = np.clip((v - .5) * 1.06 + .5 + (there[:, 0] - .5) * .92, .02, .98)
        ground = _wears(view, .5 + .40 * np.sin(math.tau * u + 2.4 * (there[:, 0] - .5)), row)
        ground = _blend(ground, _blend(a, b, .5 + .5 * np.sin(9. * v + 5. * (there[:, 0] - .5))) * .8, .24)
        grey = (ground @ np.float32(LUMA))[:, None]
        ground = np.maximum(grey + (ground - grey) * 1.06, 0.) * (.46 + 1.06 * smooth(.08, .92, there[:, 1]))[:, None]
        ground = _blend(ground, (b * .85 + .10) * (.45 + 1.1 * there[:, 1])[:, None], .55 * there[:, 2])
        sun, slope = n @ light, float(light @ axis)
        slope = math.copysign(max(abs(slope), .02), slope + 1e-5)
        t = -up / slope
        cover, _, _ = _band(np.linalg.norm(n + light * t[:, None], axis=1), np.full_like(t, .012))
        shade = np.where(t > 0., 1. - .82 * cover, 1.)
        for moon in view["moons"]:
            to = np.float32(moon[:3]) - planet - n
            ahead = to @ light
            off = np.linalg.norm(to - light * ahead[:, None], axis=1)
            shade = shade * np.where(ahead > 0., .10 + .90 * smooth(moon[3] * .62, moon[3] * 1.25, off), 1.)
        day = smooth(-.10, .22, sun) * (.16 + .94 * np.maximum(sun, 0.)) * shade
        warm = _blend(hot * np.float32([1.15, .72, .5]), np.ones(3, np.float32), smooth(-.05, .42, sun))
        body = ground * warm * (day * 1.6)[:, None]
        glare = body.max(axis=1)
        body = _blend(body, glare[:, None], .32 * smooth(.45, 1.3, glare)) / (1. + .42 * glare * glare)[:, None]
        heart = .5 + .5 * (n @ np.float32([-.50, -.62, -.60]))
        body += (ground + .04) * ((cool_ + (hot_ - cool_) * .35) * (.30 * heart * heart * min(view["gas"], 2.) * .5)[:, None]
                                  + (.003 + .011 * (.5 - .5 * up))[:, None])
        rim = (1. - facing) ** 3.2
        body = _blend(body, body * .55 + sky_ * (day * .9)[:, None], rim * .75)
        body += (sky_ + (hot - sky_) * .45) * ((1. - facing) ** 9. * smooth(-.42, .5, beside[on]) * (.45 + 2.1 * forward[on]))[:, None]
        colour[on] = _blend(colour[on], body, disc[on])

    tilt = ray @ axis
    tilt = np.where(np.abs(tilt) < 1e-6, 1e-6, tilt)
    cut = float(planet @ axis) / tilt
    q = ray * np.clip(cut, -50., 50.)[..., None] - planet
    r = np.linalg.norm(q, axis=2)
    veil = np.zeros_like(x)
    on = (cut > 0.) & (cut < 50.) & (r > RADIUS_NEAR) & (r < RADIUS_FAR) & ((cut < hit) | (disc < 1.))
    if on.any():
        q, d, cut = q[on], ray[on], cut[on]
        cover, bright, at = _band(r[on], pixel / LENS * cut / np.maximum(np.abs(tilt[on]), .02) * .7)
        t = q @ light
        sunlit = np.where(t < 0., smooth(.965, 1.035, np.linalg.norm(q - light * t[:, None], axis=1)), 1.)
        ice = _blend(_wears(view, .06 + .88 * at, np.full_like(at, .5)), _blend(b, a, at), .45) * .95 + .08
        through = 1.35 * np.maximum(d @ light, 0.) ** 5. * (1. - .55 * cover) + 2.2 * forward[on] * view["dawn"]
        glow = .30 + .62 * abs(float(light @ axis)) + .30 * max(-float(light[2]), 0.) + through
        lit = ice * ((.10 + 1.45 * bright * bright) * 1.07 * (glow * sunlit + .012))[:, None]
        veil[on] = cover * smooth(.12, .40, cut) * np.where(cut < hit[on], 1., 1. - disc[on])
        colour[on] = _blend(colour[on], lit, veil[on])

    for moon in reversed(view["moons"]):
        _ball(colour, moon, ray, planet, light, b, cool_ * view["gas"], pixel, hit, disc, veil)

    core = view["risen"] * (1. - disc) * (1. - .55 * veil)
    flare = view["risen"] * (1. + .16 * view["energy"])
    about = np.arctan2(from_y, from_x)
    rays = np.abs(np.cos(about * 3. + .42)) ** 70. + .55 * np.abs(np.cos(about * 4. + 1.3)) ** 160.
    colour += hot * (9. * core * (1. - smooth(.002, .0135, to_sun)))[..., None]
    colour += (hot + (1. - hot) * .3) * (flare * rays * .030 / (to_sun + .035) * np.exp(-to_sun * 6.5))[..., None]
    colour += (hot + (1. - hot) * .25) * (flare * .0010 / (to_sun ** 2 + .0010))[..., None]
    colour += (hot + (sky_ + .08 - hot) * .62) * (flare * .017 / (to_sun + .02) * np.exp(-to_sun * 7.))[..., None]
    colour += a * (flare * .030 * np.exp(-to_sun * 2.6))[..., None]
    colour += hot * (view["dawn"] * (1. - view["risen"]) * np.exp(-to_sun ** 2 / .010) * np.exp(-np.abs(closest - 1.) / .012) * 2.2)[..., None]

    bright = np.maximum(colour @ np.float32(LUMA), 1e-5)
    shown = np.where(bright < .45, bright, .45 + .55 * (1. - np.exp((.45 - np.maximum(bright, .45)) / .55)))
    quiet = np.maximum(view["quiet"] * _inside(x, y, view["words"], .33), _inside(x, y, view["credits"], .16))
    shown = shown * (CEILING * (1. - np.exp(-.34 * shown ** 1.12 / CEILING)) / shown) ** quiet
    colour = _blend(colour * (shown / bright)[..., None], shown[..., None], smooth(.75, 1.6, bright) * .75 * (1. - quiet))
    colour = shown[..., None] + (colour - shown[..., None]) * (1. + .38 * quiet)[..., None]
    return (np.sqrt(np.clip(colour, 0., 1.)) * 255. + .5).astype(np.uint8)


# --- the room ---------------------------------------------------------------------------------

class Skin:
    """A cover as the planet wears it: a few soft pixels, richer than they were, neither glaring nor black."""

    def __init__(self, key, pixels, first, second):
        pixels = np.asarray(pixels, dtype=np.float32)
        light = float((pixels @ np.float32(LUMA)).mean())
        grey = (pixels @ np.float32(LUMA))[..., None]
        pixels = np.clip(grey + (pixels - grey) * 1.22, 0., 1.)
        pixels = pixels * min(1.5, max(.72, .50 / max(light, .02)))
        # Where the cover is nearly black the song's own two colours take over.
        rows = np.linspace(0., 1., len(pixels), dtype=np.float32)[:, None, None]
        song = _rgb(first) * (1. - rows) + _rgb(second) * rows
        dark = 1. - smooth(.05, .34, (pixels @ np.float32(LUMA)))[..., None]
        self.key, self.pixels = key, np.clip(pixels + song * dark * .62, 0., 1.)


def _rgb(value):
    return np.array([value.redF(), value.greenF(), value.blueF()], dtype=np.float32)


@lru_cache(maxsize=6)
def _skin(data, first, second):
    a, b = QColor.fromRgb(first), QColor.fromRgb(second)
    pixels = cover_texture(data) if data else None
    if pixels is None:
        rows = np.linspace(0., 1., 16, dtype=np.float32)[:, None, None]
        much = .5 + .5 * np.sin(rows * 9. + .6)
        pixels = np.broadcast_to(_rgb(a) * much + _rgb(b) * (1. - much), (16, 16, 3)) * .9
    return Skin((hash(data), first, second), pixels, a, b)


def _linear(value):
    """One of the song's colours as light, lifted so that even a black song has air and a sun."""
    light = _rgb(value) ** 2
    bright = float(light @ np.float32(LUMA))
    return light + (np.float32([.16, .20, .30]) * (1. - bright / .10) if bright < .10 else 0.)


def palette(first, second):
    """What the nebula wears, as light: its hot heart, its walls of dust and the thin gas between them.

    The walls take the song's first colour. The gas takes the second where that is a different one; otherwise a colour
    from across the wheel, on its blue or rose side, because a nebula of one hue is only fog."""
    hue, vivid_, _ = _hsv(first)
    other, strong, _ = _hsv(second)
    vivid_ = .30 + .70 * vivid_
    if _hsv(first)[1] < .10:
        hue, vivid_ = .035, .62             # a grey song: rust and steel, quietly
    gap = abs((other - hue + .5) % 1. - .5)
    # Greens and blues sit against rose, as oxygen does against hydrogen; violets against cyan, the warm ones against blue.
    across = .915 if .24 < hue < .66 else .55 if .66 <= hue < .80 else .585
    own = float(smooth(.08, .16, gap) * smooth(.12, .35, strong))
    own *= 1. - float(smooth(.07, .12, other) * (1. - smooth(.40, .46, other)))        # dim yellow and lime are only olive
    cool = _tone(across, .84, .125) * (1. - own) + _tone(other, .45 + .5 * strong, .125) * own
    # Dim orange is brown; dust that glows leans towards red, as it does in the photographs.
    glow = hue - .34 * hue * float(smooth(0., .06, hue) * (1. - smooth(.11, .24, hue)))
    glow += (.445 - glow) * .75 * float(smooth(.20, .27, hue) * (1. - smooth(.42, .47, hue)))         # and green towards oxygen's teal
    body = _tone(glow, vivid_ * .92, .25)
    hot = (cool / .125 * .30 + body / .25 * .12) * .74 + .33
    return hot, body, cool


def _hsv(value):
    hue, vivid_, bright, _ = value.getHsvF()
    return max(0., hue), vivid_, bright


def _tone(hue, vivid_, bright):
    """A colour as light, at a set brightness whatever its hue; the deepest blues give up a little of their depth."""
    tone = _rgb(QColor.fromHsvF(hue % 1., min(1., vivid_), 1.)) ** 2.2
    tone = tone / float(tone @ np.float32(LUMA)) * bright
    return tone / max(1., float(tone.max()) / 1.5)


class Space:
    """What one painting surface remembers: where its sun stands, the clouds it had before, and its last frame."""

    def __init__(self):
        self.owner = None
        self._target = self._from = self.place = None
        self._glide_at = self._turn_at = -math.inf
        self.skin = self.before = None
        self.nebula, self._sky_at, self._sky_from, self._unpacking = None, -math.inf, 0., None
        self._breath, self._breathed_at = 0., -math.inf
        self._image, self._key, self._made_at = QImage(), None, -math.inf
        self._coming = None

    def belongs_to(self, c):
        owner = self.owner
        return (owner() if isinstance(owner, weakref.ref) else owner) is c

    def stand(self, target, animate, now):
        """Where the sun stands: with the song, or on its way there after a skip."""
        if self.place is None or not animate:
            self._glide_at = -math.inf
        elif abs(target - self._target) > JUMP:
            self._from, self._glide_at = self.place, now
        self._target = target
        since = (now - self._glide_at) / GLIDE
        self.place = target if since >= 1. else self._from + (target - self._from) * _ease(since)
        return self.place

    def dress(self, skin, animate, now):
        """The planet's clouds; another cover's roll in over the ones there. How far they have, 0 to 1."""
        if self.skin is None or not animate:
            self.skin = self.before = skin
            self._turn_at = -math.inf
        elif skin.key[0] != self.skin.key[0]:
            self.before, self.skin, self._turn_at = self.skin, skin, now
        else:
            self.skin = skin        # the song's colours glide by themselves
        turn = min(1., (now - self._turn_at) / FADE)
        return _ease(turn)

    def breathe(self, energy, now):
        """The music's swell, slowed down: a whole nebula brightens and dims, it never blinks with the beat."""
        since, self._breathed_at = now - self._breathed_at, now
        self._breath += (energy - self._breath) * (1. - math.exp(-min(max(since, 0.), 9.) / BREATH))
        return self._breath

    def look_up(self, name, live, now):
        """The nebula of this song and how brightly it shines, 0 to 1. Another song's lights up once the old one has gone out."""
        if self.nebula is None or self.nebula.name != name:
            if not live:
                self.nebula, self._sky_at, self._unpacking = nebula(name), -math.inf, None
                return self.nebula, 1.
            if self._unpacking is None or self._unpacking[0] != name:
                self._unpacking = name, _worker().submit(nebula, name), now
            _, coming, since = self._unpacking
            left = 0. if self.nebula is None else 1. - (now - since) / (FADE * .5)
            if left > 0. or not coming.done():
                return self.nebula, _ease(left)
            self.nebula, self._sky_at, self._unpacking = coming.result(), now, None
        else:
            self._unpacking = None
        return self.nebula, _ease((now - self._sky_at) / FADE)

    def paint(self, p, w, h, c, phase, layout, now=None):
        now = time.monotonic() if now is None else now
        w, h = float(w), float(h)
        animate, live = not getattr(c, "reduced_motion", False), moving(c)
        first, second = vivid(c)
        data = getattr(getattr(c, "track", None), "artwork", b"")
        turn = self.dress(_skin(data if isinstance(data, bytes) else b"", first.rgb(), second.rgb()), animate, now)
        place = self.stand(_place(c), animate, now)
        seconds = float(phase) if animate else 0.
        view = sky(place, seconds, w / h)
        sky_, shines = self.look_up(_which(c), live, now)
        hot, body, cool = palette(first, second)
        energy = self.breathe(swell(c), now)
        view.update(w=w, h=h, a=_linear(first), b=_linear(second), energy=energy, hot=hot, body=body, cool=cool, nebula=sky_,
                    gas=2.3 * shines * (1. - .22 * view["dawn"] - .16 * place) * (1. + .10 * energy), billow=(.10 * seconds) % math.tau,
                    moon=view["moons"][0], moonlet=view["moons"][1], turn=turn, new=self.skin, old=self.before, quiet=1.,
                    words=_box(layout["canvas"], w, h), credits=_box(layout["cover"].united(layout["song"]).united(layout["album"]), w, h))
        transform = p.combinedTransform()
        scale = max(.05, math.hypot(transform.m11(), transform.m12()))
        key = (w, h, round(scale, 3), round(place, 5), round(seconds, 3), round(view["energy"], 2), round(turn, 3),
               self.skin.key, sky_ and sky_.name, round(shines, 3), layout["canvas"].getRect())
        renderer = shared_space_renderer()
        rate = FRAME_RATE if renderer is not None and renderer.available else CPU_RATE
        if self._coming is not None and self._coming.done():
            self._image, self._coming = _picture(self._coming.result()), None
        afresh = self._image.isNull() or not live or key[:3] != self._key[:3]
        if key != self._key and (afresh or now - self._made_at >= .9 / rate):
            image = self._gpu(view, scale)
            if image is not None:
                self._image = image
            elif afresh:
                self._image, self._coming = _picture(space_pixels(view, *_grid(w, h))), None
            elif self._coming is None:
                # NumPy takes a few frames' time over one of these, so it works beside the words, never before them.
                self._coming = _worker().submit(space_pixels, view, *_grid(w, h))
            self._key, self._made_at = key, now
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(QRectF(0, 0, w, h), self._image)
        _paint_stars(p, view, w, h)
        p.restore()

    @staticmethod
    def _gpu(view, scale):
        renderer = shared_space_renderer()
        if renderer is None or not renderer.available:
            return None
        w, h = view["w"], view["h"]
        scale = min(scale, math.sqrt(GPU_PIXELS / (w * h))) * renderer.budget.scale
        columns, rows = max(8, round(w * scale)), max(8, round(h * scale))
        started = time.perf_counter()
        images = renderer.render(view, columns / w, rows / h, [(0, columns, 0, rows)])
        if images is None:
            return None
        # The budget is for every frame on the screen, and only some of them make a new picture.
        renderer.budget.record((time.perf_counter() - started) * 1000 * FRAME_RATE / 60)
        # The renderer reuses its buffer on the next pass, and this picture is shown more than once.
        return QImage(images[0][1].data, columns, rows, columns * 4, QImage.Format.Format_RGB32).copy()


@lru_cache(maxsize=1)
def _worker():
    return ThreadPoolExecutor(1, thread_name_prefix="halo-deep-space")


def _grid(w, h):
    return CPU_COLUMNS, max(8, round(CPU_COLUMNS * h / w))


def _picture(pixels):
    pixels = np.ascontiguousarray(pixels)
    rows, columns = pixels.shape[:2]
    return QImage(pixels.data, columns, rows, columns * 3, QImage.Format.Format_RGB888).copy()


def _ease(value):
    value = max(0., min(1., value))
    return value * value * (3. - 2. * value)


def _place(c):
    duration = getattr(getattr(c, "track", None), "duration", 0) or 0
    return progress(c) if duration > 0 else UNKNOWN


def _which(c):
    """Every song has its own nebula, the same one each time."""
    track = getattr(c, "track", None)
    song = f"{getattr(track, 'title', '')}|{getattr(track, 'artist', '')}"
    return NEBULAS[zlib.crc32(song.encode("utf-8", "replace")) % len(NEBULAS)]


def _box(rect, w, h):
    rect = QRectF(rect)
    return ((rect.center().x() - w / 2) / h, rect.center().y() / h - .5, rect.width() / 2 / h, rect.height() / 2 / h)


@lru_cache(maxsize=48)
def _star_picture(heat, size, great):
    """A star's light as the lens draws it; the great ones have long crossed rays, as telescopes give them."""
    tone = QColor.fromRgbF(*star_colour(heat / 8))
    picture = QPixmap(size, size)
    picture.fill(Qt.GlobalColor.transparent)
    p = QPainter(picture)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    half = size / 2

    def glow(radius, stops):
        light = QRadialGradient(half, half, radius)
        for at, strength, white in stops:
            shade = QColor.fromRgbF(*(v + (1. - v) * white for v in (tone.redF(), tone.greenF(), tone.blueF())), strength)
            light.setColorAt(at, shade)
        return light

    if great:
        p.setBrush(glow(half * .62, ((0., .42, 0.), (.12, .20, 0.), (.40, .05, 0.), (1., 0., 0.))))
        p.drawEllipse(QPointF(half, half), half * .62, half * .62)
        p.setBrush(glow(half, ((0., .95, .8), (.10, .60, .3), (.45, .16, 0.), (1., 0., 0.))))
        for angle, long, thick in ((30, .98, .017), (90, .98, .017), (150, .98, .017), (0, .42, .012)):
            p.save()
            p.translate(half, half)
            p.rotate(angle)
            p.translate(-half, -half)
            p.drawPolygon([QPointF(half - half * long, half), QPointF(half, half - size * thick / 2), QPointF(half + half * long, half),
                           QPointF(half, half + size * thick / 2)])
            p.restore()
        p.setBrush(glow(size * .055, ((0., 1., 1.), (.45, 1., .9), (1., 0., .2))))
        p.drawEllipse(QPointF(half, half), size * .055, size * .055)
    else:
        p.setBrush(glow(half, ((0., 1., .7), (.20, .85, .3), (.42, .22, 0.), (1., 0., 0.))))
        p.drawEllipse(QPointF(half, half), half, half)
    p.end()
    return picture


def _paint_stars(p, view, w, h):
    x, y, bright, heat, depth = _stars()
    eye = view["eye"]
    wide = max(1.3, w / h / 2 + .1)
    # The same drift as the nebula's sheets, each star at its own depth.
    x = (x / 1.3 * wide - eye[0] * LENS / depth) / (1. - eye[2] / depth)
    y = (y - eye[1] * LENS / depth) / (1. - eye[2] / depth)
    ray = np.stack((x, y, np.full_like(x, LENS)), axis=1)
    ray /= np.linalg.norm(ray, axis=1)[:, None]
    along = ray @ view["planet"]
    closest = np.sqrt(np.maximum(view["planet"] @ view["planet"] - along ** 2, 0.))
    great = np.arange(STARS) < GREAT_STARS
    light = smooth(1.004, 1.05, closest) * (.22 + .78 * bright) * (1. - .25 * view["dawn"])
    light *= smooth(.02, .42, np.hypot(x - view["sun"][0], y - view["sun"][1])) * view["risen"] + 1. - view["risen"]
    cut = (view["planet"] @ view["axis"]) / (ray @ view["axis"])
    r = np.linalg.norm(ray * cut[:, None] - view["planet"], axis=1)
    at = (r - RADIUS_NEAR) / (RADIUS_FAR - RADIUS_NEAR)
    seen = (cut > 0) & (at > 0) & (at < 1)
    cover = rings()[0, (np.clip(at, 0., .999) * 1024).astype(int), 0] / 255.
    light *= np.where(seen, 1. - cover, 1.)
    # Behind the words a star is only a point: no rays, and never a big one.
    quiet = np.maximum(_inside(x, y, view["words"], .05), _inside(x, y, view["credits"], .05))
    light *= 1. - .45 * quiet
    light = np.where(great, smooth(.12, .5, light) * light, light)
    size = np.where(great, (.045 + .085 * bright) * (1. - .75 * quiet), .0040 + .0065 * bright) * max(h, 640.)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    for i in np.flatnonzero((light > .03) & (np.abs(x) < w / h / 2 + .07) & (np.abs(y) < .57)):
        rays = bool(great[i] and quiet[i] < .5)
        picture = _star_picture(int(heat[i] * 8.99), 160 if rays else 24, rays)
        half = float(size[i]) if rays else float(min(size[i], .0105 * max(h, 640.)))
        p.setOpacity(float(min(1., light[i])))
        p.drawPixmap(QRectF(x[i] * h + w / 2 - half, (y[i] + .5) * h - half, 2 * half, 2 * half), picture, QRectF(picture.rect()))


_ROOMS = OrderedDict()


def paint_space(p, w, h, c, phase, layout, backdrop=False):
    """Paint the whole room but its words. Every surface that shows it has its own controller or proxy, and so its
    own sun; your Background is not shown here."""
    key = id(c)
    room = _ROOMS.get(key)
    if room is None or not room.belongs_to(c):
        try:
            owner = weakref.ref(c)
        except TypeError:
            owner = c
        room = _ROOMS[key] = Space()
        room.owner = owner
        while len(_ROOMS) > 6:
            _ROOMS.popitem(last=False)
    _ROOMS.move_to_end(key)
    room.paint(p, w, h, c, phase, layout)
