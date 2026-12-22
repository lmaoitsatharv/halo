"""Reflection wallpaper: a picture seen through slow, deep water, behind the lyrics.

What lies under the water is your own Background when that is on, else the
song's cover, else its two colours. One height field does everything: its slope
bends the picture, its broad swells soften and lift it as they pass, and along
one sharp crest the view folds over and the picture's light bunches into a thin
bright crease, as it does on a pool floor. The GPU draws it at display
resolution; without OpenGL 3.3 the same water runs in NumPy on a small grid.
The water keeps the song's own clock: music may lift the swells a little, but
never makes them hurry.
"""
from collections import OrderedDict
from functools import lru_cache
import hashlib
import math
import time
import weakref

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QVector2D, QVector3D, QVector4D
from PySide6.QtOpenGL import QOpenGLTexture

from .backgrounds import DIMMED, EMPTY, OPENING, Plate, _decode_artwork
from .glow_field_gpu import FieldRenderer
from .lyric_rendering import BREAK_BLANK_STYLES, canonical_lyric_style, lyric_presence
from .room_light import FIELD_RATE, moving, vivid


# The swells: direction and tightness (x, y, in radians per screen height), height, radians a second, start.
SWELLS = ((2.9, 1.5, .50, -.40, .4), (-2.1, 3.3, .40, -.34, 1.9), (4.4, -2.6, .27, .44, .6))
# Smaller waves riding on them, stronger in some places than others; these wobble the picture but never haze it.
RIPPLES = ((3.7, 9.3, .046, -.62, 2.9), (-9.5, 5.2, .034, .70, 5.1), (12.4, 8.1, .020, -.85, 1.2),
           (17.9, 7.4, .0120, -.94, 3.7), (-6.8, 23.7, .0078, 1.02, .9), (24.6, -20.3, .0038, -1.18, 2.2),
           (-21.2, -5.9, .0052, .99, 4.4))
BEND = .037           # how far a slope shifts what lies beneath, in screen heights
SWELL_BEND = .34      # the broad swells bend the view less than their height would: the picture stays in place
CREST, CREST_EDGE = .15, .024   # one sharp crest wanders through; its height and how tightly it turns over
DEEP, BUNCHED = .085, .36      # how far down the light gathers under the ripples' curves, and how much of it shows
CREASE = .0026        # the bright line's half width along that crest, in screen heights
NEAR, FAR = .010, .045     # how soft the picture gets as a swell takes it, in screen heights: at first, and at its top
HAZE = .82            # the haziest a swell makes it; the picture is still there
EXPOSED = .33         # the average light a picture settles at; a white cover comes down to it
COVER_LIGHT, CHOSEN_LIGHT = (.40, 1.3), (.40, 1.5)     # how far that may dim or lift a cover, and your own Background
SHOULDER, CEILING = .36, .76    # the brightest light rolls off from the first towards the second
BEHIND_WORDS = .098   # nothing behind sung words is brighter; the whitened words then read at 4.5:1 or better
READABLE = .145       # the song's colours as water, before any picture
DIMMEST = .04         # near-black colours are lifted to this, so their water still shows its swells
RESTING = .6          # styles that keep the lines on screen through a break keep this much of the shade
GPU_PIXELS, CPU_COLUMNS = 1_100_000, 240
GRID = 112, 63        # cells the shader works the waves out for
FADE = 1.15           # seconds for the next picture to come in through the water
STIR = .75            # how hazy the water gets halfway through
WAIT = 1.2            # a new song's cover may come this much later than its name; the last one stays till then
START = 10.           # the water's time as a song's clock starts, also held with motion off
PERIOD = math.tau / .01   # every rate below is a multiple of .01, so the water's time can wrap here unseen
LUMA = (.2126, .7152, .0722)


def ground(value):
    """One of the song's colours as linear light, dim enough for white words and never quite black."""
    colour = QColor(value)
    hue = colour.hsvHueF() * 360.
    if 42. < hue < 80. and colour.hsvSaturationF() > .25:
        # Dark yellow is olive; amber is what gold looks like under water.
        colour = QColor.fromHsvF((hue - .62 * (hue - 34.)) / 360., colour.hsvSaturationF(), colour.valueF())
    linear = np.array([colour.redF(), colour.greenF(), colour.blueF()]) ** 2
    bright = float(linear @ LUMA)
    if bright < DIMMEST:
        # Keep what hue there is; pure black becomes slate.
        linear = linear * (.5 * DIMMEST / max(bright, 1e-4)) if bright > 1e-3 else np.zeros(3)
        slate = np.array([.75, 1., 1.6])
        linear = linear + slate * (DIMMEST - float(linear @ LUMA)) / float(slate @ LUMA)
        bright = float(linear @ LUMA)
    return linear * min(1., READABLE / bright)


# --- what lies under the water -------------------------------------------------------------

@lru_cache(maxsize=4)
def _cover(data):
    """(its own key, the cover), or None when there is none to show."""
    try:
        return hashlib.sha256(data).digest(), _decode_artwork(data)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=4)
def _colours(first, second):
    """Without a picture: the song's first colour, with its second rising from below."""
    a, b = ground(QColor.fromRgb(first)), ground(QColor.fromRgb(second))
    y, x = np.mgrid[0:27, 0:48].astype(np.float32)
    x, y = x / 47. - .5, y / 26. - .5
    low = _smoothstep(-.30, .60, y + .5 * x + .06 * np.sin(4. * x))[..., None]
    pixels = (np.clip(a + (b - a) * low, 0., 1.) ** .5 * 255. + .5).astype(np.uint8)
    pixels = np.ascontiguousarray(pixels)
    return QImage(pixels.data, 48, 27, 48 * 3, QImage.Format.Format_RGB888).copy()


