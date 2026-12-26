"""Light through a clear cassette: traces the still parts of the Cassette room once, for halo/cassette_light.py.

    .venv-train312/Scripts/python.exe tools/cassette_render.py OUT.npz [--wide 1400] [--samples 600] [--only front,back,...]

Needs an NVIDIA card and torch (only here: Halo itself just reads the pictures). The cassette is a real solid: two moulded
halves of clear styrene with walls, ribs, posts and holes, steel screws, rollers, the spring with its felt. Light comes
from a window at the left and from the room. Every picture is kept in parts, so the app can still choose the colours:

    k, r     what the window and what the room send to the eye
    t        how much is seen of whatever lies behind
    ek, er   the light that falls on the label (its print is the song's cover), and m where the label is

front: the half before the reels.  back: the half behind them.  mirror: all of it in the table.  shadow: on the table.
Work is handed out in small pieces with a rest in between, so the computer stays usable meanwhile.
"""
import argparse
import math
import os
from pathlib import Path
import tempfile
import time

import numpy as np

if "CUDA_HOME" not in os.environ:           # the compiler comes with torch; it only insists on a folder being named
    stub = Path(tempfile.gettempdir()) / "halo-cuda"
    (stub / "include").mkdir(parents=True, exist_ok=True)
    os.environ["CUDA_HOME"] = str(stub)
import torch

YAW, PITCH, FAR = math.radians(21.), math.radians(9.5), 430.
WIDE, TALL, DEEP, STEP = 100.4, 63.8, 8.7, 1.6
FINE = 16                                   # pixels to a millimetre in the map of scratches

