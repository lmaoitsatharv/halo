"""The Vinyl room, traced: a desk against a plaster wall, a sleeve, a turntable, a lamp and a note.

    .venv-train312/Scripts/python.exe tools/vinyl_render.py OUT.npz [--scale 1.6] [--samples 900] [--only room,arm,guide]

Needs an NVIDIA card and torch (only here: Halo itself just reads the finished pictures, see tools/vinyl_pack.py).
Everything is a solid in centimetres. x runs along the wall, y up from the desk, z from the wall towards the camera.
Light is kept apart by where it comes from, so the app can colour each lamp from the song's cover:

    0 the light behind the sleeve   1 the strip behind the frame   2 the lamp   3 the rest of the room

What changes from song to song (sleeve, label, note, print in the frame) is left black, and the light that falls on it is
kept apart too. A view is given in units: the desk meets the wall at 566, and 1600 of them are a 16:10 screen.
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
import torch.nn.functional as F

CHANNELS = 18           # 4 lights x red, green, blue; the light on what is printed x 4; how much of it is seen; arm
SPINDLE, PIVOT, REACH = (-6., 37.6), (15.2, 24.0), 26.6
OUTER, INNER = 14.3, 6.3        # where the needle starts and ends
DESK_TEXTURE = (-110., 0., 250., 145., 12, 26)       # x, z, wide, deep, pixels a centimetre along and across

KERNEL = r"""
struct V { float x, y, z; };
#define FN __device__ __forceinline__
FN V v3(float x, float y, float z) { V a; a.x = x; a.y = y; a.z = z; return a; }
FN V operator+(V a, V b) { return v3(a.x + b.x, a.y + b.y, a.z + b.z); }
FN V operator-(V a, V b) { return v3(a.x - b.x, a.y - b.y, a.z - b.z); }
FN V operator*(V a, float s) { return v3(a.x * s, a.y * s, a.z * s); }
FN V operator*(V a, V b) { return v3(a.x * b.x, a.y * b.y, a.z * b.z); }
FN float dot(V a, V b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
FN V cross(V a, V b) { return v3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x); }
FN V unit(V a) { return a * (1.f / sqrtf(dot(a, a) + 1e-30f)); }
FN float cl(float x, float a, float b) { return fminf(b, fmaxf(a, x)); }
FN float soft(float a, float b, float x) { x = cl((x - a) / (b - a), 0.f, 1.f); return x * x * (3.f - 2.f * x); }
FN V mixv(V a, V b, float t) { return a * (1.f - t) + b * t; }
FN float rnd(unsigned &s) {
    s = s * 747796405u + 2891336453u; unsigned w = ((s >> ((s >> 28) + 4u)) ^ s) * 277803737u; w = (w >> 22) ^ w;
    return (w & 0xffffffu) / 16777216.f; }
FN float hash(int a, int b) { unsigned s = (unsigned)a * 73856093u ^ (unsigned)b * 19349663u ^ 0x9e3779b9u; rnd(s); rnd(s); return rnd(s); }
FN float noise(float x, float y) {
    float fx = floorf(x), fy = floorf(y), u = x - fx, v = y - fy; int i = (int)fx, j = (int)fy;
    u = u * u * (3.f - 2.f * u); v = v * v * (3.f - 2.f * v);
    return (hash(i, j) * (1.f - u) + hash(i + 1, j) * u) * (1.f - v) + (hash(i, j + 1) * (1.f - u) + hash(i + 1, j + 1) * u) * v; }

struct World {
    const float *wood; int ww, wh; float wx, wz, wpx, wpz;
    float armc, arms; int arm;             // which way the arm points, and whether it is there
};

// --- distances
FN float round2(float a, float b, float r) { a += r; b += r; float p = fmaxf(a, 0.f), q = fmaxf(b, 0.f); return sqrtf(p * p + q * q) + fminf(fmaxf(a, b), 0.f) - r; }
FN float box(V p, V h, float r) {
    float a = fabsf(p.x) - h.x + r, b = fabsf(p.y) - h.y + r, c = fabsf(p.z) - h.z + r;
    float x = fmaxf(a, 0.f), y = fmaxf(b, 0.f), z = fmaxf(c, 0.f);
    return sqrtf(x * x + y * y + z * z) + fminf(fmaxf(a, fmaxf(b, c)), 0.f) - r; }
FN float tube(V p, float R, float lo, float hi, float r) {       // upright
    return round2(sqrtf(p.x * p.x + p.z * p.z) - R, fabsf(p.y - .5f * (lo + hi)) - .5f * (hi - lo), r); }
FN float rod(V p, V a, V b, float r) { V q = p - a, d = b - a; float t = cl(dot(q, d) / dot(d, d), 0.f, 1.f); q = q - d * t; return sqrtf(dot(q, q)) - r; }

#define COUNT 13
enum { PLINTH = 0, PLATE, FEET, PLATTER, RECORD, POST, ARM, KNOB, SLEEVE, STAND, LAMP, FRAME, CARDS, DOME, BULB, WALL, DESK, CORD };

// The sleeve and its stand face a little to the right.
#define SX -43.f
#define SZ 45.2f
#define SC .98901f
#define SS .14781f
FN V to_stand(V p) { float x = p.x - SX, z = p.z - SZ; return v3(x * SC - z * SS, p.y, x * SS + z * SC); }
#define LEAN_C .99452f
#define LEAN_S .10453f
FN V to_sleeve(V p) { V q = to_stand(p); q.y -= 1.05f; q.z -= .55f;           // stands in the groove, leaning back
    return v3(q.x, q.y * LEAN_C - q.z * LEAN_S - 15.75f, q.y * LEAN_S + q.z * LEAN_C); }
FN V to_arm(const World &w, V p) { float x = p.x - 15.2f, z = p.z - 24.f; return v3(x * w.armc + z * w.arms, p.y, -x * w.arms + z * w.armc); }
// The pile: middle, turn, height of each sheet; the last one is written on.
FN V to_card(V p, int i) {
    const float cx[4] = {41.7f, 45.4f, 43.0f, 44.2f}, cz[4] = {41.6f, 42.9f, 42.6f, 41.4f}, a[4] = {-.050f, .062f, -.004f, .048f};
    float c = cosf(a[i]), s = sinf(a[i]), x = p.x - cx[i], z = p.z - cz[i];
    float u = x * c - z * s, v = x * s + z * c;
    float bend = i == 3 ? .30f * soft(.55f, 1.f, u / 15.6f) * soft(.0f, 1.f, v / 15.6f) + .10f * soft(-.6f, -1.f, u / 15.6f) : .06f * i * soft(.4f, 1.f, -v / 15.6f);
    return v3(u, p.y - (.17f + .34f * i) - bend, v); }