def _filled(key, image, w, h):
    """A picture filling the room from its middle."""
    scale = max(w / image.width(), h / image.height()) * 1.03
    width, height = image.width() * scale, image.height() * scale
    return Plate(key, image, QRectF((w - width) / 2, (h - height) / 2, width, height), QRectF(0, 0, w, h), QColor(0, 0, 0, 0))


def song_plate(c, w, h):
    """The current cover, or the song's two colours when there is no cover that can be shown."""
    data = getattr(getattr(c, "track", None), "artwork", b"")
    cover = _cover(data) if isinstance(data, bytes) and data else None
    if cover is not None:
        return _filled(("cover", cover[0]), cover[1], w, h)
    first, second = vivid(c)
    return _filled(("colours",), _colours(first.rgb(), second.rgb()), w, h)


def _average(plate):
    """The average light of a plate as it is seen, 0 to 1."""
    size = QSize(32, 18)
    small = QImage(size, QImage.Format.Format_RGB32)
    image = plate.image
    if image.width() > 96:
        # Average the picture first; drawing it straight at this size would only pick out a few of its pixels.
        image = image.scaledToWidth(64, Qt.TransformationMode.SmoothTransformation)
    p = QPainter(small)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.scale(size.width() / plate.room.width(), size.height() / plate.room.height())
    p.translate(-plate.room.topLeft())
    plate._replace(image=image).draw(p)
    p.end()
    return float((_rgb(small) ** 2 @ np.float32(LUMA)).mean())


def exposure(plate):
    """How much light the water lets a picture keep: pale ones come down, dark covers come up a little."""
    if plate.key == ("colours",):
        return 1.
    low, high = CHOSEN_LIGHT if plate.chosen else COVER_LIGHT
    return max(low, min(high, EXPOSED / max(.01, _average(plate))))


# --- the water -------------------------------------------------------------------------------

def _add(waves, name):
    """GLSL adding a set of waves to (height), (slope) and (curve): each needs one sine and one cosine for all three."""
    return "\n".join(f"""    turn = dot(w, vec2({x:f}, {y:f})) + {rate:f} * uTime + {start:f};
    lift = {height:f} * sin(turn);
    {name}.height += lift;
    {name}.slope += {height:f} * cos(turn) * vec2({x:f}, {y:f});
    {name}.curve -= lift * vec3({x * x:f}, {x * y:f}, {y * y:f});""" for x, y, height, rate, start in waves)


def _vec(values):
    return f"vec{len(values)}({', '.join(f'{value:f}' for value in values)})"


CURVED = """// The picture halves down to one pixel, so its sizes can be counted (OpenGL 3.3 cannot be asked).
int most(sampler2D picture) {
    ivec2 size = textureSize(picture, 0);
    return int(floor(log2(float(max(size.x, size.y)))));
}
// A picture at one of its sizes, curved smoothly through its pixels: never a visible square, however far it is enlarged.
vec3 curved(sampler2D picture, vec2 at, int level) {
    vec2 size = vec2(textureSize(picture, level)), x = at * size - .5, f = fract(x);
    x -= f;
    vec2 g = 1. - f, a = g * g * g / 6., b = 2. / 3. - f * f * (1. - .5 * f), d = f * f * f / 6., low = a + b, up = 1. - low;
    vec2 first = (x - .5 + b / low) / size, second = (x + 1.5 + d / up) / size;
    float l = float(level);
    return low.y * (low.x * textureLod(picture, first, l).rgb + up.x * textureLod(picture, vec2(second.x, first.y), l).rgb)
         + up.y * (low.x * textureLod(picture, vec2(first.x, second.y), l).rgb + up.x * textureLod(picture, second, l).rgb);
}
// The same softened to about this many of its own pixels.
vec3 softened(sampler2D picture, vec2 at, float pixels) {
    return curved(picture, at, clamp(int(floor(log2(pixels) + .5)), 0, most(picture)));
}"""