KERNEL = r"""
#define WIDE 100.4f
#define TALL 63.8f
struct V { float x, y, z; };
__device__ __forceinline__ V v3(float x, float y, float z) { V a; a.x = x; a.y = y; a.z = z; return a; }
__device__ __forceinline__ V operator+(V a, V b) { return v3(a.x + b.x, a.y + b.y, a.z + b.z); }
__device__ __forceinline__ V operator-(V a, V b) { return v3(a.x - b.x, a.y - b.y, a.z - b.z); }
__device__ __forceinline__ V operator*(V a, float s) { return v3(a.x * s, a.y * s, a.z * s); }
__device__ __forceinline__ V operator*(V a, V b) { return v3(a.x * b.x, a.y * b.y, a.z * b.z); }
__device__ __forceinline__ float dot(V a, V b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
__device__ __forceinline__ V unit(V a) { return a * (1.f / sqrtf(dot(a, a))); }
__device__ __forceinline__ float clampf(float x, float a, float b) { return fminf(b, fmaxf(a, x)); }
__device__ __forceinline__ float soft(float a, float b, float x) { x = clampf((x - a) / (b - a), 0.f, 1.f); return x * x * (3.f - 2.f * x); }
__device__ __forceinline__ float rnd(unsigned &s) {
    s = s * 747796405u + 2891336453u; unsigned w = ((s >> ((s >> 28) + 4u)) ^ s) * 277803737u; w = (w >> 22) ^ w;
    return (w & 0xffffffu) / 16777216.f; }

// --- distances, in millimetres
__device__ __forceinline__ float box2(float x, float y, float cx, float cy, float hx, float hy, float r) {
    float a = fabsf(x - cx) - hx + r, b = fabsf(y - cy) - hy + r;
    float p = fmaxf(a, 0.f), q = fmaxf(b, 0.f);
    return sqrtf(p * p + q * q) + fminf(fmaxf(a, b), 0.f) - r; }
__device__ __forceinline__ float disc2(float x, float y, float cx, float cy, float r) { x -= cx; y -= cy; return sqrtf(x * x + y * y) - r; }
__device__ __forceinline__ float ext(float d, float h, float r) {     // a flat shape made solid, with rounded edges
    float a = d + r, b = h + r, p = fmaxf(a, 0.f), q = fmaxf(b, 0.f);
    return sqrtf(p * p + q * q) + fminf(fmaxf(a, b), 0.f) - r; }
__device__ __forceinline__ float seg2(float x, float y, float ax, float ay, float bx, float by, float r) {
    float px = x - ax, py = y - ay, dx = bx - ax, dy = by - ay;
    float t = clampf((px * dx + py * dy) / (dx * dx + dy * dy), 0.f, 1.f);
    px -= dx * t; py -= dy * t; return sqrtf(px * px + py * py) - r; }
__device__ __forceinline__ float foot2(float x, float y) {      // the thick part: wider at the bottom
    float m = fabsf(x - 50.2f);
    float side = (m - 32.4f - (y - 47.8f) * .19f) * .982f;
    float a = side + 1.2f, b = 47.8f - y + 1.2f, p = fmaxf(a, 0.f), q = fmaxf(b, 0.f);
    float d = sqrtf(p * p + q * q) + fminf(fmaxf(a, b), 0.f) - 1.2f;
    return fmaxf(d, y - 63.6f); }

__device__ float label2(float x, float y) {
    // Stuck on by hand: a hair askew.
    float c = .99992f, s = .0125f, u = x - 50.f, v = y - 24.6f;
    float a = u * c - v * s, b = u * s + v * c;
    float d = box2(a, b, 0.f, 0.f, 41.8f, 20.9f, 1.7f);
    float window = box2(a, b, .1f, 4.9f, 31.4f, 10.4f, 10.4f);
    return fmaxf(d, -window); }
__device__ __forceinline__ float lift(float x, float y) {       // where its corners have come away
    float a = soft(9.f, 0.f, sqrtf((x - 91.8f) * (x - 91.8f) + (y - 45.8f) * (y - 45.8f)));
    float b = soft(6.f, 0.f, sqrtf((x - 8.3f) * (x - 8.3f) + (y - 3.4f) * (y - 3.4f)));
    return a * a * 1.1f + b * b * .5f; }

__device__ float glass(V p) {
    float x = p.x, y = p.y, h = fabsf(p.z), m = fabsf(x - 50.2f);
    float body = box2(x, y, 50.2f, 31.9f, 50.2f, 31.9f, 2.6f), foot = foot2(x, y);
    float d = fminf(ext(body, h - 4.35f, .5f), ext(foot, h - 5.95f, .45f));
    float cave = fminf(ext(body + 1.6f, h - 3.1f, .3f), ext(foot + 1.5f, h - 4.75f, .25f));
    d = fmaxf(d, -cave);
    // Walls inside, moulded on both halves; they meet in the middle.
    float w = 50.2f - m;                                            // the same on both sides
    float walls = seg2(w, y, 2.4f, 42.6f, 8.4f, 50.9f, .45f);
    walls = fminf(walls, seg2(w, y, 4.6f, 41.4f, 10.4f, 49.3f, .4f));
    walls = fminf(walls, fmaxf(fabsf(foot + .75f) - .5f, y - 54.f));
    walls = fminf(walls, fabsf(box2(w, y, 11.3f, 3.2f, 3.9f, 3.4f, .8f)) - .4f);
    walls = fminf(walls, fmaxf(walls * 0.f + fabsf(w - 32.4f) - .35f, fmaxf(48.f - y, y - 55.4f)) + fmaxf(0.f, 2.6f - h));
    walls = fminf(walls, fmaxf(fabsf(w - 42.f) - .35f, fmaxf(48.f - y, y - 54.6f)) + fmaxf(0.f, 2.6f - h));
    d = fminf(d, fmaxf(fmaxf(walls, body + .3f), h - 3.4f) * .9f);
    // Posts for the screws, tubes round the holes.
    float post = fminf(disc2(w, y, 3.3f, 3.3f, 2.75f), disc2(w, y, 3.3f, 60.5f, 2.75f));
    post = fminf(post, disc2(m, y, 0.f, 52.6f, 3.f));
    d = fminf(d, fmaxf(post, h - 4.2f));
    float big = disc2(w, y, 25.7f, 59.7f, 2.65f), square = box2(w, y, 35.9f, 58.6f, 2.25f, 2.25f, 1.f);
    float hub = disc2(w, y, 28.95f, 29.4f, 5.6f);
    float tube = fminf(big, square);
    d = fminf(d, fmaxf(tube - .75f, h - 5.6f));
    d = fminf(d, fmaxf(fmaxf(hub - .8f, h - 4.2f), 2.35f - h));
    float holes = fminf(tube, hub);
    d = fmaxf(d, -holes);
    // The rounded lip of every hole.
    d = fmaxf(d, .70711f * (-holes - fmaxf(0.f, 0.f) + (h - (tube < hub ? 5.95f : 4.35f)) + .0f) - .22f);
    // Heads of the screws sink in from the front; from the back there is only a dimple.
    d = fmaxf(d, -fmaxf(post + .55f, 2.9f - p.z));
    d = fmaxf(d, -fmaxf(post + 1.35f, 3.6f + p.z));
    // The bed of the label, and the seam between the halves.
    if (p.z > 0.f) d = fmaxf(d, -fmaxf(box2(x, y, 50.2f, 24.7f, 43.2f, 22.1f, 2.f), 4.13f - p.z));
    d = fmaxf(d, -fmaxf(fmaxf(-body - .22f, h - .09f), 0.f - 1.f));
    // Two thin sheets the reels run between, with a crease along each.
    float sheet = fmaxf(box2(x, y, 50.2f, 25.f, 46.4f, 22.f, 1.f), -disc2(w, y, 28.95f, 29.4f, 7.4f));
    float bend = fminf(fabsf(y - 20.4f), fabsf(y - 38.4f));
    float z = h - 2.68f + .16f * expf(-bend * bend * 9.f);
    d = fminf(d, fmaxf(sheet, fabsf(z) - .055f) * .8f);
    return d; }

// Everything that is not clear. what: 1 steel, 2 white plastic, 3 grey metal, 4 bronze, 5 felt, 6 label, 7 tape, 8 dark hole
__device__ float solid(V p, int parts, int &what) {
    float whole = parts == 1 ? p.z - 2.12f : -1e9f;                  // behind the reels nothing reaches past them
    float x = p.x, y = p.y, m = fabsf(x - 50.2f), w = 50.2f - m, d = 1e9f, e;
    what = 0;
    for (int i = 0; i < 3; i++) {
        float cx = i == 2 ? 50.2f : (x < 50.2f ? 3.3f : 97.1f), cy = i == 0 ? 3.3f : i == 1 ? 60.5f : 52.6f;
        float u = x - cx, v = y - cy, r = sqrtf(u * u + v * v);
        if (r > 9.f) { e = r - 3.f; if (e < d) d = e; continue; }
        float turn = .4f + 1.7f * i + (x < 50.2f ? 0.f : 2.3f), c = cosf(turn), s = sinf(turn);
        float a = fabsf(u * c + v * s), b = fabsf(v * c - u * s);
        float dome = sqrtf(r * r + (p.z + 2.4f) * (p.z + 2.4f)) - 6.15f;
        float head = fmaxf(fmaxf(r - 1.98f, dome), 2.9f - p.z);
        float cross = fminf(fmaxf(a - 1.15f, b - .24f), fmaxf(b - 1.15f, a - .24f));
        head = fmaxf(head, -fmaxf(cross, 3.05f - p.z));
        e = fminf(head, fmaxf(r - .95f + .12f * sinf(p.z * 7.f), fabsf(p.z) - 3.f) * .8f);
        if (e < d) { d = e; what = 1; }
    }
    if (parts & 1) {                                                // the works at the foot
        float r = disc2(w, y, 10.4f, 56.7f, 0.f), h = fabsf(p.z);
        e = ext(r - 3.95f, h - 2.05f, .25f);
        e = fmaxf(e, -fmaxf(fabsf(r - 2.4f) - .7f, 1.75f - h));
        if (e < d) { d = e; what = 2; }
        e = ext(r - .85f, h - 3.2f, .2f); if (e < d) { d = e; what = 1; }
        e = ext(disc2(w, y, 18.6f, 59.6f, .85f), h - 3.2f, .1f); if (e < d) { d = e; what = 1; }
        float plate = fminf(box2(x, y, 50.2f, 56.3f, 7.8f, .22f, .1f), box2(m, y, 7.6f, 57.3f, .22f, 1.2f, .1f));
        e = ext(plate, h - 2.5f, .05f); if (e < d) { d = e; what = 3; }
        float q = (x - 50.2f) / 7.2f;
        e = fmaxf(fmaxf(fabsf(y - 58.75f + 1.3f * q * q) * .9f - .1f, m - 7.f), h - 1.4f); if (e < d) { d = e; what = 4; }
        e = ext(box2(x, y, 50.2f, 59.5f, 2.35f, .75f, .2f), h - 1.9f, .15f); if (e < d) { d = e; what = 5; }
    }
    if (parts & 2) {
        float shape = label2(x, y), z = p.z - 4.2f - lift(x, y);
        e = fmaxf(shape, fabsf(z) - .07f) * .75f;
        if (e < d) { d = e; what = 6; }
    }
    if (parts & 4) {                                                // reels as they stand halfway through a song
        float r = disc2(w, y, 28.95f, 29.4f, 0.f), h = fabsf(p.z);
        e = fmaxf(fmaxf(r - 19.f, 10.9f - r), h - 1.9f); if (e < d) { d = e; what = 7; }
        e = fmaxf(fmaxf(r - 10.9f, 5.f - r), h - 2.3f); if (e < d) { d = e; what = 2; }
        e = fmaxf(fmaxf(seg2(w, y, 4.35f, 32.f, 6.5f, 57.5f, .1f), 0.f - 1.f), h - 1.9f); if (e < d) { d = e; what = 7; }
        e = fmaxf(fmaxf(fabsf(y - 60.75f) - .1f, m - 40.f), h - 1.9f); if (e < d) { d = e; what = 7; }
    }
    return fmaxf(d, whole); }

// --- the light in the room. up is -y; the window is at the left, a little behind the cassette
__device__ void sky(V d, float *k, float *r) {
    float across = atan2f(d.x, d.z), up = asinf(clampf(-d.y, -1.f, 1.f));
    *k = 0.f;
    // A window with six panes.
    float u = (across + 2.05f) / .42f, v = (up - .56f) / .36f;
    if (fabsf(u) < 1.f && fabsf(v) < 1.f) {
        float bar = fminf(fabsf(u), fminf(fabsf(v - .36f), fabsf(v + .36f)) * .85f);
        *k = 15.f * soft(.035f, .06f, bar) * soft(1.f, .97f, fabsf(u)) * soft(1.f, .97f, fabsf(v)) * (.75f + .25f * v);
    }
    // The wall it lights, and what else is bright in the room.
    *k += 1.9f * expf(-powf((across + .95f) / .55f, 2.f) - powf((up - .50f) / .45f, 2.f));
    *k += .5f * expf(-powf((across + 2.05f) / .9f, 2.f) - powf((up - .5f) / .7f, 2.f));
    *r = .20f + .55f * soft(.1f, 1.3f, up) + .10f * sinf(across * 3.f + 1.f);
    *r += 2.2f * soft(.16f, .10f, fabsf(across - 1.45f)) * soft(.55f, .45f, fabsf(up - .35f));      // a door ajar at the right
    if (up < 0.f) {
        // The table before it, where the window's light falls in slanting fields: that is what the front mirrors.
        float a = across + up * .75f, field = soft(-.05f, .05f, a) * soft(.275f, .235f, a) * soft(.016f, .034f, fabsf(a - .175f));
        field *= soft(-.42f, -.36f, up) * soft(.014f, .03f, fabsf(up + .19f + .1f * across));
        float dim = soft(-.35f, 0.f, up); *k = *k * .12f * dim + .015f + .11f * field; *r = .025f + .07f * dim;
    }
}

__global__ void trace(float *out, const float *marks, int mw, int mh, int wide, int tall, int row, int rows, int samples,
                      unsigned seed, int pass, double scale_, double ox_, double oy_, double cyd, double syd, double cpd, double spd) {
    float scale = scale_, ox = ox_, oy = oy_, cy_ = cyd, sy_ = syd, cp = cpd, sp = spd;
    int i = blockIdx.x * blockDim.x + threadIdx.x, px = i % wide, py = row + i / wide;
    if (py >= row + rows || py >= tall) return;
    unsigned s = (py * wide + px) * 26699u + seed * 7919u + 17u; rnd(s); rnd(s);
    float sum[12]; for (int c = 0; c < 12; c++) sum[c] = 0.f;
    V eyeV = v3(0.f, 0.f, 430.f);
    #define TO_OBJECT(q, o) { float yy = (q).y * cp - (q).z * sp, zz = (q).y * sp + (q).z * cp; \
        (o) = v3((q).x * cy_ - zz * sy_, yy, (q).x * sy_ + zz * cy_); }
    V away; { V f = v3(0.f, 0.f, -1.f); TO_OBJECT(f, away); }
    for (int n = 0; n < samples; n++) {
        float qx = (px + rnd(s) - ox) / scale, qy = (py + rnd(s) - oy) / scale;
        V dv = unit(v3(qx, qy, 0.f) - eyeV), o, d;
        TO_OBJECT(eyeV, o); TO_OBJECT(dv, d);
        o = o + v3(50.2f, 31.9f, 0.f);
        V pay = v3(1.f, 1.f, 1.f);
        int parts = pass == 0 ? 2 : pass == 1 ? 1 : 7, inside = 0, print = 0;
        float weight = 1.f;
        if (pass == 0) o = o + d * ((o.z - 14.f) / -d.z);
        if (pass == 1) o = o + d * ((o.z - 2.2f) / -d.z);
        if (pass >= 2) {                                            // off the table
            if (d.y <= 1e-4f) continue;
            o = o + d * ((TALL - o.y) / d.y); o.y = TALL - .002f;
            if (pass == 2) {
                float a = rnd(s) * 6.2831853f, q = .016f * sqrtf(-2.f * logf(1.f - rnd(s) * .9999f));
                V nn = unit(v3(q * cosf(a), -1.f, q * sinf(a)));
                d = d - nn * (2.f * dot(d, nn));
                if (d.y > -1e-3f) d.y = -1e-3f;
            } else {
                float a = rnd(s) * 6.2831853f, q = rnd(s), b = sqrtf(q);
                d = v3(b * cosf(a), -sqrtf(1.f - q), b * sinf(a));
                float k0, r0; sky(d, &k0, &r0); sum[8] += k0; sum[9] += r0;
            }
        }
        if (pass == 1 && glass(o) < 0.f) inside = 1;
        for (int bounce = 0; bounce < 26; bounce++) {
            float t = 0.f; int hit = 0, what = 0; V p = o;
            float limit = 260.f;
            for (int step = 0; step < 220; step++) {
                p = o + d * t;
                float g = glass(p); if (inside) g = -g;
                int w; float e = solid(p, parts, w);
                float near = fminf(g, e);
                if (near < .0012f + t * 2e-6f) { hit = e < g ? 2 : 1; what = w; break; }
                t += near * .92f;
                if (!inside && (t > limit || (p.z * d.z > 0.f && fabsf(p.z) > 14.f) || p.x < -30.f && d.x < 0.f || p.x > 130.f && d.x > 0.f || p.y < -30.f && d.y < 0.f)) break;
                if (pass == 0 && p.z < 2.2f) { hit = 3; break; }
                if (p.y > TALL && !inside) { hit = 4; break; }
            }
            if (inside) pay = pay * v3(expf(-.0040f * t), expf(-.0036f * t), expf(-.0062f * t));
            float mean = (pay.x + pay.y + pay.z) / 3.f;
            if (hit == 3) { sum[6] += mean * (print ? 0.f : 1.f); break; }
            if (hit == 0 || hit == 4) {
                if (pass == 3) { float k0, r0; sky(d, &k0, &r0); if (hit == 0) { sum[0] += pay.x * k0; sum[3] += pay.x * r0; } break; }
                if (!print && dot(d, away) > .80f) { sum[6] += mean; break; }
                float k0, r0; sky(d, &k0, &r0);
                if (print) { sum[7] += pay.x * k0; sum[10] += pay.x * r0; }
                else { sum[0] += pay.x * k0; sum[1] += pay.y * k0; sum[2] += pay.z * k0;
                       sum[3] += pay.x * r0; sum[4] += pay.y * r0; sum[5] += pay.z * r0; }
                break;
            }
            // The surface here.
            V nn; const float E = .003f; int dummy;
            if (hit == 1) {
                nn = v3(glass(v3(p.x + E, p.y, p.z)) - glass(v3(p.x - E, p.y, p.z)), glass(v3(p.x, p.y + E, p.z)) - glass(v3(p.x, p.y - E, p.z)),
                        glass(v3(p.x, p.y, p.z + E)) - glass(v3(p.x, p.y, p.z - E)));
            } else {
                nn = v3(solid(v3(p.x + E, p.y, p.z), parts, dummy) - solid(v3(p.x - E, p.y, p.z), parts, dummy),
                        solid(v3(p.x, p.y + E, p.z), parts, dummy) - solid(v3(p.x, p.y - E, p.z), parts, dummy),
                        solid(v3(p.x, p.y, p.z + E), parts, dummy) - solid(v3(p.x, p.y, p.z - E), parts, dummy));
            }
            if (dot(nn, nn) < 1e-14f) nn = d * -1.f;
            nn = unit(nn);
            if (hit == 1) {
                // Years in a glovebox: scratches and dull places on the faces.
                if (p.z > 4.f && nn.z > .9f || p.z < -4.f && nn.z < -.9f) {
                    int mx = (int)(p.x * 16.f), my = (int)(p.y * 16.f);
                    if (p.z < 0.f) mx = mw - 1 - mx;
                    if (mx >= 0 && my >= 0 && mx < mw && my < mh) {
                        const float *q = marks + 3 * (my * mw + mx);
                        float a = rnd(s) * 6.2831853f, b = q[2] * sqrtf(-2.f * logf(1.f - rnd(s) * .9999f));
                        nn = unit(v3(nn.x + q[0] + b * cosf(a), nn.y + q[1] + b * sinf(a), nn.z));
                    }
                } else {
                    float a = rnd(s) * 6.2831853f, b = .012f * sqrtf(-2.f * logf(1.f - rnd(s) * .9999f));
                    nn = unit(nn + v3(b * cosf(a), b * sinf(a), b * cosf(a * 1.7f)));
                }
                V f = inside ? nn * -1.f : nn;
                float c = -dot(d, f); if (c < 1e-3f) c = 1e-3f;
                float eta = inside ? 1.585f : 1.f / 1.585f, k = 1.f - eta * eta * (1.f - c * c), R = 1.f, ct = 0.f;
                if (k > 0.f) { ct = sqrtf(k);
                    float n1 = inside ? 1.585f : 1.f, n2 = inside ? 1.f : 1.585f;
                    float a = (n1 * c - n2 * ct) / (n1 * c + n2 * ct), b = (n1 * ct - n2 * c) / (n1 * ct + n2 * c);
                    R = .5f * (a * a + b * b); }
                if (rnd(s) < R) { d = unit(d + f * (2.f * c)); o = p + f * .006f; }
                else { d = unit(d * eta + f * (eta * c - ct)); o = p - f * .006f; inside = !inside; }
            } else {
                if (dot(nn, d) > 0.f) nn = nn * -1.f;
                o = p + nn * .006f;
                float c = -dot(d, nn), F = .045f + .955f * powf(1.f - clampf(c, 0.f, 1.f), 5.f), rough = .12f;
                V paint = v3(.5f, .5f, .5f); int metal = 0;
                if (what == 1) { metal = 1; paint = v3(.60f, .58f, .55f); rough = .16f + .12f * sinf(p.x * 41.f + p.y * 17.f) * sinf(p.y * 53.f); }
                if (what == 2) { paint = v3(.74f, .72f, .67f); rough = .22f; }
                if (what == 3) { metal = 1; paint = v3(.56f, .55f, .53f); rough = .20f; }
                if (what == 4) { metal = 1; paint = v3(.80f, .52f, .30f); rough = .14f; }
                if (what == 5) { paint = v3(.36f, .27f, .19f); F = 0.f; }
                if (what == 6) { rough = .30f; F *= .6f; }
                if (what == 7) { paint = v3(.030f, .024f, .021f); rough = .25f; }
                if (metal || rnd(s) < F) {
                    float a = rnd(s) * 6.2831853f, b = fabsf(rough) * sqrtf(-2.f * logf(1.f - rnd(s) * .9999f)), e = b * cosf(a), g = b * sinf(a);
                    V h = unit(nn + v3(e, g, b * cosf(a + 2.f)));
                    d = unit(d - h * (2.f * dot(d, h)));
                    if (dot(d, nn) < 0.f) d = unit(d - nn * (2.f * dot(d, nn)));
                    if (metal) pay = pay * paint;
                } else {
                    if (what == 6 && !print && bounce == 0 && (pass == 0 || pass == 2)) { print = 1; sum[11] += 1.f; }
                    else if (what == 6 && !print && pass == 0) paint = v3(.35f, .35f, .35f);
                    if (print && what == 6 && bounce == 0) paint = v3(1.f, 1.f, 1.f);
                    float a = rnd(s) * 6.2831853f, q = rnd(s), b = sqrtf(q);
                    V u = fabsf(nn.x) > .7f ? v3(0.f, 1.f, 0.f) : v3(1.f, 0.f, 0.f);
                    u = unit(u - nn * dot(u, nn));
                    V w = v3(nn.y * u.z - nn.z * u.y, nn.z * u.x - nn.x * u.z, nn.x * u.y - nn.y * u.x);
                    d = unit(u * (b * cosf(a)) + w * (b * sinf(a)) + nn * sqrtf(1.f - q));
                    pay = pay * paint;
                }
            }
            if (bounce > 6) { float q = fmaxf(pay.x, fmaxf(pay.y, pay.z)); if (rnd(s) > q) break; pay = pay * (1.f / q); }
        }
    }
    float *cell = out + 12 * (py * wide + px);
    for (int c = 0; c < 12; c++) if (sum[c] == sum[c]) cell[c] += sum[c];
}
"""