FN float ridge(float y) { return .10f * soft(.10f, .03f, fabsf(y - 7.35f)) + .10f * soft(.10f, .03f, fabsf(y - 7.95f)); }

FN float lamp_profile(float y) {        // half width of the bronze at a height
    float k = 1.75f + 3.75f * powf(cl(1.f - (y - .5f) / 6.f, 0.f, 1.f), 2.1f);
    return y < .5f ? 5.5f : k; }

__device__ float sdf(const World &w, int id, V p) {
    switch (id) {
    case PLINTH: return box(p - v3(-.2f, 3.05f, 35.5f), v3(21.5f, 2.3f, 17.3f), .22f);
    case PLATE: { float d = box(p - v3(-.2f, 5.92f, 35.5f), v3(21.5f, .50f, 17.3f), .16f); return d; }
    case FEET: { V q = v3(fabsf(p.x + .2f) - 17.5f, p.y, fabsf(p.z - 35.5f) - 13.3f); return tube(q, 2.1f, 0.f, .85f, .1f); }
    case PLATTER: { V q = p - v3(-6.f, 0.f, 37.6f); float r = sqrtf(q.x * q.x + q.z * q.z);
        float d = round2(r - 15.12f + ridge(p.y), fabsf(p.y - 7.85f) - 1.05f, .14f);
        return fminf(d * .8f, tube(q, 13.4f, 6.3f, 7.f, .02f)); }
    case RECORD: { V q = p - v3(-6.f, 0.f, 37.6f); float r = sqrtf(q.x * q.x + q.z * q.z);
        float h = .10f + .022f * soft(5.1f, 4.95f, r) + .02f * soft(14.7f, 14.95f, r);
        float d = round2(r - 15.1f, fabsf(p.y - 9.12f) - h, .06f);
        return fminf(d * .8f, rod(q, v3(0.f, 9.f, 0.f), v3(0.f, 9.75f, 0.f), .34f)); }
    case POST: { V q = p - v3(15.2f, 0.f, 24.f);
        float d = tube(q, 2.15f, 6.3f, 9.3f, .18f);
        d = fminf(d, tube(q, 2.45f, 6.3f, 6.85f, .1f));
        return fminf(d, tube(q, .85f, 9.f, 11.f, .05f)); }
    case ARM: { V q = to_arm(w, p);                                  // it points along +x from the pivot
        float d = rod(q, v3(-3.6f, 12.25f, 0.f), v3(22.2f, 10.75f, 0.f), .37f);
        V g = q - v3(0.f, 12.f, 0.f);
        d = fminf(d, tube(g, 1.25f, -1.15f, 1.0f, .2f));
        d = fminf(d, box(g - v3(0.f, .2f, 0.f), v3(.75f, .55f, 1.75f), .2f));
        // The weight, with a turned groove, on the end behind the pivot.
        float a = q.x + 4.9f, r = sqrtf((q.y - 12.32f) * (q.y - 12.32f) + q.z * q.z);
        d = fminf(d, round2(r - 1.72f + .1f * soft(.12f, .05f, fabsf(a - .4f)), fabsf(a) - 1.45f, .3f) * .85f);
        // The shell, turned in towards the middle of the record, and the cartridge under it.
        float c = .9205f, s = .3907f; V h = q - v3(22.f, 10.75f, 0.f); h = v3(h.x * c + h.z * s, h.y, -h.x * s + h.z * c);
        d = fminf(d, box(h - v3(2.1f, .02f, 0.f), v3(2.3f, .16f, .85f - .10f * cl(h.x - 1.f, 0.f, 2.f)), .12f));
        d = fminf(d, box(h - v3(2.75f, -.52f, 0.f), v3(1.05f, .42f, .62f), .1f));
        d = fminf(d, rod(h, v3(3.3f, .10f, .7f), v3(3.75f, .35f, 1.75f), .09f));      // to lift it by
        return fminf(d, rod(h, v3(3.35f, -.85f, 0.f), v3(3.7f, -1.42f, 0.f), .07f)); }
    case KNOB: { V q = p - v3(17.3f, 0.f, 47.4f); float a = atan2f(q.z, q.x);
        float r = sqrtf(q.x * q.x + q.z * q.z);
        float d = round2(r - 1.12f + .025f * cosf(a * 34.f) * soft(8.0f, 7.9f, p.y), fabsf(p.y - 7.25f) - .95f, .16f) * .8f;
        return fminf(d, tube(q, 1.35f, 6.3f, 6.52f, .05f)); }
    case SLEEVE: return box(to_sleeve(p), v3(15.75f, 15.75f, .16f), .07f);
    case STAND: { V q = to_stand(p); float d = box(q - v3(0.f, .85f, .7f), v3(17.4f, .85f, 4.3f), .18f);
        d = fmaxf(d, -box(q - v3(0.f, 1.7f, .55f), v3(30.f, .62f, .36f), .05f));
        d = fmaxf(d, -box(q - v3(0.f, 1.95f, 3.6f), v3(30.f, .5f, 1.1f), .1f));
        return d; }
    case LAMP: { V q = p - v3(55.7f, 0.f, 13.2f); float r = sqrtf(q.x * q.x + q.z * q.z);
        float foot = round2(r - lamp_profile(p.y), fabsf(p.y - 3.4f) - 3.4f, .22f) * .62f;
        float d = fminf(foot, tube(q, 4.3f, 6.7f, 7.25f, .18f));
        d = fminf(d, tube(q, 1.5f, 6.8f, 14.6f, .15f));
        return fminf(d, tube(q, 1.72f, 13.4f, 14.9f, .12f)); }
    case BULB: { V q = p - v3(55.7f, 0.f, 13.2f); return fminf(rod(q, v3(0.f, 17.6f, 0.f), v3(0.f, 19.3f, 0.f), 2.75f), tube(q, 1.35f, 14.8f, 16.f, .1f)); }
    case FRAME: { V q = p - v3(15.35f, 53.9f, 0.f); float x = fabsf(q.x), y = fabsf(q.y);
        float outer = fmaxf(x - 20.25f, y - 25.1f), inner = fmaxf(x - 18.95f, y - 23.8f);
        float d = round2(outer, fabsf(q.z - 3.9f) - 1.3f, .1f);
        d = fmaxf(d, -fmaxf(inner, 3.5f - q.z));
        return fmaxf(d, -fmaxf(fmaxf(x - 19.4f, y - 24.2f), q.z - 3.1f)); }
    case CARDS: { float d = 1e9f; for (int i = 0; i < 4; i++) { V q = to_card(p, i);
            float th = i == 3 ? .05f : .10f; d = fminf(d, box(q, v3(15.6f, th, 15.6f), .035f) * .9f); } return d; }
    case DOME: { V q = p - v3(55.7f, 0.f, 13.2f); float r = sqrtf(q.x * q.x + q.z * q.z), a = atan2f(q.z, q.x);
        // Straight sides, a round top, drawn in a little at the foot.
        float y = p.y, top = 21.8f, e = y > top ? sqrtf(r * r + (y - top) * (y - top)) : (y < 10.f ? r + .13f * (10.f - y) * (10.f - y) : r);
        float rib = .055f * fabsf(cosf(a * 26.f)) * soft(0.f, 4.f, r);
        float shell = fmaxf(e - 8.05f - rib, 7.62f - e);
        return fmaxf(shell, 7.3f - y) * .6f; }
    case CORD: { V a = v3(60.6f, .30f, 12.9f); float d = 1e9f;
        for (int i = 1; i <= 9; i++) { float t = i / 9.f, x = 60.6f + 51.5f * t * (.45f + .55f * t);
            V b = v3(x, .30f, 12.9f - 5.2f * soft(0.f, .55f, t) * (1.f - .5f * soft(.4f, 1.f, t)) + .5f * sinf(t * 5.f)); d = fminf(d, rod(p, a, b, .27f)); a = b; }
        return d; }
    }
    return 1e9f; }