# The waves are smooth, and so is what a swell leaves of a picture. They are worked out at the corners of a grid and
# the pixels between share them: a small part of the work of doing it for every pixel.
VERTEX = f"""#version 330 core
uniform vec2 uSize;
uniform float uTime, uHeave;
const float BEND = {BEND:f};
out vec4 vSlope;   // the slope without the crest's; the swells' height; how much of the crest is there
out vec4 vCurve;   // how the water curves; how sharply the crest's light is focused
out vec3 vCrest;   // the crest's value and that value's slope
out vec3 vNew, vOld;   // the pictures at their haziest
uniform sampler2D uNew, uOld;
uniform vec4 uNewAt, uOldAt;
{CURVED}
// A stretch of water: how high it stands, which way it slopes and how it curves (across, both, down).
struct Waves {{ float height; vec2 slope; vec3 curve; }};

vec2 drift(vec2 p) {{
    return p + .10 * vec2(sin(2.3 * p.y + .13 * uTime), sin(1.9 * p.x - .11 * uTime + 1.3));
}}
Waves swells(vec2 w) {{
    Waves all = Waves(0., vec2(0.), vec3(0.));
    float turn, lift;
{_add(SWELLS, "all")}
    return all;
}}
// The small waves run on warped water, so they never line up into a net, and are stronger in some places than others.
Waves ripples(vec2 w) {{
    float much = .45 + 1.15 * smoothstep(-.3, .9, sin(1.9 * w.x - 1.3 * w.y + .23 * uTime + .8));
    w += vec2(.062 * sin(4.7 * w.y + 1.9 * w.x + .19 * uTime) + .021 * sin(11.3 * w.y - .31 * uTime),
              .058 * sin(4.1 * w.x - 2.3 * w.y - .16 * uTime + 2.) + .019 * sin(9.7 * w.x + .27 * uTime));
    Waves all = Waves(0., vec2(0.), vec3(0.));
    float turn, lift;
{_add(RIPPLES, "all")}
    all.slope *= much;
    all.curve *= much;
    return all;
}}
// The sharp crest follows the line where the first value passes zero; the others are that value's slope.
vec3 crest(vec2 w) {{
    float a = 2.3 * w.x + .21 * uTime, b = 4.1 * w.x - .33 * uTime + 1., c = 7. * w.y + 2. * w.x - .27 * uTime;
    return vec3(1.8 * w.y - .3 * w.x + .42 * sin(a) + .22 * sin(b) + .17 * sin(c) - .30 - .55 * sin(.08 * uTime + .4),
                -.3 + .966 * cos(a) + .902 * cos(b) + .34 * cos(c), 1.8 + 1.19 * cos(c));
}}
// It comes and goes along that line.
float reach(vec2 w) {{ return smoothstep(-.25, .85, sin(1.7 * w.x + .8 * w.y - .19 * uTime + 1.1)); }}

void main() {{
    const vec2 CORNERS[6] = vec2[6](vec2(0., 0.), vec2(1., 0.), vec2(0., 1.), vec2(0., 1.), vec2(1., 0.), vec2(1., 1.));
    int cell = gl_VertexID / 6;
    vec2 at = (vec2(cell % {GRID[0]}, cell / {GRID[0]}) + CORNERS[gl_VertexID % 6]) / vec2({GRID[0]}., {GRID[1]}.);
    gl_Position = vec4(at * 2. - 1., 0., 1.);
    vec2 w = drift((at - .5) * vec2(uSize.x / uSize.y, 1.));
    Waves broad = swells(w), small = ripples(w);
    float lifted = 1. + .16 * uHeave;
    vSlope = vec4({SWELL_BEND:f} * lifted * broad.slope + small.slope, lifted * broad.height, reach(w));
    vCurve = vec4({SWELL_BEND:f} * broad.curve + small.curve, .5 + .5 * sin(5.3 * w.x - 2.1 * w.y + .37 * uTime));
    vCrest = crest(w);
    vec2 s = at + BEND * vSlope.xy / vec2(uSize.x / uSize.y, 1.);
    vNew = softened(uNew, (s - uNewAt.xy) / uNewAt.zw, {FAR:f} * float(textureSize(uNew, 0).y) / uNewAt.w);
    vOld = softened(uOld, (s - uOldAt.xy) / uOldAt.zw, {FAR:f} * float(textureSize(uOld, 0).y) / uOldAt.w);
}}"""

