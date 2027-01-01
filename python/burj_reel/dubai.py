"""Burj Khalifa and the Dubai Fountain, drawn in 3D as points of light.

Everything in the scene is a point in space (metres): the tower's lights, the
windows of the skyline, every spark and every drop of water. Each frame the
camera drifts a little, the points are projected onto the screen, mirrored into
the lake, and a bloom pass gives them their glow. Below the scene an editor
panel types out show.py in time with the cues it describes.

show.py is the part to play with. Needs numpy, Pillow and ffmpeg.
"""
import argparse
import heapq
import math
import re
import shutil
import subprocess
import sys
import tempfile
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920            # the finished video
SH = 1180                    # height of the scene; the editor sits below it
HORIZON = 640                # screen row of the horizon
FOCAL, CAM_DIST, CAM_H = 1250.0, 1500.0, 250.0
BODY = 637.0                 # the wings end here; above is the core, then the needle
# Each wing's reach at each height, read off an elevation drawing: (below this height, reach as seen from the
# front), for the wing facing us, the one to the right and the one to the left. They stop at different heights.
WING_STEPS = (
    ((600, 20), (510, 37), (365, 50), (245, 60), (140, 71)),
    ((637, 24), (472, 41), (331, 54), (223, 63), (120, 76)),
    ((637, 21), (546, 44), (397, 60), (265, 74), (157, 88)),
)
BANDS = (546, 422, 265, 141, 58)   # mechanical floors: bands of brighter light
ARC_R, RING_X, RING_R = 330.0, 400.0, 55.0   # the fountain's arc and the ring at each end
WATER_GAIN = 0.10             # how brightly the fountain is lit
REFLECT = 1.0                 # how strongly the lake mirrors the scene
SLIM = 1.0                    # the tower's width, as a share of the drawing's
G_SPARK, G_WATER = 90.0, 60.0
BG = np.array([4, 6, 14], np.float32) / 255

DIGITS = {
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111",
    "3": "111001111001111", "4": "101101111001001", "5": "111100111001111",
    "6": "111100111101111", "7": "111001010010010", "8": "111101111101111",
    "9": "111101111001111",
}

_stage = {"fountain": None}


def rgb(hex_color):
    return np.array([int(hex_color[i:i + 2], 16) for i in (1, 3, 5)], np.float32) / 255


GOLD = rgb("#FFC46B")


# ── the public API used by show.py ──────────────────────────────────────────
class Fountain:
    def __init__(self, jets=138):
        self.jets, self.modes = jets, [(0.0, "idle")]
        _stage["fountain"] = self

    def wave(self, at):
        self.modes.append((at, "wave"))

    def sway(self, at):
        self.modes.append((at, "sway"))

    def shoot(self, at):
        self.modes.append((at, "shoot"))


class Burj:
    def __init__(self, height=828):
        self.height, self.cues, self.count = height, [], (0.0, 0.0)

    def countdown(self, seconds, at=0):
        self.count = (at, at + seconds)

    def chase(self, color, at):
        self.cues.append((at, "chase", rgb(color)))

    def fans(self, color, at):
        self.cues.append((at, "fans", rgb(color)))

    def spiral(self, color, at):
        self.cues.append((at, "spiral", rgb(color)))

    def waterfall(self, color, at):
        self.cues.append((at, "waterfall", rgb(color)))

    def crown(self, color, at):
        self.cues.append((at, "crown", rgb(color)))

    def finale(self, at):
        self.cues.append((at, "finale", rgb("#FFF4DC")))

    def render(self, seconds=32):
        ap = argparse.ArgumentParser(description="Render the Burj Khalifa New Year reel")
        ap.add_argument("--out", default="Burj_New_Year.mp4")
        ap.add_argument("--fps", type=int, default=30)
        ap.add_argument("--preview", type=float, metavar="SECOND", help="save one frame as preview.png instead")
        ap.add_argument("--font", help="monospace .ttf for the editor panel")
        ap.add_argument("--silent", action="store_true", help="leave out the sound")
        ap.add_argument("--seed", type=int, default=7)
        args = ap.parse_args()
        run(self, _stage["fountain"] or Fountain(), seconds, args)