// where to look for each: low corner, high corner
FN void room_of(const World &w, int id, V &a, V &b) {
    switch (id) {
    case PLINTH: a = v3(-21.8f, .7f, 18.1f); b = v3(21.4f, 5.4f, 52.9f); break;
    case PLATE: a = v3(-21.8f, 5.3f, 18.1f); b = v3(21.4f, 6.5f, 52.9f); break;
    case FEET: a = v3(-20.f, 0.f, 20.f); b = v3(19.6f, .9f, 51.f); break;
    case PLATTER: a = v3(-21.2f, 6.2f, 22.4f); b = v3(9.2f, 9.f, 52.8f); break;
    case RECORD: a = v3(-21.2f, 8.9f, 22.4f); b = v3(9.2f, 10.2f, 52.8f); break;
    case POST: a = v3(12.6f, 6.2f, 21.4f); b = v3(17.8f, 11.1f, 26.6f); break;
    case ARM: { float x0 = 15.2f - 7.f * w.armc, x1 = 15.2f + 27.f * w.armc, z0 = 24.f - 7.f * w.arms, z1 = 24.f + 27.f * w.arms;
        a = v3(fminf(x0, x1) - 3.f, 9.1f, fminf(z0, z1) - 3.f); b = v3(fmaxf(x0, x1) + 3.f, 14.3f, fmaxf(z0, z1) + 3.f); break; }
    case KNOB: a = v3(15.8f, 6.2f, 45.9f); b = v3(18.8f, 8.3f, 48.9f); break;
    case SLEEVE: a = v3(-59.3f, .7f, 38.5f); b = v3(-26.5f, 33.f, 49.f); break;
    case STAND: a = v3(-61.f, 0.f, 37.8f); b = v3(-24.5f, 1.8f, 53.5f); break;
    case LAMP: a = v3(50.f, 0.f, 7.4f); b = v3(61.4f, 15.1f, 19.f); break;
    case BULB: a = v3(52.8f, 14.6f, 10.3f); b = v3(58.6f, 22.2f, 16.1f); break;
    case FRAME: a = v3(-5.f, 28.7f, 2.5f); b = v3(35.7f, 79.2f, 5.3f); break;
    case CARDS: a = v3(26.f, 0.f, 24.6f); b = v3(64.f, 1.9f, 59.6f); break;
    case DOME: a = v3(47.4f, 7.2f, 4.9f); b = v3(64.f, 30.2f, 21.5f); break;
    case CORD: a = v3(60.2f, 0.f, 6.5f); b = v3(112.6f, .65f, 13.6f); break;
    default: a = v3(0.f, 0.f, 0.f); b = a; } }

FN bool slab(V o, V inv, V a, V b, float &t0, float &t1) {
    float x0 = (a.x - o.x) * inv.x, x1 = (b.x - o.x) * inv.x, y0 = (a.y - o.y) * inv.y, y1 = (b.y - o.y) * inv.y, z0 = (a.z - o.z) * inv.z, z1 = (b.z - o.z) * inv.z;
    t0 = fmaxf(t0, fmaxf(fminf(x0, x1), fmaxf(fminf(y0, y1), fminf(z0, z1))));
    t1 = fminf(t1, fminf(fmaxf(x0, x1), fminf(fmaxf(y0, y1), fmaxf(z0, z1))));
    return t0 < t1; }

FN float march(const World &w, int id, V o, V d, float t0, float t1, float sign) {
    float t = t0, e = 1.f;
    for (int i = 0; i < 180 && t < t1; i++) {
        e = sdf(w, id, o + d * t) * sign;
        if (e < .0011f) return t;
        t += fmaxf(e * .96f, .0012f); }
    return t < t1 && e < .03f ? t : -1.f; }

const int ORDER_[] = {0};
FN int nearest(const World &w, V o, V d, float &best, bool glass) {
    int id = -1; V inv = v3(1.f / (fabsf(d.x) < 1e-9f ? 1e-9f : d.x), 1.f / (fabsf(d.y) < 1e-9f ? 1e-9f : d.y), 1.f / (fabsf(d.z) < 1e-9f ? 1e-9f : d.z));
    if (d.y < 0.f) { float t = -o.y / d.y; if (t > 0.f && t < best && o.z + d.z * t < 145.f) { best = t; id = DESK; } }
    if (d.z < 0.f) { float t = -o.z / d.z; if (t > 0.f && t < best) { best = t; id = WALL; } }
    for (int i = 0; i <= CORD; i++) {
        if (i == WALL || i == DESK || (i == DOME && !glass) || (i == ARM && !w.arm)) continue;
        V a, b; room_of(w, i, a, b); float t0 = 0.f, t1 = best;
        if (!slab(o, inv, a, b, t0, t1)) continue;
        float t = march(w, i, o, d, t0, t1, 1.f);
        if (t >= 0.f && t < best) { best = t; id = i; } }
    return id; }