FRAGMENT = f"""#version 330 core
out vec4 frag;
in vec4 vSlope, vCurve;
in vec3 vCrest, vNew, vOld;
uniform vec2 uSize, uOrigin, uScale;
uniform float uTime, uQuiet, uTurn, uStir, uLight;
uniform vec3 uA, uB;     // the song's colours, linear and dim: the water's own
uniform vec4 uWords;  // where the words are: centre and reach, in screen heights
uniform sampler2D uNew, uOld;       // the picture, and the one it is taking over from
uniform vec4 uNewAt, uOldAt;        // where each lies in the room, 0 to 1
uniform vec4 uNewWash, uOldWash;    // its colour wash
uniform vec2 uNewShade, uOldShade;  // its dimming and its edge shading
const float BEND = {BEND:f}, CREASE = {CREASE:f};
const vec3 LUMA = {_vec(LUMA)};

{CURVED}
// What the room would show at s (0 to 1 across it) without any water: the picture, its wash, dimming and shading.
vec3 under(sampler2D picture, vec4 lies, vec4 wash, vec2 shade, vec3 haziest, vec2 s, float haze) {{
    vec2 at = (s - lies.xy) / lies.zw, room = vec2(uSize.x / uSize.y, 1.);
    vec3 colour = texture(picture, at).rgb;
    float pixels = float(textureSize(picture, 0).y) / lies.w;       // the picture's own, down the room
    float grown = smoothstep(1.1, 1.9, uSize.y * uScale.y / pixels);
    // Enlarged pictures lose their squares, then get back a little of the edge that costs. A swell softens any picture.
    if (grown > 0. || haze > .004) {{
        vec3 near = softened(picture, at, {NEAR:f} * pixels);
        if (grown > 0. && haze < .5) {{
            vec3 smooth_ = curved(picture, at, 0);
            colour = mix(colour, clamp(smooth_ + .38 * (smooth_ - near), 0., 1.), grown);
        }}
        colour = mix(mix(colour, near, smoothstep(0., .5, haze)), haziest, smoothstep(.35, 1., haze));
    }}
    // Beside a picture that doesn't fill the room there is only dark.
    vec2 edge = min(at, 1. - at) * lies.zw * room;
    if (lies.x <= 0. && lies.x + lies.z >= 1.) edge.x = 1.;
    if (lies.y <= 0. && lies.y + lies.w >= 1.) edge.y = 1.;
    float soft = 1. / (uSize.y * uScale.y) + .03 * haze;
    colour = mix({_vec([EMPTY.redF(), EMPTY.greenF(), EMPTY.blueF()])}, colour, smoothstep(-soft, soft, min(edge.x, edge.y)));
    colour = mix(mix(colour, wash.rgb, wash.a), {_vec([value / 255. for value in DIMMED])}, shade.x);
    float out_ = length((s - .5) * room) / (.7 * max(room.x, 1.));
    return colour * (1. - shade.y * (out_ < .48 ? 22. * out_ / .48 : mix(22., 220., min(1., (out_ - .48) / .52))) / 255.);
}}

float rolled(float light, float from, float most) {{
    return light < from ? light : from + (most - from) * (1. - exp((from - light) / (most - from)));
}}

void main() {{
    float aspect = uSize.x / uSize.y;
    vec2 p = (uOrigin + gl_FragCoord.xy / uScale) / uSize.y - vec2(.5 * aspect, .5);
    // Looking down through the slope, what lies at q shows at p.
    float high = vSlope.z, comes = vSlope.w;
    vec2 slope = vSlope.xy - {CREST:f} * comes * vCrest.x / sqrt(vCrest.x * vCrest.x + {CREST_EDGE ** 2:f}) * vCrest.yz;
    vec2 s = (p + BEND * slope) / vec2(aspect, 1.) + .5;

    float haze = max({HAZE:f} * smoothstep(-.12, .80, high), uStir);
    vec3 seen = under(uNew, uNewAt, uNewWash, uNewShade, vNew, s, haze);
    if (uTurn < 1.) seen = mix(under(uOld, uOldAt, uOldWash, uOldShade, vOld, s, haze), seen, uTurn);
    vec3 colour = seen * seen * uLight;      // light and its square root stand in for the screen's own curve

    // The song's second colour rises from below in the water itself; a swell carries that colour and catches the light.
    vec2 c = p + 3. * BEND * slope;
    vec3 water = mix(uA, uB, smoothstep(-.30, .60, c.y + .30 * c.x + .07 * sin(2.4 * c.x - .17 * uTime)));
    vec3 own = colour;
    colour = colour * mix(.74, 1.10, smoothstep(-.45, .85, high)) + water * (.05 + .32 * haze * haze);
    // Slopes turned to the light are a little brighter: that shows the ripples over plain colour. And curved water is
    // a lens: under a crest light spreads out, under a trough it gathers.
    colour *= 1. + .26 * clamp(dot(slope, vec2(-.45, -.75)), -.8, .8);
    vec3 curve = vCurve.xyz;
    float area = (1. + {DEEP:f} * curve.x) * (1. + {DEEP:f} * curve.z) - {DEEP ** 2:f} * curve.y * curve.y;
    float gathered = 1.044 / sqrt(area * area + .09) - 1.;
    colour += (colour + .12 * water) * {BUNCHED:f} * gathered * (gathered < 0. ? .8 : 1.);

    // Along the crest the view folds over and its light bunches: a thin line inside a soft glow, brighter below.
    float away = vCrest.x / max(length(vCrest.yz), 1e-4);
    // Its brightness and width change along its length, as the water's focus does.
    float focus = vCurve.w;
    float off_line = away / (CREASE * (1. + 1.8 * (1. - focus))), line = (.30 + .45 * focus) / (1. + off_line * off_line);
    float crease = comes * (line + .16 * exp(-abs(away) / (away > 0. ? .085 : .035)));
    colour += (1.5 * own + 1.5 * water + .07) * crease;

    colour = max(colour, 0.) * (1. - .34 * smoothstep(.45, 1.15, length(p * vec2(.95, 1.05))));
    // Its light as an eye would weigh it (near enough the screen's own curve, which the squares above are not).
    float light = max(dot(colour * (.35 + .65 * sqrt(colour)), LUMA), 1e-5);
    float shown = rolled(light, {SHOULDER:f}, {CEILING:f});
    // Behind sung words nothing gets past a set brightness, so dark pictures stay and only bright ones are shaded.
    vec2 off = (p - uWords.xy) / uWords.zw;
    float quiet = uQuiet * (1. - smoothstep(.70, 2.10, length(off)));
    shown = mix(shown, {BEHIND_WORDS:f} * (1. - exp(-shown / {BEHIND_WORDS:f})), quiet);
    colour *= pow(shown / light, .83);
    // Half a step of noise breaks up banding in the dark gradients.
    float grain = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - .5;
    frag = vec4(sqrt(clamp(colour, 0., 1.)) + grain / 255., 1.);
}}"""