# ── the scene ───────────────────────────────────────────────────────────────
class Scene:
    def __init__(self, burj, fountain, seed):
        self.rng = rng = np.random.default_rng(seed)
        self.burj, self.fountain = burj, fountain
        self.top = float(burj.height)
        self.t = 0.0
        self.sparks = np.zeros((0, 15), np.float32)     # x y z vx vy vz life max r g b drag grav bright trail
        self.new = []
        self.water = np.zeros((0, 10), np.float32)      # x y z vx vy vz r g b bright
        self.trail = np.zeros((SH, W, 3), np.float32)   # light left behind by sparks
        self.trail_r = np.zeros((SH, W, 3), np.float32) # and its mirror image in the lake
        self.haze = None
        self.sounds = []                                # (time, kind, size) for the soundtrack
        self.glitter = rng.random((6, SH - HORIZON, W // 7 + 1)).astype(np.float32)
        self.events, self.n = [], 0
        self.cues = sorted(burj.cues, key=lambda c: c[0])
        self.strobe_until = 0.0
        self.pulse = 1.0                                # extra facade brightness, for beats
        self.tint = np.array([0.55, 0.75, 1.0], np.float32)
        self.tint_to = self.tint.copy()
        self.next_shell = 1e9
        self._tower(rng)
        self._city(rng)
        self._fountain()
        ys, xs = rng.integers(0, HORIZON - 40, 260), rng.integers(0, W, 260)
        self.stars = (ys, xs, rng.random(260) * 6.28, 0.5 + rng.random(260) * 2)
        g = np.clip(np.arange(SH) / HORIZON, 0, 1)[:, None]
        self.sky = (BG * (1 - g) + np.array([0.035, 0.03, 0.075]) * g ** 2 + np.array([0.05, 0.028, 0.02]) * g ** 10)
        self.sky = np.repeat(self.sky[:, None, :], W, 1).astype(np.float32)
        self.sky[HORIZON:] = self.sky[np.clip(HORIZON - 1 - np.arange(SH - HORIZON), 0, None)] * 0.45 + np.array([0.004, 0.008, 0.02])   # the lake mirrors the sky

    # the tower: a slim core with three wings 120 degrees apart. Each wing is a stack of tubes that stop at
    # different heights, so the shoulders climb around the building until only the core and the needle are left.
    def _wing_len(self, y, k):
        reach = 0.0
        for below, r in WING_STEPS[k]:
            if y < below:
                reach = r
        return reach / (1.0 if k == 0 else 0.87)                     # the side wings are seen at an angle

    def _tower(self, rng):
        pts, nrm, glow, terraces = [], [], [], []

        def add(xz, n, g, y):
            pts.append((xz[0], xz[1], y)), nrm.append((n[0], n[1]))
            glow.append(g * (2.0 if min(abs(y - b) for b in BANDS) < 3 else 1.0))

        for k in range(3):
            a = math.radians(-90 + 120 * k)
            d, p = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
            for y in np.arange(0, BODY, 2.4):
                L, wv = self._wing_len(y, k), 9 + 4 * (1 - y / BODY)
                if L <= 0:
                    continue
                for s in (-1, 1):                                    # the long faces: vertical fins of light
                    for r in np.arange(6, L - 1, 6.0):
                        add(d * r + p * s * wv, p * s, 1.0, y)
                    add(d * L + p * s * wv, d * 0.7 + p * s * 0.7, 2.0, y)       # the corner of the tube
                for u in (-0.4, 0.4):
                    add(d * L + p * u * wv, d, 1.2, y)               # its flat end
            for below, _ in WING_STEPS[k]:                           # each setback: a lit roof and a firing position
                lo, hi, wv = self._wing_len(below + 1, k), self._wing_len(below - 1, k), 9 + 4 * (1 - below / BODY)
                for r in np.arange(max(lo, 6), hi + 0.1, 3.0):
                    for u in np.arange(-wv, wv + 0.1, 3.0):
                        add(d * r + p * u, (0.0, -1.0), 2.4, below)
                terraces.append((below, *(d * hi), *d, k, 0))
        needle = 729.0
        for y in np.arange(0, self.top, 2.4):                        # the core, then the needle
            r = 9.0 if y < needle else 3.2 * (1 - (y - needle) / (self.top - needle)) + 0.6
            for a in np.linspace(0, math.tau, 8 if y < needle else 4, endpoint=False):
                add((r * math.cos(a), r * math.sin(a)), (math.cos(a), math.sin(a)), 0.9 if y < BODY else 1.7, y)
        for y in np.arange(BODY + 14, self.top, 19):                 # firing positions all the way up the spire
            for k in range(3):
                a = math.radians(-90 + 120 * k)
                terraces.append((y, 0.0, 0.0, math.cos(a), math.sin(a), k, 0))
        pts, nrm = np.array(pts, np.float32), np.array(nrm, np.float32)
        pts[:, :2] *= SLIM
        self.tw = np.stack([pts[:, 0], pts[:, 2], pts[:, 1]], 1)     # -> x, y (up), z
        self.tw_n = nrm
        self.tw_rand = rng.random(len(pts)).astype(np.float32)
        self.tw_base = ((0.6 + 0.4 * self.tw_rand) * np.array(glow)).astype(np.float32)
        terraces.sort()
        self.terraces = np.array(terraces, np.float32)               # y, x, z, dx, dz, wing, tier
        self.terraces[:, 6] = np.arange(len(terraces))
        self.terraces[:, 1:3] *= SLIM

    def _city(self, rng):
        pts, nrm, col = [], [], []
        for _ in range(150):
            a, r = rng.uniform(0, math.tau), rng.uniform(330, 1500)
            x, z = r * math.cos(a), r * math.sin(a) * 0.8 + 260
            if z < -60:                                             # keep the lake side clear
                continue
            w, d, h = rng.uniform(25, 60), rng.uniform(25, 60), rng.uniform(90, 430) * (1.3 - r / 1900)
            warm = np.array([1.0, rng.uniform(0.65, 0.9), rng.uniform(0.35, 0.8)])
            for face, (nx, nz) in enumerate(((0, -1), (1, 0), (-1, 0), (0, 1))):
                span = w if nx == 0 else d
                for u in np.arange(-span / 2, span / 2, 5.0):
                    for y in np.arange(4, h, 5.0):
                        if rng.random() < 0.28:
                            pts.append((x + (u if nx == 0 else nx * w / 2), y, z + (u if nz == 0 else nz * d / 2)))
                            nrm.append((nx, nz))
                            col.append(warm * rng.uniform(0.3, 1.0))
        for a in np.linspace(0, math.tau, 520, endpoint=False):      # promenade lights around the lake
            pts.append((600 * math.cos(a), 1.0, -420 + 330 * math.sin(a)))
            nrm.append((0, -1))
            col.append(np.array([1.0, 0.75, 0.45]) * 1.6)
        self.city = np.array(pts, np.float32)
        self.city_n = np.array(nrm, np.float32)
        self.city_col = np.array(col, np.float32)

    def _fountain(self):
        n = self.fountain.jets
        arc = max(8, n - 48)
        a = np.linspace(math.radians(205), math.radians(335), arc)   # one long arc facing the camera
        x, z = ARC_R * np.cos(a), -330 + ARC_R * 0.9 * np.sin(a) * 0.55
        tx, tz = -np.sin(a), np.cos(a) * 0.55
        for cx in (-RING_X, RING_X):                                       # and a ring at each end
            b = np.linspace(0, math.tau, 24, endpoint=False)
            x, z = np.append(x, cx + RING_R * np.cos(b)), np.append(z, -400 + RING_R * np.sin(b))
            tx, tz = np.append(tx, np.cos(b)), np.append(tz, np.sin(b))   # rings lean outwards
        norm = np.hypot(tx, tz)
        self.noz = np.stack([x, z, tx / norm, tz / norm], 1).astype(np.float32)
        self.noz_i = np.arange(len(x), dtype=np.float32)
        self.arc = arc

    # ── camera ──────────────────────────────────────────────────────────────
    def project(self, p, mirror=False):
        th = 0.22 * math.sin(self.t * 0.21 - 0.6)                    # a slow drift around the tower
        c, s = math.cos(th), math.sin(th)
        xr, zr = p[:, 0] * c + p[:, 2] * s, -p[:, 0] * s + p[:, 2] * c
        depth = zr + CAM_DIST
        y = -p[:, 1] if mirror else p[:, 1]
        k = FOCAL / np.maximum(depth, 1)
        return W / 2 + xr * k, HORIZON - (y - CAM_H) * k, (CAM_DIST / np.maximum(depth, 1)) ** 2, c, s

    @staticmethod
    def splat(buf, sx, sy, col):
        xi, yi = np.rint(sx).astype(np.int64), np.rint(sy).astype(np.int64)
        ok = (xi >= 0) & (xi < W) & (yi >= 0) & (yi < SH)
        idx = (yi[ok] * W + xi[ok]) * 3
        col = col[ok]
        flat = buf.reshape(-1)
        for ch in range(3):
            flat += np.bincount(idx + ch, weights=col[:, ch], minlength=flat.size).astype(np.float32)

    @staticmethod
    def fatten(a):
        """Grow every lit pixel into a small bead."""
        out = a.copy()
        out[1:] += a[:-1] * 0.55
        out[:-1] += a[1:] * 0.55
        out[:, 1:] += a[:, :-1] * 0.55
        out[:, :-1] += a[:, 1:] * 0.55
        return out

    # ── pyrotechnics ────────────────────────────────────────────────────────
    def at(self, when, fn, *args):
        self.n += 1
        heapq.heappush(self.events, (when, self.n, fn, args))

    def emit(self, pos, vel, life, col, drag, grav, bright=1.0, trail=0.0):
        vel = np.atleast_2d(np.asarray(vel, np.float32))
        p = np.zeros((len(vel), 15), np.float32)
        p[:, 0:3], p[:, 3:6] = pos, vel
        p[:, 6] = p[:, 7] = life
        p[:, 8:11], p[:, 11], p[:, 12], p[:, 13], p[:, 14] = col, drag, grav, bright, trail
        self.new.append(p)

    def comet(self, ter, elev, speed, col, life=1.2, n=3):
        """Shoot comets outward from a terrace; elev is degrees above horizontal."""
        y, x, z, dx, dz = ter[:5]
        a = math.radians(elev) + self.rng.uniform(-0.06, 0.06, n)
        yaw = self.rng.uniform(-0.12, 0.12, n)
        hx, hz = dx * np.cos(yaw) - dz * np.sin(yaw), dx * np.sin(yaw) + dz * np.cos(yaw)
        sp = speed * self.rng.uniform(0.8, 1.0, n)
        vel = np.stack([hx * np.cos(a) * sp, np.sin(a) * sp, hz * np.cos(a) * sp], 1)
        self.emit((x, y, z), vel, life, col, 1.5, 0.5, 1.0, 1.0)
        if self.rng.random() < 0.10:
            self.sounds.append((self.t, "pop", 0.3))

    def burst(self, pos, col, kind="peony", size=1.0):
        rng, n = self.rng, 460
        v = rng.normal(size=(n, 3))
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        if kind == "ring":
            v[:, 1] *= 0.08
            v /= np.linalg.norm(v, axis=1, keepdims=True)
            sp, life, drag, grav = rng.uniform(190, 205, n), rng.uniform(1.0, 1.5, n), 1.7, 0.8
        elif kind == "willow":
            sp, life, drag, grav, col = rng.uniform(60, 190, n), rng.uniform(2.2, 3.4, n), 1.2, 1.0, GOLD
        else:
            sp, life, drag, grav = 210 * rng.uniform(0.25, 1, n) ** 0.5, rng.uniform(1.0, 1.9, n), 1.7, 0.8
        self.emit(pos, v * (sp * size)[:, None], life, col, drag, grav, 1.0, 1.0 if kind == "willow" else 0.25)
        if kind != "ring":                                           # a core of another colour
            core = rng.normal(size=(110, 3))
            core /= np.linalg.norm(core, axis=1, keepdims=True)
            tint = (rgb("#FF497E"), rgb("#45F4DB"), rgb("#9AD8FF"), rgb("#FFF4DC"))[int(rng.integers(4))]
            self.emit(pos, core * (rng.uniform(40, 80, 110) * size)[:, None], rng.uniform(0.9, 1.5, 110), tint, 1.7, 0.6, 1.2)
        self.emit(pos, (0, 0, 0), 0.16, (1, 0.95, 0.85), 0, 0, 9 * size)           # the flash
        self.sounds.append((self.t, "crackle" if kind == "willow" else "boom", size))

    def cue_chase(self, t0, col):
        for i, ter in enumerate(self.terraces):
            self.at(t0 + 1.7 * i / len(self.terraces), self.comet, ter, 18, 250, col)
        self.at(t0 + 1.8, self.burst, (0, self.top, 0), col, "ring", 1.1)

    def cue_spiral(self, t0, col):
        for p in range(3):
            for ter in self.terraces:
                if (int(ter[6]) + p) % 3 == int(ter[5]) and ter[0] < BODY:             # one wing per tier, turning as it climbs
                    self.at(t0 + p * 0.9 + 1.3 * ter[0] / BODY, self.comet, ter, 32, 270, col, 1.4, 5)

    def cue_fans(self, t0, col):
        for ter in self.terraces:
            for elev in (8, 34, 60):
                self.at(t0, self.comet, ter, elev, 130 + 190 * max(0.15, 1 - ter[0] / BODY), col, 1.4, 2)

    def cue_waterfall(self, t0, col):
        def pour():
            for ter in self.terraces[::2]:
                n = 3
                vel = np.stack([ter[3] * self.rng.uniform(5, 40, n), self.rng.uniform(-10, 10, n),
                                ter[4] * self.rng.uniform(5, 40, n)], 1)
                self.emit((ter[1], ter[0], ter[2]), vel, self.rng.uniform(1.6, 2.6, n), col, 0.6, 1.0, 0.7)
        for i in range(34):
            self.at(t0 + i * 0.08, pour)
        self.strobe_until = t0 + 3.2

    def cue_crown(self, t0, col):
        for v in range(3):
            c = col if v % 2 == 0 else GOLD
            for y in (BODY + 40, BODY + 120, self.top - 10):
                for az in np.linspace(0, math.tau, 14, endpoint=False):
                    for elev in (20, 48, 72):
                        ter = np.array([y, 0, 0, math.cos(az), math.sin(az)])
                        self.at(t0 + v * 0.55, self.comet, ter, elev, 330, c, 1.6, 1)
        for i in range(7):
            a, r = self.rng.uniform(0, math.tau), self.rng.uniform(160, 420)
            pos = (r * math.cos(a), self.rng.uniform(480, 900), r * math.sin(a))
            kind = ("peony", "ring", "willow")[int(self.rng.integers(3))]
            self.at(t0 + 0.3 + i * 0.32, self.burst, pos, (col, GOLD, rgb("#FF497E"), rgb("#9AD8FF"))[int(self.rng.integers(4))], kind, 2.3)

    def cue_finale(self, t0, col):
        for i in range(3):
            t = t0 + i * 1.7
            self.cue_fans(t, GOLD if i % 2 == 0 else col)
            self.cue_crown(t + 0.2, col)
            self.cue_chase(t + 0.7, GOLD)
        self.strobe_until = t0 + 6

    # ── the fountain's choreography: speed and lean of every jet ────────────
    def jets(self):
        t = self.t
        mode = [m for at, m in sorted(self.fountain.modes) if at <= t][-1]
        i, n = self.noz_i, len(self.noz_i)
        u = i / n
        lean = np.zeros(n, np.float32)
        if mode == "idle":
            v = 25 + 8 * np.sin(u * 20 + t * 2)
        elif mode == "wave":
            v = 35 + 60 * (0.5 + 0.5 * np.sin(math.tau * (u * 3 - t * 0.55))) ** 2
        elif mode == "sway":
            v = np.full(n, 82.0)
            lean = 0.42 * np.sin(t * 2.3 + u * 9)
        else:                                                        # shoot: tall jets chasing along the arc
            v = 45 + 20 * np.sin(u * 30 + t * 3)
            v = v + 105 * np.exp(-((((u * 6 - t * 1.1) % 1) - 0.5) / 0.12) ** 2)
        tint = {"idle": (0.6, 0.8, 1.0), "wave": (0.75, 0.88, 1.0), "sway": (1.0, 0.85, 0.6), "shoot": (1.0, 0.95, 0.85)}[mode]
        return v.astype(np.float32), lean, np.array(tint, np.float32)

    # ── one step of time ────────────────────────────────────────────────────
    def step(self, dt):
        self.t += dt
        t, rng = self.t, self.rng
        self.trail *= 0.80
        self.trail_r *= 0.80
        self.tint += (self.tint_to - self.tint) * min(1, dt * 3)
        while self.cues and self.cues[0][0] <= t:
            at, name, col = self.cues.pop(0)
            getattr(self, "cue_" + name)(at, col)
            self.sounds.append((at, "whoosh", 1.0))
            self.tint_to = (col * 0.65 + 0.35).astype(np.float32)
            self.next_shell = min(self.next_shell, t + 0.5)
        while self.events and self.events[0][0] <= t:
            _, _, fn, args = heapq.heappop(self.events)
            fn(*args)
        if t > self.next_shell:                                      # shells over the skyline
            a, r = rng.uniform(0, math.tau), rng.uniform(380, 800)
            pos = (r * math.cos(a), rng.uniform(300, 640), abs(r * math.sin(a)) * 0.6)
            col = (GOLD, rgb("#FF497E"), rgb("#45F4DB"), rgb("#9AD8FF"), rgb("#B388FF"), rgb("#FF6A3D"))[int(rng.integers(6))]
            self.burst(pos, col, ("peony", "ring", "willow")[int(rng.integers(3))], rng.uniform(1.3, 2.0))
            self.next_shell = t + rng.uniform(0.7, 1.6)

        # sparks: drag, gravity, and glitter shed by the comets
        P = self.sparks
        if len(P):
            shed = P[(rng.random(len(P)) < P[:, 14] * 0.3)]
            if len(shed) and len(P) < 60000:
                n = len(shed)
                self.emit(shed[:, 0:3], rng.normal(0, 6, (n, 3)), rng.uniform(0.3, 0.9, n),
                          shed[:, 8:11] * 0.6 + GOLD * 0.4, 2.0, 0.4, 0.35)
            damp = np.exp(-P[:, 11] * dt)[:, None]
            P[:, 3:6] *= damp
            P[:, 4] -= G_SPARK * P[:, 12] * dt
            P[:, 0:3] += P[:, 3:6] * dt
            P[:, 6] -= dt
        if self.new:
            P = np.vstack([P] + self.new)
            self.new = []
        self.sparks = P = P[(P[:, 6] > 0) & (P[:, 1] > 0)]

        # water: every jet throws a few drops each frame; they rise, arc over and fall back
        v, lean, tint = self.jets()
        reps = 3
        nz = np.repeat(self.noz, reps, 0)
        vv = np.repeat(v, reps) * rng.uniform(0.9, 1.0, len(nz))
        ll = np.repeat(lean, reps) + rng.normal(0, 0.035, len(nz))
        drop = np.zeros((len(nz), 10), np.float32)
        drop[:, 0], drop[:, 2] = nz[:, 0], nz[:, 1]
        drop[:, 3], drop[:, 5] = nz[:, 2] * ll * vv + rng.normal(0, 1.5, len(nz)), nz[:, 3] * ll * vv + rng.normal(0, 1.5, len(nz))
        drop[:, 4] = vv
        drop[:, 6:9] = tint
        drop[:, 9] = 0.35 + vv / 260
        Q = np.vstack([self.water, drop])
        Q[:, 4] -= G_WATER * dt
        Q[:, 0:3] += Q[:, 3:6] * dt
        self.water = Q[Q[:, 1] > 0]

    # ── draw one frame of the scene: (SH, W, 3), 0..1 ───────────────────────
    def render(self):
        t, rng = self.t, self.rng
        above = np.zeros((SH, W, 3), np.float32)
        below = np.zeros((SH, W, 3), np.float32)

        # the tower's lights: a wave climbs the facade; during the countdown it fills from the ground
        y = self.tw[:, 1]
        t0, t1 = self.burj.count
        fill = 1.0 if t >= t1 else (0.12 if t < t0 else 0.12 + 0.88 * (t - t0) / (t1 - t0))
        lit = np.clip((fill * self.top * 1.05 - y) / 40, 0.10, 1)
        wave = 0.6 + 0.4 * np.sin(y / 38 - t * 3.2)
        b = self.tw_base * wave * lit * self.pulse
        if t < self.strobe_until:
            b = b + (rng.random(len(b)) < 0.03) * 9
        digit = np.zeros((0, 3), np.float32)
        if t0 <= t < t1:                                             # the countdown, as an LED screen on the facade
            cells = [(i % 3, i // 3) for i, bit in enumerate(DIGITS[str(math.ceil(t1 - t))[-1]]) if bit == "1"]
            digit = np.array([(-15 + cx * 10 + u, 210 - cy * 10 - v, -70 * SLIM) for cx, cy in cells
                              for u in (2, 5, 8) for v in (2, 5, 8)], np.float32)
        pulse = 1.6 - ((t - t0) % 1.0) if len(digit) else 0
        tip = np.array([[0, self.top + 3, 0]], np.float32)
        for mirror, buf, gain in ((False, above, 1.0), (True, below, 0.55)):
            xs, ys, cs = [], [], []
            sx, sy, ds, c, s = self.project(self.tw, mirror)
            facing = np.clip(-(self.tw_n[:, 0] * s + self.tw_n[:, 1] * c) * 0.9 + 0.35, 0.12, 1)   # faces turned to us are brighter
            xs.append(sx), ys.append(sy), cs.append((b * facing * ds * 0.75 * gain)[:, None] * self.tint)
            sx, sy, ds, c, s = self.project(self.city, mirror)
            facing = np.clip(-(self.city_n[:, 0] * s + self.city_n[:, 1] * c), 0, 1) * 0.9 + 0.1
            xs.append(sx), ys.append(sy), cs.append(self.city_col * (facing * np.minimum(ds, 3) * 0.32 * gain)[:, None])
            Q = self.water
            sx, sy, ds, _, _ = self.project(Q, mirror)
            xs.append(sx), ys.append(sy), cs.append(Q[:, 6:9] * (Q[:, 9] * ds * WATER_GAIN * gain)[:, None])
            sx, sy, ds, _, _ = self.project(tip, mirror)
            xs.append(sx), ys.append(sy), cs.append(np.array([[6.0, 0.4, 0.3]], np.float32) * (math.sin(t * 4) > 0) * gain)
            if len(digit):
                sx, sy, ds, _, _ = self.project(digit, mirror)
                xs.append(sx), ys.append(sy), cs.append(np.ones((len(digit), 3), np.float32) * (pulse * 1.4 * gain))
            self.splat(buf, np.concatenate(xs), np.concatenate(ys), np.concatenate(cs))

        P = self.sparks
        if len(P):
            k = P[:, 13] * (P[:, 6] / P[:, 7]) ** 0.6 * rng.uniform(0.5, 1.0, len(P))
            for mirror, buf, gain in ((False, self.trail, 1.0), (True, self.trail_r, 0.5)):
                fresh = np.zeros((SH, W, 3), np.float32)
                sx, sy, ds, _, _ = self.project(P, mirror)
                self.splat(fresh, sx, sy, P[:, 8:11] * (k * np.minimum(ds, 2.5) * 0.42 * gain)[:, None])
                buf += self.fatten(fresh)                            # sparks are drawn as beads, not pixels
        above += self.trail
        below += self.trail_r

        # the lake: the mirror image, stretched and broken up by ripples
        rows = np.arange(HORIZON, SH)
        d = (rows - HORIZON) / (SH - HORIZON)
        below[HORIZON + 3:] = (below[HORIZON + 3:] + below[HORIZON + 2:-1] + below[HORIZON + 1:-2] + below[HORIZON:-3]) / 4
        shift = (np.sin(rows * 0.55 + t * 2.4) * (1 + 7 * d) + np.sin(rows * 0.17 - t * 1.3) * 5 * d).round().astype(int)
        cols = (np.arange(W)[None] + shift[:, None]) % W
        ripple = (0.72 + 0.28 * np.sin(rows * 0.9 - t * 3.1 + np.sin(rows * 0.13) * 3))[:, None, None]
        mirror = below[rows[:, None], cols]
        wide = np.stack([np.asarray(Image.fromarray(mirror[..., c], "F").resize((W // 12, len(rows)), Image.BOX)
                                    .resize((W, len(rows)), Image.BILINEAR)) for c in range(3)], 2)
        f = (t * 2.2) % 6                                            # glints: short dashes of light that come and go
        i, frac = int(f), f - int(f)
        g = np.repeat(self.glitter[i] * (1 - frac) + self.glitter[(i + 1) % 6] * frac, 7, 1)[:, :W]
        glint = (np.clip((g - 0.56) * 7, 0, 1) * 3.0 + 0.25)[..., None]
        water = (mirror * 0.55 + wide * 1.1) * glint * ripple * (REFLECT * np.exp(-d * (1 - REFLECT) * 4))[:, None, None]

        img = self.sky.copy()
        ys, xs, ph, sp = self.stars
        img[ys, xs] += ((0.10 + 0.5 * (0.5 + 0.5 * np.sin(t * sp + ph)) ** 3)[:, None] * np.array([0.8, 0.9, 1.0])).astype(np.float32)
        img += above
        img[HORIZON:] += water

        # bloom: the picture blurred at several sizes and added back, so every light has a halo
        light = above.copy()
        light[HORIZON:] += water
        small = [np.asarray(Image.fromarray(light[..., c], "F").resize((W // 4, SH // 4), Image.BOX)) for c in range(3)]
        glow = np.zeros((SH // 4, W // 4, 3), np.float32)
        for div, gain in ((1, 0.55), (3, 0.45), (8, 0.40), (24, 0.5)):
            for c in range(3):
                im = Image.fromarray(small[c], "F")
                if div > 1:
                    im = im.resize((max(2, W // 4 // div), max(2, SH // 4 // div)), Image.BOX)
                    im = im.resize((W // 4, SH // 4), Image.BILINEAR)
                glow[..., c] += np.asarray(im) * gain
        far = glow.mean(2, keepdims=True) * 0.5 + glow * 0.5               # smoke: the glow, remembered for a while
        self.haze = far if self.haze is None else self.haze * 0.93 + far * 0.07
        glow += self.haze * 1.5
        for c in range(3):
            img[..., c] += np.maximum(np.asarray(Image.fromarray(glow[..., c], "F").resize((W, SH), Image.BILINEAR)), 0)

        img = 1 - np.exp(-np.maximum(img, 0) * 1.5)
        fade = np.clip((SH - np.arange(SH)) / 110, 0, 1)[:, None, None]
        return img * fade + BG * (1 - fade)


# ── the editor panel that types show.py ─────────────────────────────────────
TOKEN = re.compile(r'(?P<str>"""[^"]*"""|"[^"\n]*")|(?P<com>#.*)|(?P<num>\b\d+(?:\.\d+)?\b)'
                   r'|(?P<kw>\b(?:from|import|for|in|range|def|return)\b)|(?P<fn>(?<=\.)\w+(?=\())|(?P<cls>\b[A-Z]\w+\b)')
COLORS = {"str": "#C3E88D", "com": "#5C6773", "num": "#F78C6C", "kw": "#C792EA", "fn": "#82AAFF", "cls": "#FFCB6B"}


class Editor:
    X, Y, PW, PH, HEAD, LINE = 40, 1215, 1000, 665, 78, 43

    def __init__(self, source, seconds, font_path):
        self.lines = source.rstrip("\n").split("\n")
        self.font = self._font(font_path, 26)
        self.small = self._font(font_path, 22)
        self.cw = self.font.getlength("M")
        # when each line should be finished: just before the moment it describes
        anchors, chars = [(0, 0.25)], 0
        for line in self.lines:
            chars += len(line) + 1
            m = re.search(r"at=(\d+(?:\.\d+)?)", line)
            if m and float(m.group(1)) - 0.35 > anchors[-1][1]:
                anchors.append((chars, float(m.group(1)) - 0.35))
        anchors.append((chars + 1, max(anchors[-1][1] + 1.2, min(seconds - 2.5, anchors[-1][1] + 3))))
        self.ax, self.at = zip(*anchors)
        self.colors = []
        for line in self.lines:
            col = ["#D6DEEB"] * len(line)
            for m in TOKEN.finditer(line):
                col[m.start():m.end()] = [COLORS[m.lastgroup]] * (m.end() - m.start())
            self.colors.append(col)
        self.visible = (self.PH - self.HEAD - 20) // self.LINE

    @staticmethod
    def _font(path, size):
        for p in filter(None, [path, "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Medium.ttf",
                               "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                               "C:/Windows/Fonts/consola.ttf", "/System/Library/Fonts/Menlo.ttc"]):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
        sys.exit("No monospace font found; pass one with --font path/to/font.ttf")

    def draw(self, canvas, t):
        typed = int(np.interp(t, self.at, self.ax))
        d = ImageDraw.Draw(canvas)
        x, y = self.X, self.Y
        d.rounded_rectangle((x, y, x + self.PW, y + self.PH), 26, fill="#0E1320", outline="#1D2436", width=2)
        d.line((x, y + self.HEAD - 14, x + self.PW, y + self.HEAD - 14), fill="#1D2436", width=2)
        for i, c in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
            d.ellipse((x + 30 + i * 30, y + 24, x + 46 + i * 30, y + 40), fill=c)
        d.text((x + self.PW / 2, y + 32), "show.py", fill="#8B95A7", font=self.small, anchor="mm")
        row, left = 0, typed
        while row < len(self.lines) - 1 and left > len(self.lines[row]):
            left -= len(self.lines[row]) + 1
            row += 1
        first = max(0, row - self.visible + 2)
        ty = y + self.HEAD
        for i in range(first, min(len(self.lines), first + self.visible)):
            if i > row:
                break
            if i == row:
                d.rectangle((x + 2, ty - 4, x + self.PW - 2, ty + self.LINE - 8), fill="#161C2C")
                d.rectangle((x + 2, ty - 4, x + 6, ty + self.LINE - 8), fill="#82AAFF")
            d.text((x + 62, ty), str(i + 1), fill="#3D4660", font=self.small, anchor="ra")
            text = self.lines[i] if i < row else self.lines[i][:left]
            tx = x + 86
            start = 0
            while start < len(text):                               # draw runs of one colour at a time
                end = start
                while end < len(text) and self.colors[i][end] == self.colors[i][start]:
                    end += 1
                d.text((tx + start * self.cw, ty), text[start:end], fill=self.colors[i][start], font=self.font)
                start = end
            if i == row and int(t * 2.5) % 2 == 0:
                cx = tx + len(text) * self.cw
                d.rectangle((cx, ty + 2, cx + 3, ty + 30), fill="#D6DEEB")
            ty += self.LINE


# ── the soundtrack: everything is synthesised, nothing is sampled ───────────
def soundtrack(seconds, sounds, finale, rng, sr=44100):
    n = int(seconds * sr)
    out = np.zeros((n, 2), np.float32)

    def shaped_noise(length, lo, hi):
        spec = np.fft.rfft(rng.normal(size=length))
        f = np.fft.rfftfreq(length, 1 / sr)
        return np.fft.irfft(spec / (1 + (f / hi) ** 4) * (f / (f + lo + 1e-9)) ** 2, length).astype(np.float32)

    def add(sig, at, pan, gain):
        i = int(at * sr)
        if 0 <= i < n:
            sig = sig[:n - i] * gain
            out[i:i + len(sig), 0] += sig * (1 - pan) ** 0.5
            out[i:i + len(sig), 1] += sig * pan ** 0.5

    tt = np.arange(int(2.2 * sr)) / sr
    for at, kind, size in sounds:
        pan = rng.uniform(0.2, 0.8)
        if kind == "pop":
            x = shaped_noise(int(0.5 * sr), 80, 1400)
            add(x / np.abs(x).max() * np.exp(-tt[:len(x)] * 14), at, pan, 0.16)
        elif kind == "whoosh":
            x = shaped_noise(int(1.2 * sr), 700, 3500)
            env = np.sin(np.pi * np.linspace(0, 1, len(x))) ** 2
            add(x / np.abs(x).max() * env, at, 0.5, 0.10)
        else:                                                        # a shell: thump, rumble, then crackle
            x = shaped_noise(len(tt), 20, 500)
            thump = np.sin(math.tau * 52 * tt) * np.exp(-tt * 9)
            add((x / np.abs(x).max() * np.exp(-tt * 4.5) + thump * 0.8).astype(np.float32), at + 0.12, pan, 0.30 * min(size, 2.2))
            if kind == "crackle" or size > 1.6:
                c = shaped_noise(len(tt), 2500, 9000) * (rng.random(len(tt)) < 0.02)
                add(c / (np.abs(c).max() + 1e-9) * np.exp(-tt * 1.6), at + 0.45, pan, 0.22)

    # a slow pad and a music-box line in D minor that build towards the finale
    t = np.arange(n) / sr
    chords = [(146.83, 174.61, 220.0), (116.54, 146.83, 174.61), (174.61, 220.0, 261.63), (130.81, 164.81, 196.0)]
    bar = 4.0
    music = np.zeros(n, np.float32)
    for b in range(int(seconds / bar) + 1):
        notes = chords[b % 4]
        i0, i1 = int(b * bar * sr), min(n, int((b + 1.15) * bar * sr))
        if i0 >= n:
            break
        lt = t[i0:i1] - b * bar
        env = np.clip(lt / 1.2, 0, 1) * np.clip((bar * 1.15 - lt) / 1.0, 0, 1)
        pad = sum(np.sin(math.tau * f * d * lt) / h for f in notes for d, h in ((1, 1), (1.004, 1), (2, 3), (0.5, 2)))
        music[i0:i1] += (pad * env * 0.05).astype(np.float32)
        for k in range(16):                                          # sixteen plucked notes to the bar
            at = b * bar + k * bar / 16
            j = int(at * sr)
            if j >= n or at < 1.0:
                continue
            f = notes[(k * 2 + k // 4) % 3] * (4 if k % 4 == 2 else 2)
            lt2 = t[:min(n - j, int(0.9 * sr))]
            music[j:j + len(lt2)] += (np.sin(math.tau * f * lt2) * np.exp(-lt2 * 6) * 0.055).astype(np.float32)
    echo = int(0.375 * sr)
    music[echo:] += music[:-echo] * 0.35
    build = 0.55 + 0.45 * np.clip(t / max(finale, 1), 0, 1) ** 2
    out += (music * build)[:, None]
    out *= np.clip((seconds - t) / 2.5, 0, 1)[:, None] * np.clip(t / 0.5, 0, 1)[:, None]
    return np.tanh(out * 1.3)


# ── putting it together ─────────────────────────────────────────────────────
def run(burj, fountain, seconds, args):
    import __main__
    source = open(__main__.__file__, encoding="utf-8").read()
    scene = Scene(burj, fountain, args.seed)
    editor = Editor(source, seconds, args.font)
    finale = max([c[0] for c in burj.cues if c[1] == "finale"] or [seconds])
    dt = 1.0 / args.fps
    total = int(seconds * args.fps)
    ff = None
    tmp = tempfile.mkdtemp()
    video = args.out if args.silent else tmp + "/video.mp4"
    if args.preview is None:
        if not shutil.which("ffmpeg"):
            sys.exit("ffmpeg is needed to write the video")
        ff = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                               "-s", "%dx%d" % (W, H), "-r", str(args.fps), "-i", "-", "-c:v", "libx264",
                               "-pix_fmt", "yuv420p", "-crf", "17", "-movflags", "+faststart", video],
                              stdin=subprocess.PIPE)
    for n in range(total):
        scene.step(dt)
        last = args.preview is not None and scene.t >= args.preview
        if args.preview is not None and not last and scene.t < args.preview - 1.5:
            continue                                               # nothing on screen depends on these frames
        img = scene.render()
        if args.preview is not None and not last:
            continue
        canvas = Image.new("RGB", (W, H), tuple(int(v * 255) for v in BG))
        canvas.paste(Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)), (0, 0))
        editor.draw(canvas, scene.t)
        if last:
            canvas.save("preview.png")
            print("saved preview.png")
            return
        ff.stdin.write(canvas.tobytes())
        if (n + 1) % args.fps == 0 or n + 1 == total:
            print("\rrendering %d/%d s" % ((n + 1) // args.fps, seconds), end="", file=sys.stderr)
    ff.stdin.close()
    ff.wait()
    if not args.silent:
        audio = soundtrack(seconds, scene.sounds, finale, np.random.default_rng(args.seed))
        with wave.open(tmp + "/audio.wav", "wb") as wf:
            wf.setnchannels(2), wf.setsampwidth(2), wf.setframerate(44100)
            wf.writeframes((audio * 32000).astype(np.int16).tobytes())
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", video, "-i", tmp + "/audio.wav", "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", args.out], check=True)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\nsaved", args.out, file=sys.stderr)