FN bool blocked(const World &w, V o, V d, float far) {
    V inv = v3(1.f / (fabsf(d.x) < 1e-9f ? 1e-9f : d.x), 1.f / (fabsf(d.y) < 1e-9f ? 1e-9f : d.y), 1.f / (fabsf(d.z) < 1e-9f ? 1e-9f : d.z));
    if (o.y + d.y * far < 0.f || o.z + d.z * far < 0.f) return true;
    for (int i = 0; i <= CORD; i++) {
        if (i == WALL || i == DESK || i == DOME || i == BULB || (i == ARM && !w.arm)) continue;
        V a, b; room_of(w, i, a, b); float t0 = 0.f, t1 = far;
        if (slab(o, inv, a, b, t0, t1) && march(w, i, o, d, t0, t1, 1.f) >= 0.f) return true; }
    return false; }

// --- what things are made of
struct Stuff { V paint; float f0, ax, ay; V n, tx; int metal, print, dull; };      // ax along tx, ay across it

FN void grain(const World &w, float x, float z, V &paint, float &rough, float &gx, float &gz) {
    float u = (x - w.wx) * w.wpx, v = (z - w.wz) * w.wpz;
    u = cl(u, 1.f, w.ww - 2.f); v = cl(v, 1.f, w.wh - 2.f);
    int i = (int)u, j = (int)v; float a = u - i, b = v - j; float s[6];
    const float *q = w.wood + 6 * (j * w.ww + i), *r = q + 6 * w.ww;
    for (int c = 0; c < 6; c++) s[c] = (q[c] * (1.f - a) + q[c + 6] * a) * (1.f - b) + (r[c] * (1.f - a) + r[c + 6] * a) * b;
    paint = v3(s[0], s[1], s[2]); rough = s[3]; gx = s[4]; gz = s[5]; }

FN V slope(const World &w, int id, V p) {
    const float e = .0035f;
    float a = sdf(w, id, v3(p.x + e, p.y - e, p.z - e)), b = sdf(w, id, v3(p.x - e, p.y - e, p.z + e));
    float c = sdf(w, id, v3(p.x - e, p.y + e, p.z - e)), d = sdf(w, id, v3(p.x + e, p.y + e, p.z + e));
    return unit(v3(a - b - c + d, -a - b + c + d, -a + b - c + d)); }