class WaterRenderer(FieldRenderer):
    """The water on the GPU, sharing the light field's context handling, read back and fallback."""

    label = "Halo water"
    vertex, vertices = VERTEX, 6 * GRID[0] * GRID[1]
    fragment = FRAGMENT
    max_targets = 3
    PICTURES = 6

    def __init__(self):
        self._pictures = OrderedDict()      # by picture; a video's frames take turns in one texture
        super().__init__()

    def _picture(self, plate):
        key = ("video", plate.key) if plate.video else plate.image.cacheKey()
        texture, shown, size = self._pictures.get(key, (None, None, None))
        if shown != plate.image.cacheKey():
            image = plate.image.convertToFormat(QImage.Format.Format_RGBA8888)
            if texture is not None and size != image.size():
                texture.destroy()
                texture = None
            if texture is None:
                texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
                texture.setFormat(QOpenGLTexture.TextureFormat.RGBA8_UNorm)
                texture.setSize(image.width(), image.height())
                texture.setMipLevels(texture.maximumMipLevels())
                texture.allocateStorage(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8)
                texture.setMinMagFilters(QOpenGLTexture.Filter.LinearMipMapLinear, QOpenGLTexture.Filter.Linear)
                texture.setWrapMode(QOpenGLTexture.WrapMode.MirroredRepeat)
            texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8, image.constBits())
            self._pictures[key] = texture, plate.image.cacheKey(), image.size()
        self._pictures.move_to_end(key)
        while len(self._pictures) > self.PICTURES:
            self._pictures.popitem(last=False)[1][0].destroy()
        return texture

    def _draw(self, view, sx, sy, blocks):
        self._vao.bind()
        program = self._program
        program.bind()
        program.setUniformValue("uSize", QVector2D(view["w"], view["h"]))
        program.setUniformValue("uScale", QVector2D(sx, sy))
        for name in ("time", "heave", "quiet", "turn", "stir", "light"):
            program.setUniformValue1f("u" + name.capitalize(), float(view[name]))
        program.setUniformValue("uA", QVector3D(*view["a"]))
        program.setUniformValue("uB", QVector3D(*view["b"]))
        program.setUniformValue("uWords", QVector4D(*view["words"]))
        pictures = []
        for unit, (name, plate) in enumerate((("New", view["new"]), ("Old", view["old"] or view["new"]))):
            program.setUniformValue1i("u" + name, unit)
            program.setUniformValue(f"u{name}At", QVector4D(*_lies(plate)))
            program.setUniformValue(f"u{name}Wash", QVector4D(*plate.tint.getRgbF()))
            program.setUniformValue(f"u{name}Shade", QVector2D(plate.dim, plate.vignette))
            pictures.append(self._picture(plate))
        images = self._passes(sx, sy, blocks, *pictures)
        program.release()
        self._vao.release()
        return images

    def _free(self):
        super()._free()
        for texture, _, _ in self._pictures.values():
            texture.destroy()
        self._pictures.clear()


def _lies(plate):
    """Where a plate's picture lies in its room: left, top, width and height, each 0 to 1."""
    room, place = plate.room, plate.place
    return ((place.x() - room.x()) / room.width(), (place.y() - room.y()) / room.height(),
            place.width() / room.width(), place.height() / room.height())


_shared = None


def shared_water_renderer():
    """The one GPU renderer, created on first use; None outside a running Qt application."""
    global _shared
    if _shared is None:
        if QGuiApplication.instance() is None:
            return None
        _shared = WaterRenderer()
    return _shared


def shutdown_water_renderer():
    """Close and forget the shared GPU renderer, if there is one, and every surface's last frame."""
    global _shared
    _ROOMS.clear()
    renderer, _shared = _shared, None
    if renderer is not None:
        renderer.close()


# --- the same water in NumPy -------------------------------------------------------------

def _smoothstep(low, high, value):
    value = np.clip((value - low) / (high - low), 0., 1.)
    return value * value * (3. - 2. * value)


def _waves(x, y, time_, waves):
    """(height, slope across, slope down, curve across, both, down) of a set of waves."""
    height = across = down = curve_x = curve_both = curve_y = 0.
    for kx, ky, tall, rate, start in waves:
        turn = kx * x + ky * y + (rate * time_ + start)
        lift, fall = tall * np.sin(turn), tall * np.cos(turn)
        height, across, down = height + lift, across + kx * fall, down + ky * fall
        curve_x, curve_both, curve_y = curve_x - kx * kx * lift, curve_both - kx * ky * lift, curve_y - ky * ky * lift
    return height, across, down, curve_x, curve_both, curve_y


def _rgb(image):
    """A QImage as a float array (rows, columns, 3), 0 to 1."""
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, :image.width() * 3].reshape(image.height(), image.width(), 3).astype(np.float32) / 255.


class _Softened:
    """The last few pictures at the grid's own detail, and as a swell leaves them."""

    def __init__(self):
        self._kept = OrderedDict()

    def get(self, plate):
        _, _, wide, tall = _lies(plate)
        columns = min(plate.image.width(), max(8, round(CPU_COLUMNS * 1.25 * wide)))
        key = plate.image.cacheKey(), columns
        if key not in self._kept:
            smooth = Qt.TransformationMode.SmoothTransformation
            sharp = plate.image.scaledToWidth(columns, smooth)
            soft = sharp.scaledToWidth(max(6, round(columns / 12)), smooth).scaledToWidth(
                max(12, round(columns / 3)), smooth).scaledToWidth(columns, smooth)
            self._kept[key] = _rgb(sharp), _rgb(soft)
        self._kept.move_to_end(key)
        while len(self._kept) > 3:
            self._kept.popitem(last=False)
        return self._kept[key]


_softened = _Softened()


def _look_up(texture, u, v, smooth=True):
    """Bilinear, mirrored past the picture's edges; the nearest pixel will do for a texture that is soft already."""
    height, width = texture.shape[:2]
    pixels = texture.reshape(-1, 3)
    u, v = 1. - np.abs(np.mod(u, 2.) - 1.), 1. - np.abs(np.mod(v, 2.) - 1.)
    if not smooth:
        return pixels.take((v * (height - .01)).astype(np.int32) * width + (u * (width - .01)).astype(np.int32), axis=0)
    fx, fy = np.clip(u * width - .5, 0., width - 1.001), np.clip(v * height - .5, 0., height - 1.001)
    x0, y0 = fx.astype(np.int32), fy.astype(np.int32)
    wx, wy = (fx - x0)[..., None], (fy - y0)[..., None]
    at = y0 * width + x0
    top, bottom = pixels.take(at, axis=0), pixels.take(at + width, axis=0)
    top += (pixels.take(at + 1, axis=0) - top) * wx
    bottom += (pixels.take(at + width + 1, axis=0) - bottom) * wx
    return top + (bottom - top) * wy