def marks(seed=4):
    """Wear on the flat faces: how it tilts the surface (x, y) and how dull it leaves it."""
    wide, tall = round(WIDE * FINE), round(TALL * FINE)
    rng = np.random.default_rng(seed)
    tilt, dull = np.zeros((tall, wide, 2), np.float32), np.full((tall, wide), .002, np.float32)

    def noise(cells, seed_):
        g = np.random.default_rng(seed_).random((cells + 2, round(cells * wide / tall) + 2)).astype(np.float32)
        y, x = np.linspace(0, g.shape[0] - 1.001, tall), np.linspace(0, g.shape[1] - 1.001, wide)
        i, j = y.astype(int), x.astype(int)
        u, v = (x - j)[None, :], (y - i)[:, None]
        u, v = u * u * (3 - 2 * u), v * v * (3 - 2 * v)
        return ((g[i][:, j] * (1 - u) + g[i][:, j + 1] * u) * (1 - v) + (g[i + 1][:, j] * (1 - u) + g[i + 1][:, j + 1] * u) * v).astype(np.float32)

    # The moulded face is never quite flat.
    wave = noise(5, 1) * .05 + noise(11, 2) * .018
    tilt[..., 1], tilt[..., 0] = np.gradient(wave, 1. / FINE)
    # It was handled most round the middle of its sides and along the foot.
    dull += .010 * np.clip(noise(7, 3) * 1.6 - .75, 0, 1) + .006 * np.clip(noise(40, 4) - .62, 0, 1)

    def scratch(x, y, angle, long, curl, deep, wide_):
        steps = int(long * FINE * 2)
        a = angle + curl * np.linspace(0, 1, steps) + .03 * np.cumsum(rng.normal(0, .05, steps))
        xs, ys = x + np.cumsum(np.cos(a)) / (2 * FINE), y + np.cumsum(np.sin(a)) / (2 * FINE)
        press = np.sin(np.linspace(0, math.pi, steps)) ** .5 * (.55 + .45 * np.interp(np.arange(steps), np.arange(0, steps + 24, 24), rng.random(len(np.arange(0, steps + 24, 24)))))
        for off in np.arange(-wide_, wide_ + .01, .5):
            i, j = ((ys + np.cos(a) * off / FINE) * FINE).astype(int), ((xs - np.sin(a) * off / FINE) * FINE).astype(int)
            ok = (i >= 0) & (i < tall) & (j >= 0) & (j < wide)
            side = np.sign(off) if off else rng.choice((-1., 1.))
            tilt[i[ok], j[ok], 0] += (-np.sin(a) * side * deep * press)[ok]
            tilt[i[ok], j[ok], 1] += (np.cos(a) * side * deep * press)[ok]
            dull[i[ok], j[ok]] = np.maximum(dull[i[ok], j[ok]], (.05 * press)[ok])

    for _ in range(420):            # hairlines from sliding in and out of its box: mostly along, a few across
        along = rng.random() < .62
        scratch(rng.uniform(-5, WIDE), rng.uniform(0, TALL), rng.normal(0, .10) if along else rng.uniform(0, math.pi),
                rng.gamma(1.6, 6.), rng.normal(0, .25), rng.uniform(.03, .11), .5)
    for _ in range(40):             # and some real ones
        scratch(rng.uniform(0, WIDE), rng.uniform(0, TALL), rng.uniform(0, math.pi), rng.uniform(4, 22), rng.normal(0, .3), rng.uniform(.10, .24), 1.)
    for _ in range(90):             # knocks along the edges
        side = rng.integers(4)
        x = rng.uniform(0, WIDE) if side < 2 else (rng.uniform(.2, 2.) if side == 2 else WIDE - rng.uniform(.2, 2.))
        y = rng.uniform(0, TALL) if side >= 2 else (rng.uniform(.2, 1.6) if side == 0 else TALL - rng.uniform(.2, 1.6))
        scratch(x, y, rng.uniform(0, math.pi), rng.uniform(.4, 2.2), rng.normal(0, .8), rng.uniform(.12, .35), 1.)
    return np.dstack((tilt, dull[..., None])).astype(np.float32)