__device__ void look(const World &w, int id, V p, V d, Stuff &m) {
    m.metal = 0; m.print = 0; m.dull = 0; m.f0 = .04f; m.ax = m.ay = .3f; m.tx = v3(1.f, 0.f, 0.f);
    if (id == WALL) {
        // Painted plaster: long shallow waves from the trowel, a fine tooth, and a few nicks.
        const float e = .06f; float h[3];
        for (int i = 0; i < 3; i++) { float x = p.x + (i == 1 ? e : 0.f), y = p.y + (i == 2 ? e : 0.f);
            h[i] = .050f * noise(x * .11f + 3.f, y * .16f) + .017f * noise(x * .5f + y * .22f, y * .7f + 9.f)
                 + .0042f * noise(x * 2.3f, y * 2.9f + 31.f) + .0020f * noise(x * 6.1f + 7.f, y * 5.7f) + .0011f * noise(x * 13.f, y * 13.f + 5.f); }
        m.n = unit(v3(-(h[1] - h[0]) / e, -(h[2] - h[0]) / e, 1.f));
        float v = noise(p.x * .05f + 11.f, p.y * .06f) * .06f + noise(p.x * .9f, p.y * 1.3f) * .022f + noise(p.x * 7.f, p.y * 7.f) * .018f;
        m.paint = v3(.66f, .60f, .53f) * (.95f + v); m.f0 = .02f; m.ax = m.ay = .6f; return; }
    if (id == DESK) {
        float r, gx, gz; grain(w, p.x, p.z, m.paint, r, gx, gz);
        float wear = noise(p.x * .06f, p.z * .08f);
        m.n = unit(v3(-gx, 1.f, -gz)); m.ax = r + .05f * wear; m.ay = r * .8f + .05f * wear; m.f0 = .042f; return; }
    m.n = slope(w, id, p);
    if (dot(m.n, d) > 0.f) m.n = m.n - d * (1.02f * dot(m.n, d));
    m.n = unit(m.n);
    float r, gx, gz;
    switch (id) {
    case PLINTH: { // walnut
        float up = fabsf(m.n.z) > .6f ? p.y : p.y * .7f + p.z;
        grain(w, p.x * .8f + 31.f, 40.f + up * 1.35f + (fabsf(m.n.x) > .6f ? p.z : 0.f), m.paint, r, gx, gz);
        m.paint = m.paint * v3(.62f, .82f, .95f) * .8f; m.ax = m.ay = r + .04f; m.n = unit(m.n + v3(0.f, -gz * .6f, 0.f)); break; }
    case PLATE: { float s = noise(p.x * 9.f, p.z * 9.f);
        m.paint = v3(.70f, .635f, .53f) * (.97f + .03f * s); m.ax = m.ay = .24f; m.f0 = .042f;
        float x = p.x - 13.75f, z = p.z - 48.f; if (x * x + z * z < .1f) { m.paint = v3(.01f, .01f, .01f); m.ax = m.ay = .12f; }
        break; }
    case FEET: m.paint = v3(.015f, .015f, .015f); m.ax = m.ay = .5f; break;
    case PLATTER: { V q = p - v3(-6.f, 0.f, 37.6f); m.metal = 1; m.paint = v3(.70f, .67f, .62f);
        m.tx = unit(v3(-q.z, 0.f, q.x)); m.ax = .10f; m.ay = .30f; if (p.y < 6.8f) { m.metal = 0; m.paint = v3(.01f, .01f, .01f); } break; }
    case RECORD: { V q = p - v3(-6.f, 0.f, 37.6f); r = sqrtf(q.x * q.x + q.z * q.z);
        if (r < .36f || p.y > 9.32f) { m.metal = 1; m.paint = v3(.72f, .70f, .67f); m.ax = m.ay = .16f; break; }
        if (m.n.y > .8f && r < 5.f) { m.print = 1; m.ax = m.ay = .34f; m.f0 = .035f; break; }
        m.paint = v3(.0105f, .0098f, .0095f); m.f0 = .085f;
        m.tx = unit(v3(-q.z, 0.f, q.x));
        // Grooves spread light outwards and hardly along themselves; the gaps between songs and the ends are smooth.
        float song = 1.f; const float gap[6] = {14.55f, 12.75f, 11.3f, 9.55f, 8.15f, 6.15f};
        for (int i = 0; i < 6; i++) song *= soft(.03f, .09f, fabsf(r - gap[i]));
        if (r > 14.6f || r < 6.f) song *= .15f;
        float level = noise(r * 5.f, 3.f) * .55f + noise(r * 17.f, 8.f) * .45f;
        m.ax = .055f + .02f * song; m.ay = .10f + song * (.24f + .20f * level);
        m.f0 *= .40f + 1.2f * level;
        if (m.n.y > .8f) { float a = atan2f(q.z, q.x); V out = v3(q.x / r, 0.f, q.z / r);
            m.n = unit(m.n + out * (.018f * (noise(r * 31.f, 1.f) - .5f) * song + .010f * sinf(a * 2.f + 1.f))); }
        break; }
    case POST: { V q = p - v3(15.2f, 0.f, 24.f); m.tx = unit(v3(-q.z, 0.f, q.x));
        if (p.y > 9.32f) { m.metal = 1; m.paint = v3(.55f, .54f, .52f); m.ax = .08f; m.ay = .2f; }
        else if (p.y < 6.87f) { m.metal = 1; m.paint = v3(.60f, .47f, .29f); m.ax = .10f; m.ay = .22f; }
        else { m.paint = v3(.012f, .012f, .013f); m.ax = m.ay = .16f; m.f0 = .05f; } break; }
    case ARM: { V q = to_arm(w, p); r = sqrtf((q.y - 12.32f) * (q.y - 12.32f) + q.z * q.z);
        V along = v3(w.armc, -.058f, w.arms);
        if (q.x < -3.4f) { m.metal = 1; m.paint = v3(.66f, .47f, .27f); m.tx = unit(cross(along, m.n)); m.ax = .06f; m.ay = .15f; }
        else if (q.x < 1.8f && (q.x * q.x + q.z * q.z > .2f)) {
            float t = q.x * q.x + q.z * q.z;
            if (fabsf(q.y - (12.05f - .058f * q.x)) < .42f && fabsf(q.z) < .40f && t > 1.65f) { m.metal = 1; m.paint = v3(.66f, .47f, .27f); m.tx = along; m.ax = .10f; m.ay = .10f; }
            else { m.paint = v3(.014f, .014f, .015f); m.ax = m.ay = .17f; m.f0 = .05f; } }
        else if (q.x < 21.9f) { m.metal = 1; m.paint = v3(.66f, .47f, .27f); m.tx = along; m.ax = .10f; m.ay = .10f; }
        else { m.paint = v3(.016f, .016f, .017f); m.ax = m.ay = .2f; m.f0 = .05f; } break; }
    case KNOB: m.metal = 1; m.paint = v3(.56f, .39f, .22f); m.ax = m.ay = .2f; break;
    case SLEEVE: { V q = to_sleeve(p); m.paint = v3(.10f, .10f, .10f); m.ax = m.ay = .26f;
        if (q.z > .1f && fabsf(q.x) < 15.68f && fabsf(q.y) < 15.68f) { m.print = 1; m.ax = m.ay = .22f; } break; }
    case STAND: { V q = to_stand(p); grain(w, q.x * .9f - 40.f, 90.f + q.z * 1.2f + q.y * 1.7f, m.paint, r, gx, gz);
        m.paint = m.paint * v3(.95f, 1.35f, 1.6f) * .9f; m.ax = m.ay = r + .05f; break; }
    case LAMP: { V q = p - v3(55.7f, 0.f, 13.2f); m.metal = 1; m.tx = unit(v3(-q.z, 0.f, q.x));
        m.paint = v3(.30f, .225f, .155f) * (.9f + .2f * noise(p.y * 2.f, atan2f(q.z, q.x) * 3.f)); m.ax = .16f; m.ay = .30f; break; }
    case FRAME: { V q = p - v3(15.35f, 53.9f, 0.f); float x = fabsf(q.x), y = fabsf(q.y);
        if (m.n.z > .8f && q.z < 3.7f) {                             // under glass
            m.ax = m.ay = .012f; m.f0 = .04f; m.paint = v3(.66f, .62f, .55f);
            float a = x - 13.9f, b = y - 18.75f;
            if (fmaxf(a, b) < 0.f) m.print = 1;
            else if (fmaxf(a, b) < .16f) m.paint = v3(.80f, .77f, .70f);     // the cut edge of the mat
        } else { m.paint = v3(.020f, .015f, .012f); m.dull = 1; } break; }
    case CARDS: { int top = 0; float best = 1e9f; for (int i = 0; i < 4; i++) { V q = to_card(p, i); float e = fabsf(box(q, v3(15.6f, i == 3 ? .05f : .10f, 15.6f), .035f)); if (e < best) { best = e; top = i; } }
        const float tone[4][3] = {{.47f, .36f, .25f}, {.10f, .27f, .33f}, {.60f, .56f, .49f}, {.74f, .72f, .67f}};
        m.paint = v3(tone[top][0], tone[top][1], tone[top][2]); m.ax = m.ay = .38f; m.f0 = .035f;
        V q = to_card(p, top); if (top == 3 && m.n.y > .7f && fabsf(q.x) < 15.55f && fabsf(q.z) < 15.55f) m.print = 1; break; }
    case CORD: m.paint = v3(.02f, .016f, .014f); m.ax = m.ay = .35f; break;
    default: m.paint = v3(.5f, .5f, .5f); } }

// --- the lights
FN float room_light(V o, V d) {         // what shiny things see of the rest of the room
    float t = (235.f - o.y) / (fabsf(d.y) < 1e-6f ? 1e-6f : d.y);
    float e = .010f + .030f * soft(-.2f, 1.f, d.y);
    if (t > 0.f) { float x = o.x + d.x * t, z = o.z + d.z * t;
        e += .62f * soft(118.f, 88.f, fabsf(x + 25.f)) * soft(70.f, 45.f, fabsf(z - 175.f)); }
    return e; }