def _under(plate, u, v, haze, aspect, rows):
    left, top, wide, tall = _lies(plate)
    at_x, at_y = (u - left) / wide, (v - top) / tall
    sharp, soft = _softened.get(plate)
    haze = haze[..., None]
    colour = _look_up(sharp, at_x, at_y) * (1. - haze) + _look_up(soft, at_x, at_y, False) * haze
    if left > 0. or left + wide < 1. or top > 0. or top + tall < 1.:
        edge = np.ones_like(u)
        if left > 0. or left + wide < 1.:
            edge = np.minimum(edge, np.minimum(at_x, 1. - at_x) * wide * aspect)
        if top > 0. or top + tall < 1.:
            edge = np.minimum(edge, np.minimum(at_y, 1. - at_y) * tall)
        inside = _smoothstep(-1. / rows, 1. / rows, edge)[..., None]
        colour = np.float32([EMPTY.redF(), EMPTY.greenF(), EMPTY.blueF()]) * (1. - inside) + colour * inside
    *wash, strength = plate.tint.getRgbF()
    if strength:
        colour = colour * (1. - strength) + np.float32(wash) * strength
    if plate.dim:
        colour = colour * (1. - plate.dim) + np.float32(DIMMED) / 255. * plate.dim
    if plate.vignette:
        out = np.hypot((u - .5) * aspect, v - .5) / (.7 * max(aspect, 1.))
        dark = np.where(out < .48, 22. * out / .48, 22. + 198. * np.minimum(1., (out - .48) / .52)) / 255.
        colour = colour * (1. - plate.vignette * dark)[..., None]
    return colour


def _rolled(light, start, most):
    return np.where(light < start, light, start + (most - start) * (1. - np.exp((start - np.maximum(light, start)) / (most - start))))


def water_pixels(view, columns, rows):
    """One frame of the water as a uint8 (rows, columns, 3) array; the shader's maths on a small grid."""
    aspect, time_ = view["w"] / view["h"], view["time"]
    y, x = np.mgrid[0:rows, 0:columns].astype(np.float32)
    x, y = (x + .5) / columns * aspect - .5 * aspect, (y + .5) / rows - .5
    wx = x + .10 * np.sin(2.3 * y + .13 * time_)
    wy = y + .10 * np.sin(1.9 * x - .11 * time_ + 1.3)
    heave = 1. + .16 * view["heave"]
    high, *broad = _waves(wx, wy, time_, SWELLS)
    high = high * heave
    ruffled = .45 + 1.15 * _smoothstep(-.3, .9, np.sin(1.9 * wx - 1.3 * wy + .23 * time_ + .8))
    loose_x = wx + .062 * np.sin(4.7 * wy + 1.9 * wx + .19 * time_) + .021 * np.sin(11.3 * wy - .31 * time_)
    loose_y = wy + .058 * np.sin(4.1 * wx - 2.3 * wy - .16 * time_ + 2.) + .019 * np.sin(9.7 * wx + .27 * time_)
    _, *small = _waves(loose_x, loose_y, time_, RIPPLES)
    first, second, third = 2.3 * wx + .21 * time_, 4.1 * wx - .33 * time_ + 1., 7. * wy + 2. * wx - .27 * time_
    crest = (1.8 * wy - .3 * wx + .42 * np.sin(first) + .22 * np.sin(second) + .17 * np.sin(third)
             - .30 - .55 * math.sin(.08 * time_ + .4))
    across = np.cos(third)
    crest_x, crest_y = -.3 + .966 * np.cos(first) + .902 * np.cos(second) + .34 * across, 1.8 + 1.19 * across
    reach = _smoothstep(-.25, .85, np.sin(1.7 * wx + .8 * wy - .19 * time_ + 1.1))
    turned = CREST * reach * crest / np.sqrt(crest * crest + CREST_EDGE ** 2)
    slope_x = SWELL_BEND * heave * broad[0] + ruffled * small[0] - turned * crest_x
    slope_y = SWELL_BEND * heave * broad[1] + ruffled * small[1] - turned * crest_y

    haze = np.maximum(HAZE * _smoothstep(-.12, .80, high), view["stir"])
    u, v = (x + BEND * slope_x) / aspect + .5, y + BEND * slope_y + .5
    seen = _under(view["new"], u, v, haze, aspect, rows)
    if view["turn"] < 1.:
        seen = _under(view["old"], u, v, haze, aspect, rows) * (1. - view["turn"]) + seen * view["turn"]
    colour = own = seen * seen * view["light"]

    cx, cy = x + 3. * BEND * slope_x, y + 3. * BEND * slope_y
    low = _smoothstep(-.30, .60, cy + .30 * cx + .07 * np.sin(2.4 * cx - .17 * time_))[..., None]
    first, second = np.float32(view["a"]), np.float32(view["b"])
    water = first + (second - first) * low
    colour = colour * (.74 + .36 * _smoothstep(-.45, .85, high))[..., None] + water * (.05 + .32 * haze * haze)[..., None]
    colour *= (1. + .26 * np.clip(-.45 * slope_x - .75 * slope_y, -.8, .8))[..., None]
    curve_x, curve_both, curve_y = (SWELL_BEND * wide + ruffled * fine for wide, fine in zip(broad[2:], small[2:]))
    area = (1. + DEEP * curve_x) * (1. + DEEP * curve_y) - DEEP ** 2 * curve_both * curve_both
    gathered = 1.044 / np.sqrt(area * area + .09) - 1.
    colour = colour + (colour + .12 * water) * (BUNCHED * gathered * np.where(gathered < 0., .8, 1.))[..., None]

    away = crest / np.maximum(np.hypot(crest_x, crest_y), 1e-4)
    focus = .5 + .5 * np.sin(5.3 * wx - 2.1 * wy + .37 * time_)
    # No thinner than the grid can hold; what it gains in width it gives up in brightness.
    width = CREASE * (1. + 1.8 * (1. - focus))
    drawn = np.maximum(width, .8 / rows)
    line = (.30 + .45 * focus) * (width / drawn) / (1. + (away / drawn) ** 2)
    crease = reach * (line + .16 * np.exp(-np.abs(away) / np.where(away > 0., .085, .035)))
    colour = colour + (1.5 * own + 1.5 * water + .07) * crease[..., None]

    colour *= (1. - .34 * _smoothstep(.45, 1.15, np.hypot(x * .95, y * 1.05)))[..., None]
    colour = np.maximum(colour, 0.)
    light = np.maximum((colour * (.35 + .65 * np.sqrt(colour))) @ np.float32(LUMA), 1e-5)
    shown = _rolled(light, SHOULDER, CEILING)
    centre_x, centre_y, reach_x, reach_y = view["words"]
    off = np.hypot((x - centre_x) / reach_x, (y - centre_y) / reach_y)
    quiet = view["quiet"] * (1. - _smoothstep(.70, 2.10, off))
    shown = shown * (1. - quiet) + BEHIND_WORDS * (1. - np.exp(-shown / BEHIND_WORDS)) * quiet
    colour *= ((shown / light) ** .83)[..., None]
    return (np.sqrt(np.clip(colour, 0., 1.)) * 255. + .5).astype(np.uint8)