def stand(wide, margin):
    """The same view as halo.cassette.Stand: (scale, middle x, middle y, height) for a cassette `wide` pixels across."""
    def at(x, y, z):
        x, y = x - WIDE / 2, y - TALL / 2
        x, z = x * math.cos(YAW) + z * math.sin(YAW), z * math.cos(YAW) - x * math.sin(YAW)
        y, z = y * math.cos(PITCH) + z * math.sin(PITCH), z * math.cos(PITCH) - y * math.sin(PITCH)
        near = FAR / (FAR - z)
        return x * near, y * near
    points = [at(x, y, z) for x in (0., WIDE) for y in (0., TALL) for z in (-DEEP / 2 - STEP, DEEP / 2 + STEP)]
    left, right, top, bottom = (f(p[i] for p in points) for i, f in ((0, min), (0, max), (1, min), (1, max)))
    scale = wide / (right - left)
    return scale, -left * scale + margin, -top * scale + margin, (bottom - top) * scale


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("out"); a.add_argument("--wide", type=int, default=1400); a.add_argument("--samples", type=int, default=600)
    a.add_argument("--only", default="front,back,mirror,shadow"); a.add_argument("--rest", type=float, default=.5, help="rest after a piece of work, as a share of it")
    o = a.parse_args()
    kernel = torch.cuda._compile_kernel(KERNEL, "trace")
    worn = marks()
    wear = torch.tensor(worn, device="cuda").contiguous()
    result = {}
    for number, name in enumerate(("front", "back", "mirror", "shadow")):
        if name not in o.only.split(","):
            continue
        wide, samples, margin = o.wide, o.samples, 0
        if name in ("mirror", "shadow"):
            wide = o.wide // 2 if name == "mirror" else o.wide // 4
            samples = o.samples if name == "mirror" else o.samples * 6
            margin = 0 if name == "mirror" else round(wide * .5)
        scale, ox, oy, tall = stand(wide, margin)
        columns, rows = wide + 2 * margin, math.ceil(tall + 2 * margin)
        if name == "mirror":
            rows = math.ceil(tall * 1.75)
        out = torch.zeros((rows, columns, 12), device="cuda")
        began, piece, each, done = time.time(), 48, 4, 0
        while done < samples:
            for row in range(0, rows, piece):
                t = time.time()
                count = min(piece, rows - row) * columns
                kernel(grid=((count + 255) // 256, 1, 1), block=(256, 1, 1),
                       args=[out, wear, worn.shape[1], worn.shape[0], columns, rows, row, piece, each, 1 + done + number * 100003, number,
                             float(scale), float(ox), float(oy), math.cos(YAW), math.sin(YAW), math.cos(PITCH), math.sin(PITCH)])
                torch.cuda.synchronize()
                took = time.time() - t
                time.sleep(took * o.rest)
            done += each
        result[name] = (out / done).cpu().numpy()
        print(name, columns, "x", rows, done, "samples", round(time.time() - began), "s", flush=True)
    np.savez_compressed(o.out, **result)
    print("wrote", o.out)


if __name__ == "__main__":
    main()