#define FILL 88000.f
__device__ bool lamp_point(int which, V p, unsigned &s, V &d, float &far, float &power) {
    V q; float a = rnd(s), b = rnd(s), c = rnd(s); power = 0.f;
    if (which == 0) q = v3(-52.5f + 5.f * (a - .5f), 3.f + 12.f * b, 12.f + 3.f * (c - .5f));
    else if (which == 1) {
        float x = 18.3f, y = 23.2f, long_ = 4.f * (x + y), t = a * long_; float w_ = 1.f * (b - .5f);
        if (t < 2.f * x) q = v3(t - x, -y + w_, 0.f); else if (t < 4.f * x) q = v3(t - 3.f * x, y + w_, 0.f);
        else if (t < 4.f * x + 2.f * y) q = v3(-x + w_, t - 4.f * x - y, 0.f); else q = v3(x + w_, t - 4.f * x - 3.f * y, 0.f);
        q = q + v3(15.35f, 53.9f, 2.55f); }
    else if (which == 2) { float u = 2.f * a - 1.f, r = sqrtf(1.f - u * u) * 2.5f, t = b * 6.2831853f;
        q = v3(55.7f + r * cosf(t), 18.4f + u * 3.2f, 13.2f + r * sinf(t)); }
    else q = v3(-35.f + 230.f * (a - .5f), 205.f + 60.f * (b - .5f), 285.f - 70.f * (b - .5f));
    d = q - p; float dd = dot(d, d); far = sqrtf(dd); d = d * (1.f / far); dd = fmaxf(dd, 4.f);
    if (which == 0) power = 95.f / dd;
    if (which == 1) power = 185.f * fmaxf(0.f, d.z) / dd;                    // shines at the wall
    if (which == 2) { power = 118.f / dd;
        V h = p - v3(55.7f, 0.f, 13.2f); float r = sqrtf(h.x * h.x + h.z * h.z);
        if (r > 8.3f || p.y < 7.2f || p.y > 30.f) power *= .80f;               // through the glass
    }
    if (which == 3) power = FILL * fmaxf(0.f, d.y * .58f + d.z * .815f) / dd * .33f;
    far -= .01f; return power > 0.f; }

FN float ggx(V n, V tx, V v, V l, float ax, float ay, float f0, float &F) {
    V h = unit(v + l); float nh = dot(n, h), nv = fmaxf(dot(n, v), 1e-3f), nl = dot(n, l), vh = fmaxf(dot(v, h), 0.f);
    V ty = cross(n, tx); float hx = dot(h, tx) / ax, hy = dot(h, ty) / ay, k = hx * hx + hy * hy + nh * nh;
    float D = 1.f / (3.14159f * ax * ay * k * k);
    float a = .5f * (ax + ay); a = a * a;
    float gv = nl * sqrtf(nv * nv * (1.f - a) + a), gl = nv * sqrtf(nl * nl * (1.f - a) + a);
    F = f0 + (1.f - f0) * powf(1.f - vh, 5.f);
    return D * .5f / fmaxf(gv + gl, 1e-6f) * F; }

__global__ void trace(float *out, const float *wood, int ww, int wh, int wide, int tall, int row, int rows, int samples, unsigned seed, int mode,
                      double left_, double top_, double scale_, double armc, double arms, int arm, int cross_) {
    int i = blockIdx.x * blockDim.x + threadIdx.x, px = i % wide, py = row + i / wide;
    if (py >= row + rows || py >= tall) return;
    float left = left_, top = top_, scale = scale_;
    { float u = left + px / scale, v = top + py / scale; if (cross_ && (u < -6.f || u > 1606.f) && (v < 40.f || v > 1030.f)) return; }
    World w; w.wood = wood; w.ww = ww; w.wh = wh; w.wx = -110.f; w.wz = 0.f; w.wpx = 12.f; w.wpz = 26.f;
    w.armc = armc; w.arms = arms; w.arm = arm;
    unsigned s = ((unsigned)(py * wide + px)) * 26699u + seed * 7919u + 17u; rnd(s); rnd(s); rnd(s);
    float sum[18]; for (int c = 0; c < 18; c++) sum[c] = 0.f;
    const V eye = v3(0.f, 201.5f, 511.f);
    for (int n = 0; n < samples; n++) {
        // A slightly soft lens: a sample falls round the pixel like a small bell.
        float gx = rnd(s) + rnd(s) - .5f, gy = rnd(s) + rnd(s) - .5f;
        float u = left + (px + gx) / scale, v = top + (py + gy) / scale;
        V d = unit(v3((u - 820.f) / 5700.f, -(v + 1682.f) / 5700.f, -1.f));
        float skip = fminf(445.f / -d.z, (201.5f - .4f) / -d.y) - 2.f;
        if (v < 200.f) skip = 445.f / -d.z;
        V o = eye + d * skip, pay = v3(1.f, 1.f, 1.f);
        bool sharp = true, print = false; int inside = 0, plain = 0;
        for (int bounce = 0; bounce < 16; bounce++) {
            float t = 900.f; int id;
            if (inside) {
                t = march(w, DOME, o, d, .01f, 40.f, -1.f); if (t < 0.f) break; id = DOME;
            } else id = nearest(w, o, d, t, true);
            if (bounce == 0 && mode == 1 && id != ARM) break;        // only the arm
            if (bounce == 0 && mode == 2 && id == ARM) break;        // only what is behind it
            if (bounce == 0 && id == ARM) sum[17] += 1.f;
            #define ADD(L, c, rgb) { V q_ = (rgb); if (plain > 0) { float m_ = fmaxf(q_.x, fmaxf(q_.y, q_.z)); if (m_ > .30f) q_ = q_ * (.30f / m_); } \
                if (print) sum[12 + (L)] += (q_.x + q_.y + q_.z) / 3.f; else { sum[(L) * 3] += q_.x; sum[(L) * 3 + 1] += q_.y; sum[(L) * 3 + 2] += q_.z; } }
            if (id < 0) { if (sharp) ADD(3, 0, pay * room_light(o, d)); break; }
            V p = o + d * t;
            if (id == BULB) {
                if (sharp) { V nn = slope(w, BULB, p); float c = fabsf(dot(nn, d)); float e = p.y < 15.9f ? .10f : .55f + 1.05f * c * c; ADD(2, 0, pay * e); }
                break; }
            if (id == DOME) {
                V nn = slope(w, DOME, p);
                // The glass is drawn, not polished: it softens what is behind it a little, and holds some of the glow.
                nn = unit(nn + v3(rnd(s) - .5f, rnd(s) - .5f, rnd(s) - .5f) * .045f);
                if (!inside) { V b = p - v3(55.7f, 18.4f, 13.2f); float dd = dot(b, b); V bu = b * (1.f / sqrtf(dd));
                    ADD(2, 0, pay * (.62f / dd * (.35f + .65f * fabsf(dot(bu, nn))))); }
                V f = inside ? nn * -1.f : nn;
                float c = -dot(d, f); if (c < 1e-3f) { c = 1e-3f; }
                float eta = inside ? 1.5f : 1.f / 1.5f, k = 1.f - eta * eta * (1.f - c * c), R = 1.f, ct = 0.f;
                if (k > 0.f) { ct = sqrtf(k); float n1 = inside ? 1.5f : 1.f, n2 = inside ? 1.f : 1.5f;
                    float a = (n1 * c - n2 * ct) / (n1 * c + n2 * ct), b = (n1 * ct - n2 * c) / (n1 * ct + n2 * c); R = .5f * (a * a + b * b); }
                if (inside) pay = pay * v3(expf(-.035f * t), expf(-.055f * t), expf(-.10f * t));
                if (rnd(s) < R) { d = unit(d + f * (2.f * c)); o = p + f * .01f; }
                else { d = unit(d * eta + f * (eta * c - ct)); o = p - f * .01f; inside = !inside; }
                continue; }
            Stuff m; look(w, id, p, d, m);
            V view = d * -1.f; float nv = fmaxf(dot(m.n, view), 1e-3f);
            if (bounce == 0 && m.print && !print) sum[16] += 1.f;
            V flat = m.paint;
            if (m.print) {
                // Straight at it, its paint is the song's: only light is kept. In a mirror it is a middling grey.
                flat = (bounce == 0) ? v3(1.f, 1.f, 1.f) : id == FRAME ? v3(.03f, .03f, .03f) : id == CARDS ? v3(.68f, .66f, .62f) : v3(.10f, .10f, .10f); }
            V tx = unit(m.tx - m.n * dot(m.tx, m.n)), ty = cross(m.n, tx);
            o = p + m.n * .012f;
            bool mirror = m.ax < .03f;
            float Fv = m.dull ? 0.f : m.f0 + (1.f - m.f0) * powf(1.f - nv, 5.f);
            bool first = m.print && bounce == 0;
            int from = 0, to = 4; float many = 1.f;
            if (plain > 1) { from = (int)(rnd(s) * 4.f); if (from > 3) from = 3; to = from + 1; many = 4.f; }
            for (int L = from; L < to; L++) {
                V l; float far, power; if (!lamp_point(L, p, s, l, far, power)) continue;
                float nl = dot(m.n, l); if (nl <= 0.f) continue;
                if (blocked(w, o, l, far)) continue;
                float FF, sp = mirror || m.dull ? 0.f : ggx(m.n, tx, view, l, m.ax, m.ay, m.f0, FF);
                float g = nl * power * many;
                if (m.metal) { ADD(L, 0, pay * m.paint * (sp / fmaxf(FF, 1e-4f) * g)); }
                else {
                    V dif = pay * flat * ((1.f - Fv) * .31831f * g);
                    if (first) { sum[12 + L] += (dif.x + dif.y + dif.z) / 3.f; ADD(L, 0, pay * (sp * g)); }
                    else { ADD(L, 0, dif + pay * (sp * g)); } } }
            // On to the next.
            float choose = m.metal ? 1.f : m.dull ? 0.f : cl(Fv * 1.6f + .04f, .05f, .9f);
            if (rnd(s) < choose) {
                float a = 6.2831853f * rnd(s), q = rnd(s), r = sqrtf(q / fmaxf(1e-5f, 1.f - q)); r = fminf(r, 6.f);
                V h = unit(tx * (m.ax * r * cosf(a)) + ty * (m.ay * r * sinf(a)) + m.n);
                V l = d - h * (2.f * dot(d, h)); if (dot(l, m.n) <= 1e-3f) break;
                float vh = fmaxf(0.f, dot(view, h)), FF = m.f0 + (1.f - m.f0) * powf(1.f - vh, 5.f);
                pay = m.metal ? pay * m.paint : pay * (FF / choose);
                sharp = mirror; d = unit(l);
                // Lamps are sampled on their own, but the ceiling's glow and dim room are only seen this way.
                if (!mirror) sharp = false;
                plain += !mirror;
            } else {
                if (first) print = true;
                pay = pay * flat * ((1.f - Fv) / (1.f - choose));
                float a = 6.2831853f * rnd(s), q = rnd(s), b = sqrtf(q);
                d = unit(tx * (b * cosf(a)) + ty * (b * sinf(a)) + m.n * sqrtf(1.f - q)); sharp = false; plain++;
            }
            if (plain > 4) break;
            if (plain > 1) { float q = cl(fmaxf(pay.x, fmaxf(pay.y, pay.z)), .05f, 1.f); if (rnd(s) > q) break; pay = pay * (1.f / q); }
        }
    }
    float *cell = out + 18 * (py * wide + px);
    for (int c = 0; c < 18; c++) if (sum[c] == sum[c] && sum[c] < 1e12f) cell[c] += sum[c];
}