# --- the room ------------------------------------------------------------------------------

class Water:
    """What one painting surface remembers: the picture under its water, the one before it, and its last frame."""

    def __init__(self):
        self.owner = None       # whose surface this is, so another's never carries on from its picture
        self.plate = self.before = None
        self._light = self._light_before = 1.
        self._metered = None
        self._started = -math.inf
        self._stirred = 0.
        self._missing_since = None
        self._key = None
        self._image = QImage()
        self._made_at = -math.inf

    def belongs_to(self, c):
        owner = self.owner
        return (owner() if isinstance(owner, weakref.ref) else owner) is c

    # The picture

    def _turn(self, now):
        """How far the picture has taken over from the last one, and how hazy that leaves the water."""
        if self.before is None:
            return 1., 0.
        since = max(0., now - self._started) / FADE
        turn = _ease(since)
        # Picking up from a change that was still under way, the haze starts from where that one had it.
        return turn, max(STIR * 4. * turn * (1. - turn), self._stirred * (1. - _ease(since * 2.)))

    def light(self, now):
        turn, _ = self._turn(now)
        return self._light_before + (self._light - self._light_before) * turn

    def _flattened(self, now):
        """What lies under the water at this moment, as one picture."""
        turn, _ = self._turn(now)
        if self.before is None:
            return self.plate
        room = self.plate.room
        scale = min(1., 1280. / max(room.width(), room.height()))
        image = QImage(max(2, round(room.width() * scale)), max(2, round(room.height() * scale)), QImage.Format.Format_RGB32)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.scale(image.width() / room.width(), image.height() / room.height())
        p.translate(-room.topLeft())
        self.before.draw(p)
        layer = QImage(image.size(), QImage.Format.Format_RGB32)
        q = QPainter(layer)
        q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        q.setTransform(p.transform())
        self.plate.draw(q)
        q.end()
        p.setOpacity(turn)
        p.drawImage(room, layer)
        p.end()
        return Plate(("on its way", image.cacheKey()), image, QRectF(room), QRectF(room), QColor(0, 0, 0, 0))

    def show(self, plate, animate, now):
        """Put this picture under the water; a different one comes in from whatever is on screen."""
        old = self.plate
        if old is not None and animate and plate.key != old.key:
            _, stirred = self._turn(now)
            light, flat = self.light(now), self._flattened(now)
            self.before, self._light_before, self._stirred, self._started = flat, light, stirred, now
        elif not animate or now - self._started >= FADE:
            self.before = None
        if self.before is not None and self.before.room != plate.room:
            # The window changed size on the way.
            fitted = self.before
            x, y, wide, tall = _lies(fitted)
            room = plate.room
            self.before = fitted._replace(room=QRectF(room), place=QRectF(
                room.x() + x * room.width(), room.y() + y * room.height(), wide * room.width(), tall * room.height()))
        # A video is metered twice a second and its light glides; anything else once.
        meter = (plate.key, plate.dim, plate.tint.rgba(), plate.vignette, round(plate.room.width() / plate.room.height(), 2),
                 int(now * 2) if plate.video else plate.image.cacheKey())
        if meter != self._metered:
            wanted = exposure(plate)
            same = plate.video and self._metered is not None and self._metered[0] == plate.key
            self._light = self._light + (wanted - self._light) * .25 if same else wanted
            self._metered = meter
        self.plate = plate

    def _choose(self, c, w, h, backdrop, animate, now):
        """Your own Background when it is on, else the song's cover, else the song's colours."""
        if isinstance(backdrop, Plate):
            self._missing_since = None
            return backdrop
        if backdrop is OPENING and self.plate is not None:
            return self._kept(w, h)     # a video about to start: hold what is there
        plate = song_plate(c, w, h)
        waits = (animate and plate.key == ("colours",) and self.plate is not None and self.plate.key[0] == "cover"
                 and getattr(getattr(c, "track", None), "connected", False))
        if not waits:
            self._missing_since = None
            return plate
        # Players name the next song before they have its cover.
        if self._missing_since is None:
            self._missing_since = now
        return self._kept(w, h) if now - self._missing_since < WAIT else plate

    def _kept(self, w, h):
        plate = self.plate
        if plate.room.width() == w and plate.room.height() == h:
            return plate
        return _filled(plate.key, plate.image, w, h)._replace(tint=plate.tint, dim=plate.dim, vignette=plate.vignette,
                                                              chosen=plate.chosen)

    # The frame

    def paint(self, p, w, h, c, phase, canvas, backdrop=None, now=None):
        now = time.monotonic() if now is None else now
        live, animate = moving(c), not getattr(c, "reduced_motion", False)
        w, h = float(w), float(h)
        self.show(self._choose(c, w, h, backdrop, animate, now), animate, now)
        first, second = vivid(c)
        turn, stir = self._turn(now)
        view = dict(w=w, h=h, time=(float(phase) + START) % PERIOD, new=self.plate, old=self.before, turn=turn, stir=stir,
                    light=self.light(now), a=ground(first), b=ground(second),
                    heave=float(getattr(getattr(c, "tide", None), "heave", 0.) or 0.) if live else 0.)
        view["quiet"], view["words"] = _words(c, canvas, w, h)
        transform = p.combinedTransform()
        scale = max(.05, math.hypot(transform.m11(), transform.m12()))
        key = (self.plate.key, first.rgb(), second.rgb(), w, h, round(scale, 3), view["words"], self.plate.image.cacheKey(),
               _lies(self.plate), self.plate.dim, self.plate.vignette, self.plate.tint.rgba(), round(view["quiet"], 2),
               round(turn, 3), round(view["light"], 3), round(view["heave"], 2), round(view["time"], 3))
        if key != self._key or self._image.isNull():
            started = time.perf_counter()
            image = self._gpu(view, scale, live)
            if image is None:
                self._cpu(view, key, now, live)
            else:
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(QRectF(0, 0, w, h), image)
                shared_water_renderer().budget.record((time.perf_counter() - started) * 1000)
                self._key, self._image = (None, QImage()) if live else (key, image)
                return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(QRectF(0, 0, w, h), self._image)

    @staticmethod
    def _gpu(view, scale, live):
        renderer = shared_water_renderer()
        if renderer is None or not renderer.available:
            return None
        w, h = view["w"], view["h"]
        scale = min(scale, math.sqrt(GPU_PIXELS / (w * h))) * renderer.budget.scale
        columns, rows = max(8, round(w * scale)), max(8, round(h * scale))
        images = renderer.render(view, columns / w, rows / h, [(0, columns, 0, rows)])
        if images is None:
            return None
        _, pixels = images[0]
        # The renderer reuses its buffer on the next pass: a frame that will be shown again needs its own copy.
        image = QImage(pixels.data, columns, rows, columns * 4, QImage.Format.Format_RGB32)
        return image if live else image.copy()

    def _cpu(self, view, key, now, live):
        # Between updates the last frame stands in, but only for a small step of the same water.
        if (live and self._key is not None and key[:7] == self._key[:7] and abs(key[-1] - self._key[-1]) < .1
                and now - self._made_at < 1 / FIELD_RATE):
            return
        rows = max(8, round(CPU_COLUMNS * view["h"] / view["w"]))
        pixels = np.ascontiguousarray(water_pixels(view, CPU_COLUMNS, rows))
        self._image = QImage(pixels.data, CPU_COLUMNS, rows, CPU_COLUMNS * 3, QImage.Format.Format_RGB888).copy()
        self._key, self._made_at = key, now


