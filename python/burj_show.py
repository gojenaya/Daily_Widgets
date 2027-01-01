#!/usr/bin/env python3
"""Burj Khalifa New Year show in ASCII, cinematic version.

The scene is painted as light into a small image (one pixel per character),
with glow, drifting smoke and a reflection in the lake, and is then turned
into characters the way video-to-ASCII converters do: brighter pixel, denser
character.

    pip install numpy                      # playing in the terminal
    python burj_show.py                    # Ctrl+C to quit

    pip install numpy pillow               # exporting a reel (also needs ffmpeg)
    python burj_show.py --export show.mp4 --seconds 30     # 1080x1920 portrait
"""
import argparse
import datetime
import heapq
import math
import os
import shutil
import subprocess
import sys
import time

import numpy as np

RAMP = " .,:;-=+*ox#%@"      # dim -> bright
ASPECT = 2.0                  # a character cell is twice as tall as it is wide
GRAVITY = 5.5                 # rows / s^2
GOLD = (1.0, 0.72, 0.28)
WHITE = (1.0, 0.97, 0.92)
RED = (1.0, 0.14, 0.10)
GREEN = (0.15, 1.0, 0.35)
ICE = (0.45, 0.75, 1.0)
DIGITS = {
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111",
    "3": "111001111001111", "4": "101101111001001", "5": "111100111001111",
    "6": "111100111101111", "7": "111001010010010", "8": "111101111101111",
    "9": "111101111001111",
}
# particle columns
X, Y, VX, VY, LIFE, MAXLIFE, R, G, B, DRAG, GRAV, BRIGHT, TRAIL = range(13)


def blur(a, passes=1):
    """Cheap soft blur; wider sideways because cells are narrow."""
    for _ in range(passes):
        a = (a + np.roll(a, 1, 0) + np.roll(a, -1, 0)) / 3
        a = (a + np.roll(a, 1, 1) + np.roll(a, -1, 1) + np.roll(a, 2, 1) + np.roll(a, -2, 1)) / 5
    return a