// What is seen first, for tidying up the grain: paint, which way it faces, what it is.
__global__ void guide(float *out, const float *wood, int ww, int wh, int wide, int tall, int row, int rows, int samples, unsigned seed,
                      double left_, double top_, double scale_, double armc, double arms, int arm) {
    int i = blockIdx.x * blockDim.x + threadIdx.x, px = i % wide, py = row + i / wide;
    if (py >= row + rows || py >= tall) return;
    float left = left_, top = top_, scale = scale_;
    World w; w.wood = wood; w.ww = ww; w.wh = wh; w.wx = -110.f; w.wz = 0.f; w.wpx = 12.f; w.wpz = 26.f; w.armc = armc; w.arms = arms; w.arm = arm;
    unsigned s = ((unsigned)(py * wide + px)) * 26699u + seed * 7919u + 17u; rnd(s); rnd(s); rnd(s);
    float sum[8]; for (int c = 0; c < 8; c++) sum[c] = 0.f;
    for (int n = 0; n < samples; n++) {
        float gx = rnd(s) + rnd(s) - .5f, gy = rnd(s) + rnd(s) - .5f, u = left + (px + gx) / scale, v = top + (py + gy) / scale;
        V d = unit(v3((u - 820.f) / 5700.f, -(v + 1682.f) / 5700.f, -1.f));
        float skip = fminf(445.f / -d.z, (201.5f - .4f) / -d.y) - 2.f; if (v < 200.f) skip = 445.f / -d.z;
        V o = v3(0.f, 201.5f, 511.f) + d * skip; float t = 900.f; int id = nearest(w, o, d, t, true); if (id < 0) continue;
        Stuff m; m.paint = v3(0.f, 0.f, 0.f); m.n = v3(0.f, 0.f, 0.f); m.print = 0; if (id != DOME && id != BULB) look(w, id, o + d * t, d, m);
        sum[0] += m.metal ? 0.f : m.paint.x; sum[1] += m.metal ? 0.f : m.paint.y; sum[2] += m.metal ? 0.f : m.paint.z; sum[3] += m.n.x; sum[4] += m.n.y; sum[5] += m.n.z; sum[6] += id; sum[7] += (float)id * id; }
    float *cell = out + 8 * (py * wide + px); for (int c = 0; c < 8; c++) cell[c] += sum[c] / samples;
}
"""


def wood(seed=5):
    """Red-brown boards with the grain along x: red, green, blue, how dull, and the slope both ways."""
    x0, z0, wide, deep, fx, fz = DESK_TEXTURE
    w, h = round(wide * fx), round(deep * fz)
    generator = torch.Generator(device="cuda").manual_seed(seed)

    def cells(cx, cz):
        """Soft noise, 0 to 1, with features cx by cz centimetres large."""
        a, b = max(2, round(deep / cz)) + 3, max(2, round(wide / cx)) + 3
        g = torch.rand((1, 1, a, b), device="cuda", generator=generator)
        return F.interpolate(g, (h, w), mode="bicubic", align_corners=True)[0, 0].clamp(0, 1)

    z = torch.linspace(0, deep, h, device="cuda")[:, None]
    warp = 7. * (cells(85, 26) - .5) + 2.2 * (cells(38, 9) - .5) + .5 * (cells(16, 2.2) - .5)
    ring = (z + warp) * .62 + 1.6 * cells(150, 14)
    t = ring - ring.floor()
    late = t ** 2.2 * (1 - ((t - .9) / .1).clamp(0, 1))              # each year darkens, then starts afresh
    fibre = .45 * cells(14, .16) + .35 * cells(26, .38) + .2 * cells(7, .075)
    figure = cells(9, 3.2) * .5 + cells(34, 7) * .5
    pore = ((cells(1.5, .085) * .6 + cells(2.6, .1) * .4 - .66) / .09).clamp(0, 1) * (.35 + .65 * (1 - late))
    dark = (.10 + .42 * late + .55 * (fibre - .42) + .32 * (figure - .5)).clamp(0, 1)
    light, deep_ = torch.tensor([.262, .078, .031], device="cuda"), torch.tensor([.088, .0205, .0098], device="cuda")
    paint = light * (1 - dark[..., None]) + deep_ * dark[..., None]
    paint = paint * (1 - .55 * pore[..., None])
    dull = .27 + .05 * (fibre - .5) + .10 * pore + .03 * figure
    height = .0022 * (fibre - .5) - .0030 * pore + .0012 * late
    gz, gx = torch.gradient(height)
    return torch.cat((paint, dull[..., None], (gx * fx)[..., None], (gz * fz).clamp(-.2, .2)[..., None] * .55), 2).float().contiguous()


def arm_angle(fraction):
    """Which way the arm points when so much of the song has played: from the pivot, in the x, z plane."""
    radius = OUTER + (INNER - OUTER) * fraction
    dx, dz = SPINDLE[0] - PIVOT[0], SPINDLE[1] - PIVOT[1]
    far = math.hypot(dx, dz)
    turn = math.acos(max(-1., min(1., (REACH ** 2 + far ** 2 - radius ** 2) / (2 * REACH * far))))
    # The needle stands beside the arm's own line, because its shell is turned in.
    bent = math.atan2(22. * 0. + 3.7 * .3907, 22. + 3.7 * .9205)
    return math.atan2(dz, dx) - turn - bent


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("out"); a.add_argument("--scale", type=float, default=1.6); a.add_argument("--samples", type=int, default=900)
    a.add_argument("--view", default="-280,-330,1880,1270", help="left, top, right and bottom, in units")
    a.add_argument("--only", default="room,guide"); a.add_argument("--rest", type=float, default=.35, help="rest after a piece of work, as a share of it")
    a.add_argument("--arm", type=float, default=-1., help="for a look: the room with the arm this far through a song")
    a.add_argument("--keys", type=int, default=16); a.add_argument("--piece", type=int, default=96); a.add_argument("--each", type=int, default=4)
    o = a.parse_args()
    kernel = torch.cuda._compile_kernel(KERNEL, "trace")
    boards = wood()
    result = {"scale": o.scale}

    def shoot(view, samples, mode=0, arm=None, cross=0, seed=0):
        left, top, right, bottom = view
        columns, rows = round((right - left) * o.scale), round((bottom - top) * o.scale)
        out = torch.zeros((rows, columns, CHANNELS), device="cuda")
        c, s = (math.cos(arm), math.sin(arm)) if arm is not None else (1., 0.)
        done = 0
        while done < samples:
            for row in range(0, rows, o.piece):
                t = time.time()
                count = min(o.piece, rows - row) * columns
                kernel(grid=((count + 255) // 256, 1, 1), block=(256, 1, 1),
                       args=[out, boards, boards.shape[1], boards.shape[0], columns, rows, row, o.piece, o.each, 1 + done + seed, mode,
                             float(left), float(top), float(o.scale), c, s, int(arm is not None), cross])
                torch.cuda.synchronize()
                time.sleep((time.time() - t) * o.rest)
            done += o.each
        return (out / done).cpu().numpy()

    began = time.time()
    view = tuple(float(v) for v in o.view.split(","))
    result["view"] = view
    parts = o.only.split(",")
    if "room" in parts:
        result["room"] = shoot(view, o.samples, arm=arm_angle(o.arm) if o.arm >= 0 else None, cross=1)
        print("room", result["room"].shape, round(time.time() - began), "s", flush=True)
    if "guide" in parts:
        look = torch.cuda._compile_kernel(KERNEL, "guide")
        columns, rows = round((view[2] - view[0]) * o.scale), round((view[3] - view[1]) * o.scale)
        out = torch.zeros((rows, columns, 8), device="cuda")
        c, s = (math.cos(arm_angle(o.arm)), math.sin(arm_angle(o.arm))) if o.arm >= 0 else (1., 0.)
        for row in range(0, rows, o.piece):
            count = min(o.piece, rows - row) * columns
            look(grid=((count + 255) // 256, 1, 1), block=(256, 1, 1),
                 args=[out, boards, boards.shape[1], boards.shape[0], columns, rows, row, o.piece, 32, 1, float(view[0]), float(view[1]), float(o.scale), c, s, int(o.arm >= 0)])
            torch.cuda.synchronize()
        result["guide"] = out.cpu().numpy()
    if "arm" in parts:
        spot = (770., 470., 1100., 740.)
        result["arm_view"] = spot
        angles = [arm_angle(k / (o.keys - 1)) for k in range(o.keys)]
        result["arm_angles"] = np.array(angles)
        bare = shoot(spot, o.samples, 2, None, seed=5)
        lit, behind = [], []
        for angle in angles:
            lit.append(shoot(spot, o.samples, 1, angle, seed=9)); behind.append(shoot(spot, o.samples, 2, angle, seed=5))
        result["arm_bare"], result["arm"], result["arm_behind"] = bare, np.stack(lit), np.stack(behind)
        print("arm", len(angles), "places", round(time.time() - began), "s", flush=True)
    np.savez(o.out, **result)
    print("wrote", o.out, round(time.time() - began), "s")


if __name__ == "__main__":
    main()