def _ease(value):
    value = max(0., min(1., value))
    return value * value * (3. - 2. * value)


def _words(c, canvas, w, h):
    """How strongly the water is shaded behind the words, and where those are: centre and reach, in screen heights."""
    canvas = QRectF(canvas)
    x, y = (canvas.center().x() - w / 2) / h, (canvas.center().y() - h / 2) / h
    lines = getattr(getattr(c, "lyrics", None), "lines", None)
    if not lines:
        # Without lyrics one short line stands a little above the middle.
        return .94, (x, (canvas.top() + canvas.height() * .43 - h / 2) / h, .46, .15)
    position = float(getattr(c, "position", 0.) or 0.) + float(getattr(c, "offset", 0) or 0) / 1000
    presence = lyric_presence(lines, position, bool(getattr(c, "reduced_motion", False)))
    if canonical_lyric_style(getattr(c, "lyric_style", "fisheye_visual")) not in BREAK_BLANK_STYLES:
        presence = max(presence, RESTING)
    return presence, (x, y, .78 * canvas.width() / h, .40 * canvas.height() / h)


_ROOMS = OrderedDict()


def paint_water(p, w, h, c, phase, layout, backdrop=False):
    """Paint the whole room. Every surface that shows it (window, card, preview) has its own controller or proxy,
    and so its own water; backdrop is your own Background as a Plate, when it is on."""
    key = id(c)
    room = _ROOMS.get(key)
    if room is None or not room.belongs_to(c):
        try:
            owner = weakref.ref(c)
        except TypeError:
            owner = c
        room = _ROOMS[key] = Water()
        room.owner = owner
        while len(_ROOMS) > 6:
            _ROOMS.popitem(last=False)
    _ROOMS.move_to_end(key)
    room.paint(p, w, h, c, phase, layout["canvas"], backdrop)