class Show:
    HORIZON_F, TOP_F = 0.86, 0.13     # where the waterline and the spire's tip sit, as fractions of the height
    REFLECT = 1.0                     # how strongly the lake mirrors the scene
    LED_SIZES = (4, 3, 2, 1)          # sizes to try for the digits on the facade, largest first
    PYRO_ON_TOWER = 1.0               # how much of the fireworks' light is drawn over the tower
    SPARKLE = 0.0                     # share of facade cells glinting in any one frame

    def __init__(self, w, h, countdown=3, seed=None):
        self.w, self.h = w, h
        self.rng = np.random.default_rng(seed)
        self.t = 0.0
        self.countdown = countdown
        self.k = h / 60                                   # scales speeds with the canvas
        self.P = np.zeros((0, 13))                        # live particles
        self.new = []                                     # particles spawned this step
        self.light = np.zeros((h, w, 3))                  # light from sparks, fades fast
        self.smoke = np.zeros((h, w, 3))                  # lit smoke, fades slowly
        self.events, self.n = [], 0
        self.seq, self.next_seq = 0, countdown
        self.next_shell = countdown + 1.0
        self.rockets = []
        self.strobe_until = 0.0
        self.pulse = 1.0                                  # extra facade brightness, for beats
        self.tint = np.array(ICE)
        self.tint_to = np.array(ICE)
        now = datetime.date.today()
        self.year = str(now.year + 1 if now.month >= 7 else now.year)
        self.banner = "H A P P Y   N E W   Y E A R   " + " ".join(self.year)
        self._build()

    def _profile(self, f, unit, max_half):
        """Half-widths (left, right) in columns for each row of the tower; f runs 0 at the tip to 1 at the ground."""
        nl = (f[:, None] >= np.linspace(0.14, 0.90, 9)[None]).sum(1)      # setbacks are staggered
        nr = (f[:, None] >= np.linspace(0.18, 0.94, 9)[None]).sum(1)      # side to side, like the tower
        podium = np.where(f > 0.985, 0.45, np.where(f > 0.965, 0.2, 0.0)) * max_half
        return nl * unit + podium, nr * unit + podium

    # ── the fixed scene ─────────────────────────────────────────────────────
    def _build(self):
        w, h = self.w, self.h
        rng = np.random.default_rng(2027)                 # same skyline every run
        self.cx = cx = w // 2
        self.horizon = hz = int(h * self.HORIZON_F)
        self.top, self.base = top, base = int(h * self.TOP_F), hz - 1
        self.span = span = base - top
        max_half = min(span * 0.085 * ASPECT, w * 0.16)
        unit = max_half / 9

        rows = np.arange(top, base + 1)
        f = (rows - top) / span
        L, R = self._profile(f, unit, max_half)
        self.left = np.full(h, cx)
        self.right = np.full(h, cx)
        self.left[rows] = cx - np.round(L).astype(int)
        self.right[rows] = cx + np.round(R).astype(int)

        yy, xx = np.mgrid[0:h, 0:w]
        lf, rt = self.left[:, None], self.right[:, None]
        in_rows = ((yy >= top) & (yy <= base))
        self.mask = in_rows & (xx >= lf) & (xx <= rt)
        self.fmap = np.clip((yy - top) / span, 0, 1)
        body = 0.20 + 0.10 * ((xx - cx) % 2 == 0) + 0.10 * ((base - yy) % 6 == 0)
        edge = ((xx == lf) | (xx == rt)) * 0.45
        shade = 1.0 - 0.35 * np.clip((xx - cx) / (max_half + 1), -1, 1)   # one face a little darker
        ledge = np.zeros((h, w))
        ledge[1:] = (self.mask[1:] & ~self.mask[:-1]) * 0.35              # lit tops of the setbacks
        self.tower = (body * shade + edge + ledge) * self.mask
        self.fire_rows = np.arange(base - 2, top + 1, -1)                 # firing positions, base -> tip

        # sky: deep blue falling to a warm haze at the horizon
        g = np.clip(yy / hz, 0, 1)[..., None]
        self.sky = (np.array([0.006, 0.008, 0.03]) * (1 - g) + np.array([0.07, 0.035, 0.10]) * g ** 2.2
                    + np.array([0.16, 0.08, 0.05]) * g ** 9) * (yy < hz)[..., None]
        n = w * h // 90
        self.star_xy = (rng.integers(0, int(hz * 0.75), n), rng.integers(0, w, n))
        self.star_ph, self.star_sp = rng.random(n) * 6.28, 0.5 + rng.random(n) * 2

        # skyline: dark blocks with lit windows
        self.city = np.zeros((h, w), bool)
        self.windows = np.zeros((h, w, 3))
        c, clear = 0, max_half * 1.5 + w * 0.17
        while c < w:
            bw = int(rng.integers(3, 8))
            bh = 0 if abs(c + bw / 2 - cx) < clear else int(rng.integers(2, max(3, int(h * 0.10))))
            self.city[hz - bh:hz, c:c + bw] = True
            for y in range(hz - bh + 1, hz):
                for x in range(c + 1, min(w, c + bw - 1)):
                    if rng.random() < 0.3:
                        self.windows[y, x] = np.array([1.0, 0.75, 0.4]) * rng.uniform(0.25, 0.8)
            c += bw + int(rng.random() < 0.4)
        self.fountain = [x for x in range(cx - int(clear), cx + int(clear) + 1, 2)
                         if abs(x - cx) > max_half * 1.45 + 2]

        # light beams: angle and distance of every cell as seen from the spire
        dx, dy = (xx - cx) / ASPECT, (top + 2) - yy
        self.beam_ang = np.arctan2(dy, np.abs(dx))
        self.beam_side = np.sign(dx)
        self.beam_fall = (1 / (1 + np.hypot(dx, dy) * 0.045)) * (yy < hz)

    # ── firing primitives ───────────────────────────────────────────────────
    def at(self, when, fn, *args):
        self.n += 1
        heapq.heappush(self.events, (when, self.n, fn, args))

    def _spawn(self, x, y, vx, vy, life, col, drag, grav, bright=1.0, trail=0.0):
        n = len(np.atleast_1d(vx))
        p = np.zeros((n, 13))
        p[:, X], p[:, Y], p[:, VX], p[:, VY] = x, y, vx, vy
        p[:, LIFE] = p[:, MAXLIFE] = life
        p[:, R:B + 1] = col
        p[:, DRAG], p[:, GRAV], p[:, BRIGHT], p[:, TRAIL] = drag, grav, bright, trail
        self.new.append(p)

    def comet(self, row, side, elev, speed, col, life=1.0, drag=1.6, grav=0.5):
        """A glittering comet shot off the facade; elev is degrees above horizontal."""
        x = self.left[row] if side < 0 else self.right[row]
        a = math.radians(elev) + self.rng.uniform(-0.05, 0.05, 2)
        sp = speed * self.k * self.rng.uniform(0.82, 1.0, 2)
        self._spawn(x, row, side * np.cos(a) * sp * ASPECT, -np.sin(a) * sp, life, col, drag, grav, 1.0, 1.0)

    def burst(self, x, y, col, kind="sphere", size=1.0):
        rng, n = self.rng, 130
        a = np.linspace(0, math.tau, n, endpoint=False) + rng.uniform(-0.05, 0.05, n)
        s = self.k * size
        if kind == "ring":
            sp, life, drag, grav, c = rng.uniform(8.5, 9.5, n), rng.uniform(0.9, 1.4, n), 1.7, 1.0, col
        elif kind == "willow":
            sp, life, drag, grav, c = rng.uniform(2, 8, n), rng.uniform(1.8, 2.8, n), 1.1, 1.4, GOLD
        else:
            sp, life, drag, grav, c = rng.uniform(1, 10, n) ** 0.9, rng.uniform(0.9, 1.7, n), 1.7, 1.0, col
        self._spawn(x, y, np.cos(a) * sp * s * ASPECT, np.sin(a) * sp * s, life, c, drag, grav,
                    1.0, 1.0 if kind == "willow" else 0.0)
        self._spawn(x, y, 0.0, 0.0, 0.18, WHITE, 0, 0, 2.2 * size)              # the flash

    # ── sequences: each schedules its shots and returns its length ──────────
    def seq_chase(self, t0, col):
        rows = self.fire_rows
        for i, r in enumerate(rows):
            for side in (-1, 1):
                self.at(t0 + 1.4 * i / len(rows), self.comet, r, side, 20, 13, col)
        self.at(t0 + 1.45, self.burst, self.cx, self.top, col, "ring")
        return 2.3

    def seq_spiral(self, t0, col):
        rows = self.fire_rows
        for p in range(2):
            for i, r in enumerate(rows):
                side = 1 if ((i // 4) + p) % 2 else -1
                self.at(t0 + p * 1.3 + 1.2 * i / len(rows), self.comet, r, side, 35, 15, col)
        return 3.0

    def seq_tree(self, t0, col, volleys=3):
        for v in range(volleys):
            for r in self.fire_rows[::3]:
                f = (r - self.top) / self.span
                for elev in (12, 38, 64):
                    for side in (-1, 1):
                        self.at(t0 + v * 0.6, self.comet, r, side, elev, 6 + 14 * f, col, 1.1)
        return volleys * 0.6 + 1.0

    def seq_waterfall(self, t0, col):
        def pour():
            rows = self.fire_rows[::3]
            for side in (-1, 1):
                x = np.where(side < 0, self.left[rows], self.right[rows])
                n = len(rows)
                self._spawn(x, rows, side * self.rng.uniform(0.5, 4, n) * ASPECT, self.rng.uniform(-1, 1, n),
                            self.rng.uniform(1.2, 2.0, n), col, 0.8, 1.5, 0.8)
        for i in range(24):
            self.at(t0 + i * 0.09, pour)
        self.strobe_until = t0 + 2.8
        return 3.2

    def seq_crown(self, t0, col):
        tip = self.top + 1
        for v in range(3):
            c = col if v % 2 == 0 else GOLD
            for i in range(9):
                for side in (-1, 1):
                    self.at(t0 + v * 0.5, self.comet, tip, side, 12 + i * 9.5, 17, c, 1.3, 1.4, 0.7)
        for i in range(6):
            x = self.cx + self.rng.choice((-1, 1)) * self.rng.uniform(8, self.w * 0.3)
            y = self.top + self.rng.uniform(-self.top * 0.5, self.h * 0.1)
            kind = ("sphere", "ring", "willow")[int(self.rng.integers(3))]
            self.at(t0 + 0.3 + i * 0.3, self.burst, x, y, (col, GOLD, WHITE)[int(self.rng.integers(3))], kind, 0.85)
        return 2.8

    def seq_finale(self, t0, col):
        for i in range(2):
            t = t0 + i * 2.2
            self.seq_tree(t, WHITE if i else GOLD, 2)
            self.seq_crown(t + 0.2, col)
            self.seq_chase(t + 0.6, GOLD)
        self.strobe_until = t0 + 5
        return 6.0

    SCRIPT = [("chase", GOLD), ("tree", WHITE), ("spiral", RED), ("waterfall", GOLD), ("tree", GREEN),
              ("crown", GOLD), ("spiral", ICE), ("chase", RED), ("crown", GREEN), ("finale", WHITE)]

    # ── simulation ──────────────────────────────────────────────────────────
    def step(self, dt):
        self.t += dt
        t, rng, w, h = self.t, self.rng, self.w, self.h
        self.light *= 0.68
        self.smoke = blur(self.smoke * 0.985 + blur(self.light) * 0.005)
        self.smoke[0] = self.smoke[:, :2] = self.smoke[:, -2:] = 0               # the blur wraps; keep edges clean
        self.smoke[:-1] = self.smoke[:-1] * 0.93 + self.smoke[1:] * 0.07       # smoke drifts up
        self.tint += (self.tint_to - self.tint) * min(1, dt * 3)
        self._direct(dt)
        self._simulate(dt)

    def _direct(self, dt):
        """Decide what fires now. Subclasses replace this with their own show."""
        t, rng, w, h = self.t, self.rng, self.w, self.h
        if t < self.countdown:
            return

        if t >= self.next_seq:
            name, col = self.SCRIPT[self.seq % len(self.SCRIPT)]
            self.next_seq = t + getattr(self, "seq_" + name)(t, col) + 0.25
            self.tint_to = np.array(col) * 0.6 + 0.4                           # facade follows the pyro
            self.seq += 1
        while self.events and self.events[0][0] <= t:
            _, _, fn, args = heapq.heappop(self.events)
            fn(*args)

        # supporting shells from the rooftops either side
        self.next_shell -= dt
        if self.next_shell <= 0:
            x = self.cx + rng.choice((-1, 1)) * rng.uniform(w * 0.3, w * 0.47)
            dist = self.horizon - rng.uniform(h * 0.4, h * 0.62)
            self.rockets.append([x, self.horizon - 2.0, -math.sqrt(2 * 20 * dist), (GOLD, WHITE, RED, GREEN, ICE)[int(rng.integers(5))]])
            self.next_shell = rng.uniform(0.8, 2.0)
        for k in self.rockets:
            k[2] += 20 * dt
            k[1] += k[2] * dt
            self._spawn(k[0], k[1], 0.0, 0.0, 0.25, (1.0, 0.8, 0.5), 0, 0.3, 0.9)
            if k[2] >= -1.5:
                self.burst(k[0], k[1], k[3], ("sphere", "ring")[int(rng.integers(2))], 0.65)
        self.rockets = [k for k in self.rockets if k[2] < -1.5]

    def _simulate(self, dt):
        rng, w = self.rng, self.w
        P = self.P
        if len(P):
            tr = P[(P[:, TRAIL] > 0) & (rng.random(len(P)) < 0.22)]             # glitter shed by comets
            if len(tr) and len(P) < 9000:
                n = len(tr)
                self._spawn(tr[:, X], tr[:, Y], rng.uniform(-1, 1, n), rng.uniform(-0.5, 1, n),
                            rng.uniform(0.25, 0.7, n), tr[:, R:B + 1] * 0.6 + 0.4 * np.array(GOLD), 2.0, 0.5, 0.35)
            damp = np.exp(-P[:, DRAG] * dt)
            P[:, VX] *= damp
            P[:, VY] = P[:, VY] * damp + GRAVITY * P[:, GRAV] * dt
            P[:, X] += P[:, VX] * dt
            P[:, Y] += P[:, VY] * dt
            P[:, LIFE] -= dt
        if self.new:
            P = np.vstack([P] + self.new)
            self.new = []
        P = P[(P[:, LIFE] > 0) & (P[:, Y] < self.horizon) & (P[:, Y] >= 0) & (P[:, X] >= 0) & (P[:, X] < w)]
        self.P = P
        if len(P):
            age = P[:, LIFE] / P[:, MAXLIFE]
            k = P[:, BRIGHT] * age ** 0.6 * rng.uniform(0.55, 1.0, len(P))      # sparks flicker
            np.add.at(self.light, (P[:, Y].astype(int), P[:, X].astype(int)), P[:, R:B + 1] * k[:, None])
            np.minimum(self.light, 4.0, out=self.light)

    # ── the LED facade: countdown digits, then the year ─────────────────────
    def _led(self):
        t = self.t
        if t < self.countdown:
            text, pulse = str(math.ceil(self.countdown - t)), 1 - (t % 1.0) * 0.6
        elif t < self.countdown + 4:
            text, pulse = self.year, 0.75 + 0.25 * math.sin(t * 10)
        else:
            return None, 0
        for sy in self.LED_SIZES:
            total = len(text) * 6 * sy
            y0 = self.base - int(self.span * 0.05) - total
            if y0 > self.top and self.right[y0] - self.left[y0] - 2 >= 6 * sy and total < self.span * 0.6:
                break
        else:
            return None, 0
        led = np.zeros((self.h, self.w), bool)
        for n, d in enumerate(text):
            for i, bit in enumerate(DIGITS[d]):
                if bit == "1":
                    y = y0 + n * 6 * sy + (i // 3) * sy
                    x = self.cx - 3 * sy + (i % 3) * 2 * sy
                    led[y:y + sy, x:x + 2 * sy] = True
        return led & self.mask, pulse

    # ── paint one frame: an (h, w, 3) image of light, 0..1 ──────────────────
    def image(self):
        t, h, w, hz = self.t, self.h, self.w, self.horizon
        live = t >= self.countdown
        img = self.sky.copy()
        tw = 0.5 + 0.5 * np.sin(t * self.star_sp + self.star_ph)
        img[self.star_xy] += (0.12 + 0.5 * tw ** 3)[:, None] * np.array([0.8, 0.9, 1.0])

        if live:                                                       # beams sweeping from the spire
            beams = np.zeros((h, w))
            for i in range(4):
                for side in (-1, 1):
                    a = math.radians(-28 + i * 22 + 14 * math.sin(t * 0.7 + i * 1.7 + side))
                    beams += np.exp(-((self.beam_ang - a) / 0.028) ** 2) * (self.beam_side == side)
            img += (beams * self.beam_fall * (0.32 + 0.08 * math.sin(t * 5)))[..., None] * np.array(ICE)

        glow = blur(self.light, 1)
        haze = self.smoke.mean(2, keepdims=True) * 0.5 + self.smoke * 0.5
        img += haze * 1.2

        # the tower: LED wave up the facade, lit by the pyro around it
        wave = 0.5 + 0.5 * np.sin(self.fmap * 10 - t * 3)
        facade = self.tower * (0.75 + 0.75 * wave) * self.pulse
        led, pulse = self._led()
        if led is not None:
            facade = facade * 0.3 + led * pulse * 1.2
        if self.SPARKLE and live:
            facade = facade + (self.rng.random((h, w)) < self.SPARKLE) * self.mask * 1.8
        if t < self.strobe_until:
            facade = facade + (self.rng.random((h, w)) < 0.10) * self.mask * 1.6
        tcol = facade[..., None] * (self.tint if led is None else np.array(ICE) * 0.5 + 0.5)
        m = self.mask[..., None]
        img = np.where(m, img * 0.15 + tcol + (glow * 0.35 + haze * 0.4) * self.PYRO_ON_TOWER, img)
        if math.sin(t * 4) > 0:
            img[self.top, self.cx] = (1.2, 0.1, 0.1)                   # aircraft light

        img += (self.light + glow * 0.22) * np.where(m, self.PYRO_ON_TOWER, 1.0)

        # skyline in silhouette against the glow, fountain in front
        img = np.where(self.city[..., None], img * 0.10 + self.windows, img)
        for i, x in enumerate(self.fountain):
            jet = (0.55 + 0.45 * math.sin(t * 2.2 + i * 0.55)) * h * (0.075 if live else 0.03)
            for j in range(int(jet) + 1):
                img[hz - 1 - j, x] += np.array([0.35, 0.5, 0.8]) * (0.35 + 0.65 * j / (jet + 1))

        # the lake: a squashed, rippling mirror of everything above
        k = np.arange(h - hz)
        src = np.clip(hz - 1 - (k * 2.4).astype(int), 0, hz - 1)
        cols = (np.arange(w)[None] + np.round(np.sin(k * 0.9 + t * 3) * (1 + k * 0.12)).astype(int)[:, None]) % w
        fade = (0.55 * self.REFLECT * np.exp(-k * 0.05) * (0.78 + 0.22 * np.sin(k * 1.7 - t * 4)))[:, None, None]
        img[hz:] = img[src[:, None], cols] * fade + np.array([0.0, 0.008, 0.02])

        self._foreground(img)
        return 1 - np.exp(-img * 1.1)                                 # soft tone mapping

    def _foreground(self, img):
        """Hook for subclasses: add light in front of everything else."""

    # ── image -> characters ─────────────────────────────────────────────────
    def ascii(self):
        """Returns (index into RAMP per cell, colour per cell 0..1, the light image)."""
        img = self.image()
        lum = img.max(2)
        idx = np.clip((np.maximum(lum - 0.035, 0) / 0.9) ** 0.8 * (len(RAMP) - 1) + 1, 0, len(RAMP) - 1)
        idx = np.where(lum < 0.035, 0, idx).astype(int)
        col = img / np.maximum(lum, 1e-4)[..., None] * (0.35 + 0.65 * lum)[..., None]
        return idx, np.clip(col, 0, 1), img

    def overlay(self):
        """Cells that carry real text instead of an image character: {(x, y): (char, rgb)}."""
        if self.t < self.countdown:
            return {}
        out, y = {}, self.h - max(2, (self.h - self.horizon) // 3)
        start = (self.w - len(self.banner)) // 2
        for i, ch in enumerate(self.banner):
            if ch != " " and 0 <= start + i < self.w:
                glow = 0.5 + 0.5 * math.sin(self.t * 3 - i * 0.35)
                out[(start + i, y)] = (ch, (1.0, 0.8 + 0.2 * glow, 0.45 + 0.55 * glow))
        return out


# ── terminal playback ───────────────────────────────────────────────────────
def play(args, make=Show):
    if os.name == "nt":
        os.system("")
    size = shutil.get_terminal_size((100, 50))
    show = make(max(50, args.cols or size.columns), max(24, args.rows or size.lines - 1), args.countdown, args.seed)
    dt = 1.0 / args.fps
    sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")
    try:
        nxt = time.perf_counter()
        while args.seconds is None or show.t < args.seconds:
            show.step(dt)
            idx, col, _ = show.ascii()
            rgb = (col * 255).astype(int) & 0xF8
            text = show.overlay()
            out, last = ["\x1b[H"], None
            for y in range(show.h):
                for x in range(show.w):
                    if (x, y) in text:
                        ch, c = text[(x, y)]
                        q = tuple(int(v * 255) & 0xF8 for v in c)
                    elif idx[y, x]:
                        ch, q = RAMP[idx[y, x]], tuple(rgb[y, x])
                    else:
                        out.append(" ")
                        continue
                    if q != last:
                        out.append("\x1b[38;2;%d;%d;%dm" % q)
                        last = q
                    out.append(ch)
                out.append("\x1b[K\n" if y < show.h - 1 else "\x1b[K")
            sys.stdout.write("".join(out))
            sys.stdout.flush()
            nxt += dt
            time.sleep(max(0, nxt - time.perf_counter()))
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()


# ── export a video ──────────────────────────────────────────────────────────
def export(args, make=Show):
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
    except ImportError:
        sys.exit("Export needs Pillow:  pip install pillow")
    if not shutil.which("ffmpeg"):
        sys.exit("Export needs ffmpeg on your PATH")
    width, height = (int(v) for v in args.size.lower().split("x"))
    cols = args.cols or 135
    cw = width // cols
    ch = cw * 2
    rows = height // ch
    font = None
    for path in filter(None, [args.font, "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Bold.ttf",
                              "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
                              "C:/Windows/Fonts/consolab.ttf", "/System/Library/Fonts/Menlo.ttc"]):
        try:
            font = ImageFont.truetype(path, round(cw / 0.6))
            break
        except OSError:
            continue
    if font is None:
        sys.exit("No monospace font found; pass one with --font path/to/font.ttf")

    chars = RAMP + "".join(sorted(set("HAPPYNEWYEAR0123456789") - set(RAMP)))
    atlas = np.zeros((len(chars), ch, cw), np.float32)                # one small picture per character
    for i, c in enumerate(chars):
        im = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(im).text((cw / 2, ch / 2), c, fill=255, font=font, anchor="mm")
        atlas[i] = np.asarray(im, np.float32) / 255

    show = make(cols, rows, args.countdown, args.seed)
    W, H = cols * cw, rows * ch
    total = int((args.seconds or 30) * args.fps)
    ff = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H),
         "-r", str(args.fps), "-i", "-", "-vf", "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=0x03040A" % (width, height),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart", args.export],
        stdin=subprocess.PIPE)
    for n in range(total):
        show.step(1.0 / args.fps)
        idx, col, img = show.ascii()
        col = col.astype(np.float32)
        for (x, y), (c, rgb) in show.overlay().items():
            idx[y, x], col[y, x] = chars.index(c), rgb
        glyphs = atlas[idx].transpose(0, 2, 1, 3).reshape(H, W)       # every cell's character, as pixels
        up = lambda a: np.repeat(np.repeat(a, ch, 0), cw, 1)
        frame = glyphs[..., None] * up(col)
        pil = Image.fromarray((np.clip(frame, 0, 1) * 255).astype(np.uint8))
        bloom = np.asarray(pil.filter(ImageFilter.GaussianBlur(cw * 0.9)), np.float32) / 255
        back = np.asarray(Image.fromarray((img * 255).astype(np.uint8)).resize((W, H), Image.BILINEAR), np.float32) / 255
        frame = frame + bloom * 0.55 + back * 0.12 + np.array([0.012, 0.016, 0.04], np.float32)
        ff.stdin.write((np.clip(frame, 0, 1) * 255).astype(np.uint8).tobytes())
        if (n + 1) % args.fps == 0 or n + 1 == total:
            print("\rrendering %d/%d" % (n + 1, total), end="", file=sys.stderr)
    ff.stdin.close()
    ff.wait()
    print("\nsaved", args.export, file=sys.stderr)
    return show


def main():
    ap = argparse.ArgumentParser(description="Burj Khalifa New Year show in ASCII")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--cols", type=int, help="width in characters (default: terminal width, or 135 for export)")
    ap.add_argument("--rows", type=int, help="height in characters (terminal playback only)")
    ap.add_argument("--countdown", type=int, default=5, help="seconds of countdown on the facade (0 to skip)")
    ap.add_argument("--seconds", type=float, help="stop after this many seconds")
    ap.add_argument("--seed", type=int, help="make the show repeatable")
    ap.add_argument("--export", metavar="FILE.mp4", help="render a video instead of playing (needs Pillow + ffmpeg)")
    ap.add_argument("--size", default="1080x1920", help="video size for --export (default: 1080x1920 portrait)")
    ap.add_argument("--font", help="monospace .ttf to use for --export")
    args = ap.parse_args()
    export(args) if args.export else play(args)


if __name__ == "__main__":
    main()
