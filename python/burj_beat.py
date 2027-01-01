#!/usr/bin/env python3
"""Burj Khalifa New Year show in ASCII, cut to the beat, with the Dubai Fountain.

The music is generated here at 120 beats a minute: a four-second countdown,
then an anthem. Every cue is placed on its bars and beats: the opening fires
out of the tower in a double helix, rings drop down it on the beat, shells
break on the beat, and the fountain dances a different figure in each section.

    pip install numpy pillow          (and ffmpeg on your PATH)
    python burj_beat.py --export burj.mp4      # 1080x1920, 32 s, with sound
    python burj_beat.py                        # silent preview in the terminal
"""
import argparse
import math
import os
import shutil
import subprocess
import tempfile
import wave

import numpy as np

from burj_show import ASPECT, GOLD, GREEN, ICE, RED, WHITE, Show, blur, export, play

BEAT, BAR, LENGTH = 0.5, 2.0, 32.0        # 120 bpm, four beats to the bar, sixteen bars
DROP, FINALE, LAST = 4.0, 24.0, 30.0      # drums come in, everything fires, the final hit
ROSE, JADE, VIOLET = (1.0, 0.29, 0.49), (0.27, 0.96, 0.86), (0.7, 0.53, 1.0)
# The tower's outline, read off an elevation drawing: (from this fraction of the height down, half-width as a
# fraction of the height). It is a bundle of tubes that stop at different heights, a different set on each side.
LEFT = ((0.12, 0.011), (0.23, 0.022), (0.34, 0.046), (0.52, 0.063), (0.68, 0.078), (0.81, 0.093))
RIGHT = ((0.12, 0.011), (0.23, 0.025), (0.43, 0.043), (0.60, 0.057), (0.73, 0.066), (0.855, 0.080))
BANDS = (0.34, 0.49, 0.68, 0.83, 0.93)    # the darker mechanical floors of the drawing, here bands of light


def dance(t, arc, n):
    """The fountain's choreography: launch speed and sideways lean for every jet, and the colour of its
    lights. The first `arc` jets stand along the long arc; the rest are the two rings."""
    s = np.arange(arc) / (arc - 1)                             # position along the arc
    out = np.abs(s - 0.5) * 2                                  # 0 in the middle, 1 at the ends
    group = (np.arange(arc) // 6) % 2                          # jets move in sixes
    beat, ph = int(t / BEAT), (t % BEAT) / BEAT
    kick = math.exp(-ph * 5)
    v, lean, ring = np.zeros(arc), np.zeros(arc), 0.0
    tint = (0.75, 0.88, 1.0)
    if t < DROP or t > LAST + 1.6:
        pass                                                   # dark during the countdown and at the very end
    elif t < 8:                                                # it opens from the middle, then all sway together
        v = 78 * np.clip((t - DROP) / BAR * 1.3 - out + 0.15, 0, 1)
        lean = np.full(arc, 0.45 * math.sin(math.tau * t / BAR))
        ring = 35 + 35 * kick
    elif t < 12:                                               # sixes trade places on every beat
        v = np.where((group + beat) % 2 == 0, 62 + 62 * kick, 28.0)
        ring, tint = (55 if beat % 2 else 90) * (0.5 + 0.5 * kick), (1.0, 0.95, 0.85)
    elif t < 16:                                               # a shooter runs from the middle to both ends, every beat
        v = 42 + 105 * np.exp(-((out - ph) / 0.11) ** 2)
        ring, tint = 40 + 80 * kick, (1.0, 0.8, 0.8)
    elif t < 20:                                               # the breakdown: a slow fan rolling along the arc
        v = 72 + 14 * np.sin(math.tau * (s * 2 - t / (2 * BAR)))
        lean = 0.55 * np.sin(math.tau * (t / (2 * BAR) + s))
        ring, tint = 30.0, (1.0, 0.85, 0.6)
    elif t < FINALE:                                           # tick-tock: the sixes cross, and swap on the beat
        lean = 0.5 * np.where((group + beat) % 2 == 0, 1, -1) * (1 - 2 * math.exp(-ph * 7))
        v = np.full(arc, 84.0)
        ring, tint = 50 + 70 * kick, (0.7, 1.0, 0.9)
    elif t < LAST:                                             # the finale: everything jumps, with shooters on top
        v = 50 + 70 * kick + 60 * np.exp(-((out - ph) / 0.1) ** 2) + 25 * ((group + int(t / BEAT * 2)) % 2)
        ring, tint = 60 + 80 * kick, (1.0, 0.95, 0.85)
    elif t < LAST + 0.35:
        v, ring = np.full(arc, 140.0), 140.0                   # the last hit: as high as it goes
    else:
        v, ring = np.full(arc, 24.0), 20.0
    v = np.concatenate([v, np.full(n - arc, ring)])
    lean = np.concatenate([lean, np.full(n - arc, 0.12)])      # the rings lean outwards a little
    return v.astype(np.float32), lean.astype(np.float32), np.array(tint, np.float32)


class BeatShow(Show):
    HORIZON_F, TOP_F = 0.72, 0.09          # leave a deep lake for the fountain
    REFLECT = 0.4                          # a hint of reflection, so the fountain reads clearly
    LED_SIZES = (3, 2, 1)                  # small countdown digits
    PYRO_ON_TOWER = 0.3                    # the tower keeps its own lights behind the fireworks
    SPARKLE = 0.035

    def __init__(self, w, h, countdown=4, seed=None):
        super().__init__(w, h, DROP, 7 if seed is None else seed)
        self.fountain = []                 # the simple jets of the base scene are replaced below
        self.sounds = []                   # (time, kind, size) for the soundtrack
        self.trails = []                   # rockets on their way up
        self._tubes()
        self._jets()
        self._plan()

    def _profile(self, f, unit, max_half):
        scale = self.span * ASPECT
        L, R = np.zeros(len(f)), np.zeros(len(f))
        for table, out in ((LEFT, L), (RIGHT, R)):
            for start, half in table:
                out[f >= start] = half * scale
        foot = f > 0.975                                       # the low podium
        L[foot], R[foot] = 0.115 * scale, 0.115 * scale
        return L, R

    def _tubes(self):
        """Draw the seams between the tubes and the bands across them, as in the drawing."""
        rows = np.arange(self.top, self.base + 1)
        f = (rows - self.top) / self.span
        for table, side in ((LEFT, -1), (RIGHT, 1)):
            for start, half in table[:-1]:
                col = self.cx + side * int(round(half * self.span * ASPECT))
                self.tower[rows[f >= start + 0.02], col] += 0.28
        for band in BANDS:
            r = self.top + int(round(band * self.span))
            self.tower[r] += 0.3 * self.mask[r]

    def _led(self):                        # countdown only; no year, no text
        return super()._led() if self.t < self.countdown else (None, 0)

    def overlay(self):
        return {}

    # ── the fountain, simulated in metres and drawn in perspective: a long arc of jets bulging
    #    towards us across the lake, with a ring of jets at each end ─────────────────────────────
    def _jets(self):
        a = np.linspace(math.radians(205), math.radians(335), 90)
        x, z = 330 * np.cos(a), -330 + 300 * np.sin(a) * 0.55
        tx, tz = -np.sin(a), np.cos(a) * 0.55
        for cx in (-400, 400):
            b = np.linspace(0, math.tau, 24, endpoint=False)
            x, z = np.append(x, cx + 55 * np.cos(b)), np.append(z, -400 + 55 * np.sin(b))
            tx, tz = np.append(tx, np.cos(b)), np.append(tz, np.sin(b))
        norm = np.hypot(tx, tz)
        self.noz = np.stack([x, z, tx / norm, tz / norm], 1).astype(np.float32)
        self.noz_u = np.arange(len(x), dtype=np.float32) / len(x)
        self.drops = np.zeros((0, 9), np.float32)              # x, y, z, vx, vy, vz, r, g, b

    def _fountain_step(self, dt):
        rng = self.rng
        v, lean, tint = dance(self.t, 90, len(self.noz))
        reps = 3
        nz = np.repeat(self.noz, reps, 0)
        vv = np.repeat(v, reps) * rng.uniform(0.9, 1.0, len(nz))
        ll = np.repeat(lean, reps) + rng.normal(0, 0.035, len(nz))
        new = np.zeros((len(nz), 9), np.float32)
        new[:, 0], new[:, 2] = nz[:, 0], nz[:, 1]
        new[:, 3], new[:, 4], new[:, 5] = nz[:, 2] * ll * vv, vv, nz[:, 3] * ll * vv
        new[:, 6:9] = tint
        D = np.vstack([self.drops, new[vv > 1]])
        D[:, 4] -= 60.0 * dt
        D[:, 0:3] += D[:, 3:6] * dt
        self.drops = D[D[:, 1] > 0]

    def _foreground(self, img):
        D, h, w, hz = self.drops, self.h, self.w, self.horizon
        if not len(D):
            return
        wet = np.zeros_like(img)
        depth = D[:, 2] + 1500.0
        kx = 0.355 * w * 1170 / 330                            # so that the arc and both rings fit the frame
        near = np.clip((1 / depth - 1 / 1160) / (1 / 1000 - 1 / 1160), -0.2, 1.2)
        foot = hz + (h - hz) * (0.30 + 0.20 * near)
        cols = np.rint(self.cx + D[:, 0] * kx / depth).astype(int)
        rise = D[:, 1] * kx / ASPECT / depth * 2.5             # drawn taller than life, so the figures read
        ok = (cols >= 0) & (cols < w)
        crest = 0.55 + 1.0 * np.clip(1 - np.abs(D[:, 4]) / 50, 0, 1)                    # crests catch the light
        lit = D[:, 6:9] * (0.06 * (0.8 + 0.5 * near) * crest)[:, None]
        rows = np.clip(np.rint(foot - rise).astype(int), 0, h - 1)
        np.add.at(wet, (rows[ok], cols[ok]), lit[ok])
        rows = np.clip(np.rint(foot + rise * 0.15).astype(int), 0, h - 1)                # and its mirror in the lake
        np.add.at(wet, (rows[ok], cols[ok]), lit[ok] * 0.12)
        img += np.minimum(wet, 1.1) + blur(wet) * 0.12
        glint = (self.rng.random((h, w)) < 0.06) & ((self.light.sum(2) > 0.5) | (wet.sum(2) > 0.5))
        img[glint] += 0.9                                      # sparks and spray catch the light

    # ── firing, with a sound logged for each ────────────────────────────────
    def burst(self, x, y, col, kind="sphere", size=1.0):
        rng, k = self.rng, self.k * size
        if kind == "glitter":                                  # a cloud of white sparks that keeps twinkling
            for j in range(12):
                self.at(self.t + j * 0.1, self._twinkle, x, y, 7.5 * k * (0.45 + 0.05 * j), col)
            return self.sounds.append((self.t, "crackle", size))
        if kind == "ring":
            super().burst(x, y, col, kind, size)
            return self.sounds.append((self.t, "boom", size))
        # a chrysanthemum: a full ball of separate stars, with a ring of a second colour and a bright heart
        second = (ROSE, JADE, ICE, VIOLET, GOLD)[int(rng.integers(5))]
        for n, reach, c, bright in ((300, 1.0, col, 1.0), (120, 0.58, second, 1.1), (50, 0.26, WHITE, 1.5)):
            d = rng.normal(size=(n, 3))
            d /= np.linalg.norm(d, axis=1, keepdims=True)
            if reach == 0.58:
                d[:, 2] *= 0.25                                # the second colour is a ring facing us
                d /= np.linalg.norm(d, axis=1, keepdims=True)
            sp = 9.0 * k * reach * rng.uniform(0.96, 1.0, n)
            self._spawn(x, y, d[:, 0] * sp * ASPECT, d[:, 1] * sp, rng.uniform(1.3, 1.8, n), c, 1.9, 0.45, bright * (0.75 + 0.35 * d[:, 2]))
        self._spawn(x, y, 0.0, 0.0, 0.2, WHITE, 0, 0, 2.4 * size)
        self.sounds.append((self.t, "boom", size))

    def _twinkle(self, x, y, radius, col):
        rng, n = self.rng, 26
        a, r = rng.uniform(0, math.tau, n), radius * np.sqrt(rng.random(n))
        tint = np.where(rng.random((n, 1)) < 0.5, np.array(WHITE), np.array(col))
        self._spawn(x + np.cos(a) * r * ASPECT, y + np.sin(a) * r, np.zeros(n), rng.uniform(0.5, 1.5, n), rng.uniform(0.1, 0.22, n), tint, 0, 0, 1.7)

    def mine(self, x, col, size=1.0):
        """A column of sparks thrown straight up from the lake."""
        rng, n = self.rng, 46
        self._spawn(x + rng.normal(0, 0.4, n), self.horizon, rng.normal(0, 0.7, n) * ASPECT, -rng.uniform(6, 21, n) * self.k * size,
                    rng.uniform(0.8, 1.5, n), col, 1.5, 1.3, 1.0, 1.0)
        self.sounds.append((self.t, "pop", 0.9))

    def shell(self, when, x, y, col, kind="sphere", size=1.0):
        """A rocket that leaves early so that it breaks exactly at `when`."""
        self.at(when - 0.75, self.trails.append, [x, when - 0.75, when, y])
        self.at(when, self.burst, x, y, col, kind, size)

    def volley(self, rows, col, elevs=(20,), speed=13, sides=(-1, 1)):
        for r in rows:
            for elev in elevs:
                for side in sides:
                    self.comet(r, side, elev, speed, col)
        self.sounds.append((self.t, "pop", 0.5))

    def tree(self, col):
        for r in self.fire_rows[::3]:
            f = (r - self.top) / self.span
            for elev in (12, 38, 64):
                for side in (-1, 1):
                    self.comet(r, side, elev, 6 + 14 * f, col, 1.1)
        self.sounds.append((self.t, "pop", 1.0))

    def crown(self, col):
        for i in range(9):
            for side in (-1, 1):
                self.comet(self.top + 1, side, 12 + i * 9.5, 17, col, 1.3, 1.4, 0.7)
        self.sounds.append((self.t, "pop", 1.0))

    def pour(self, col):
        rows = self.fire_rows[::3]
        for side in (-1, 1):
            x = np.where(side < 0, self.left[rows], self.right[rows])
            n = len(rows)
            self._spawn(x, rows, side * self.rng.uniform(0.5, 4, n) * ASPECT, self.rng.uniform(-1, 1, n),
                        self.rng.uniform(1.2, 2.0, n), col, 0.8, 1.5, 0.8)

    def swirl(self, p, col, flip):
        """One shot of the opening: comets fired straight out of the tower, the firing point climbing it and
        turning around it, so that two strands of shots draw a double helix; p runs 0 (base) to 1 (tip)."""
        reach = math.sin(math.tau * 3 * p + (math.pi if flip else 0))
        row = int(self.base - 1 - p * (self.base - self.top - 2))
        self.comet(row, 1 if reach > 0 else -1, 6, (4 + 30 * abs(reach)) * (1 - 0.4 * p), col, 0.9, 2.2, 0.04)

    def halo(self, row, col, size=1.0):
        """A horizontal ring of sparks opening out around the tower, seen edge-on as a flat ellipse."""
        rng, n = self.rng, 110
        a = np.linspace(0, math.tau, n, endpoint=False) + rng.uniform(0, 0.1)
        sp = 9.5 * self.k * size * rng.uniform(0.94, 1.0, n)
        near = 0.7 + 0.5 * np.sin(a)                           # the half of the ring nearer to us
        self._spawn(self.cx, row, np.cos(a) * sp * ASPECT, np.sin(a) * sp * 0.2, rng.uniform(1.0, 1.5, n),
                    col, 1.6, 0.18, near)
        self.sounds.append((self.t, "pop", 0.8))

    def colour(self, col):
        self.tint_to = np.array(col) * 0.3 + np.array((0.55, 0.75, 1.0)) * 0.7   # a wash over the tower's own blue-white

    # ── the show, written out bar by bar ────────────────────────────────────
    def _plan(self):
        rng, w, h, cx = self.rng, self.w, self.h, self.cx
        rows = self.fire_rows
        eighths = np.array_split(rows, 8)                      # the tower in eight slices, base to tip
        palette = (GOLD, ROSE, JADE, ICE, VIOLET, WHITE, RED, GREEN)

        def sky(when, size=1.0, col=None, kind=None):
            x = cx + rng.choice((-1, 1)) * rng.uniform(w * 0.14, w * 0.42)
            y = rng.uniform(h * 0.07, h * 0.42)
            self.shell(when, x, y, col or palette[int(rng.integers(len(palette)))],
                       kind or "sphere", size)

        # the countdown: a quiet pair of comets on each number
        for c in range(1, int(DROP)):
            self.at(c, self.volley, rows[::14], WHITE, (55,), 7)
        # bars 3-4: the opening. Shots fly out of the tower in a double helix that climbs from base to tip
        self.at(DROP, self.colour, ROSE)
        shots = 168
        for i in range(shots):
            when, p = DROP + 3.5 * i / shots, i / (shots - 1)
            self.at(when, self.swirl, p, ROSE, False)
            self.at(when, self.swirl, p, ICE, True)
        for e in range(14):
            self.at(DROP + e * BEAT / 2, self.sounds.append, (DROP + e * BEAT / 2, "pop", 0.4 + e * 0.03))
        self.at(DROP + 3.5, self.burst, cx, self.top, GOLD, "ring", 1.1)
        self.at(DROP + 3.5, self.halo, self.top + 2, WHITE, 1.2)
        sky(DROP + BAR + BEAT), sky(DROP + BAR + 3 * BEAT)
        # bars 5-6: a fir-tree fan from every level on each beat, shells on the off-beats
        self.at(8, self.colour, WHITE)
        for b in range(8):
            self.at(8 + b * BEAT, self.tree, WHITE if b % 2 == 0 else GOLD)
            if b % 2:
                sky(8 + b * BEAT, 1.1)
        # bars 7-8: the spiral, left and right trading eighth notes as it climbs
        self.at(12, self.colour, RED)
        for e in range(16):
            self.at(12 + e * BEAT / 2, self.volley, eighths[e % 8], RED if e < 8 else ROSE, (35,), 15, (-1 if e % 2 else 1,))
            if e % 4 == 0:
                sky(12 + e * BEAT / 2, 1.1)
            if e % 2 == 0:                                     # a ring around the tower on each beat, stepping down from the tip
                b = e // 2
                self.at(12 + b * BEAT, self.halo, int(self.top + 2 + b / 9 * self.span), ICE if b % 2 else WHITE, 0.8 + b * 0.07)
        # bars 9-10: the breakdown. Gold rain off the setbacks, the facade strobing, slow big shells
        self.at(16, self.colour, GOLD)
        for i in range(40):
            self.at(16 + i * 0.09, self.pour, GOLD)
        self.at(16, setattr, self, "strobe_until", 19.6)
        for b in range(8):                                     # the tower is quiet here, so the sky fills with shells
            sky(16 + b * BEAT, 1.25, palette[b % 6])
        # bars 11-12: the classic. Red comets fly off the two sides in turn, climbing the tower twice
        self.at(20, self.colour, RED)
        flights = rows[::2]
        for p in range(2):
            for i, r in enumerate(flights):
                self.at(20 + p * BAR + 1.8 * i / len(flights), self.comet, r, 1 if i % 2 else -1, 38, 15, RED, 1.1)
            for e in range(8):
                self.at(20 + p * BAR + e * BEAT / 2, self.sounds.append, (20 + p * BAR + e * BEAT / 2, "pop", 0.6))
        for b in range(1, 8, 2):
            sky(20 + b * BEAT, 1.1, (JADE, GOLD, ICE, GREEN)[b // 2])
        # bars 13-15: the finale, with new fireworks: fans sweeping up and down the tower, mines off the lake,
        # chrysanthemums on the beats and glitter between them
        self.at(FINALE, setattr, self, "strobe_until", LAST)
        for b in range(12):
            t = FINALE + b * BEAT
            self.at(t, self.colour, palette[b % 6])
            for e in range(2):
                q = b * 2 + e
                elev = 12 + 13 * (q % 6 if (q // 6) % 2 == 0 else 5 - q % 6)       # the fan waves up, then down
                self.at(t + e * BEAT / 2, self.volley, rows[3::5], GOLD if q % 2 == 0 else WHITE, (elev,), 15)
            for side in (-1, 1):
                self.at(t, self.mine, cx + side * w * (0.16 if b % 2 == 0 else 0.33), palette[(b + 2) % 6], 1.0 + 0.3 * (b % 2))
            x = cx + (-1 if b % 2 else 1) * w * rng.uniform(0.2, 0.4)
            self.shell(t, x, h * rng.uniform(0.1, 0.32), palette[(b + 4) % 6] if b % 3 else GOLD, "sphere", 1.2)
            self.shell(t + BEAT / 2, cx - (x - cx) * rng.uniform(0.6, 1.0), h * rng.uniform(0.08, 0.3), palette[(b + 1) % 6], "glitter", 1.2)
            if b % 4 == 0:
                self.at(t, self.crown, palette[(b + 1) % 6])
        # bar 16: one last hit, then chrysanthemums and glitter hanging in the quiet
        self.at(LAST, self.colour, GOLD)
        self.at(LAST, self.tree, WHITE)
        self.at(LAST, self.crown, GOLD)
        for dx in (-0.36, -0.18, 0.18, 0.36):
            self.shell(LAST, cx + dx * w, h * (0.12 + abs(dx) * 0.4), GOLD, "sphere", 1.5)
            self.at(LAST, self.mine, cx + dx * w, WHITE, 1.5)
        self.shell(LAST, cx, h * 0.06, WHITE, "glitter", 2.2)

    def _direct(self, dt):
        t = self.t
        while self.events and self.events[0][0] <= t:
            _, _, fn, args = __import__("heapq").heappop(self.events)
            fn(*args)
        for x, t0, t1, y in self.trails:                        # rockets climbing to their mark
            p = (t - t0) / (t1 - t0)
            self._spawn(x, self.horizon - (self.horizon - y) * (1 - (1 - p) ** 2), 0.0, 0.0, 0.22, (1.0, 0.8, 0.5), 0, 0.3, 0.8)
        self.trails = [r for r in self.trails if r[2] > t]
        on = DROP <= t < LAST + 0.5
        self.pulse = 1 + (0.7 * math.exp(-((t % BEAT) / BEAT) * 5) if on else 0)      # the facade kicks with the drum
        if on:                                                 # and a band of light runs down it once a bar
            self.pulse = self.pulse * (1 + 1.6 * np.exp(-((self.fmap - (t % BAR) / BAR * 1.2) / 0.05) ** 2))
        self._fountain_step(dt)


# ── the music and the sound of the show ─────────────────────────────────────
F3 = 174.61
CHORDS = ((0, 4, 7), (-5, -1, 2), (-3, 0, 4), (-7, -3, 0))               # F, C, D minor, B flat: a bar each
MELODY = ((4, 7, 4, 0, 4, 7, 9, 7), (2, 7, 2, -1, 2, 7, 11, 7), (4, 9, 4, 0, 4, 9, 12, 9), (5, 9, 5, 0, 5, 9, 7, 4))


def soundtrack(sounds, seed=7, sr=44100):
    """Four seconds of countdown (a drum and a bell on each number, a clock ticking, a long rise), then
    an anthem in F at 120 beats a minute with a breakdown in the middle and a last hit at the end."""
    rng = np.random.default_rng(seed)
    n = int(LENGTH * sr)
    out = np.zeros((n, 2), np.float32)
    t = np.arange(n) / sr

    def noise(length, lo, hi):
        spec = np.fft.rfft(rng.normal(size=length))
        f = np.fft.rfftfreq(length, 1 / sr)
        x = np.fft.irfft(spec / (1 + (f / hi) ** 4) * (f / (f + lo + 1e-9)) ** 2, length)
        return (x / (np.abs(x).max() + 1e-9)).astype(np.float32)

    def add(sig, at, gain, pan=0.5):
        i = int(round(at * sr))
        if 0 <= i < n:
            sig = sig[:n - i] * gain
            out[i:i + len(sig), 0] += sig * (1 - pan) ** 0.5 * 1.414
            out[i:i + len(sig), 1] += sig * pan ** 0.5 * 1.414

    def tone(length):
        return np.arange(int(length * sr)) / sr

    def hz(semis):
        return F3 * 2 ** (semis / 12)

    def saw(f, tt, harmonics=7):
        return sum(np.sin(math.tau * f * h * tt) / h for h in range(1, harmonics + 1))

    k = tone(0.32)
    kick = (np.sin(math.tau * (45 * k + 38 * (1 - np.exp(-k * 28)) / 28 * 2.4)) * np.exp(-k * 11)).astype(np.float32)
    clap = noise(int(0.2 * sr), 1000, 7000) * np.exp(-tone(0.2) * 22)
    hat = noise(int(0.05 * sr), 6000, 14000) * np.exp(-tone(0.05) * 90)
    openhat = noise(int(0.2 * sr), 5000, 13000) * np.exp(-tone(0.2) * 16)
    crash = noise(int(2.5 * sr), 3000, 12000) * np.exp(-tone(2.5) * 1.8)
    d = tone(1.2)
    drum = (np.sin(math.tau * (55 * d + 30 * (1 - np.exp(-d * 18)) / 18)) * np.exp(-d * 4)).astype(np.float32) \
        + noise(len(d), 60, 900) * np.exp(-d * 9) * 0.5
    b = tone(0.9)

    def bell(f):
        return ((np.sin(math.tau * f * b) + 0.4 * np.sin(math.tau * f * 2.01 * b) + 0.2 * np.sin(math.tau * f * 3.02 * b))
                * np.exp(-b * 5)).astype(np.float32)

    # the countdown
    for c in range(int(DROP)):
        add(drum, c, 0.75)
        add(bell(hz(24)), c, 0.22)                               # the same note on 4, 3, 2, 1 ...
        for e in range(8 if c == DROP - 1 else 4):               # a clock, twice as fast in the last second
            add(hat, c + e / (8 if c == DROP - 1 else 4), 0.10, 0.4 + 0.2 * (e % 2))
    add(bell(hz(36)), DROP, 0.25)                                # ... and an octave up on zero
    rise = t[:int(DROP * sr)]
    sweep = np.sin(math.tau * (110 * rise + (880 - 110) / (2 * DROP) * rise ** 2)) * (rise / DROP) ** 3
    add(sweep.astype(np.float32), 0, 0.10)
    add(noise(len(rise), 1500, 9000) * (rise / DROP) ** 2, 0, 0.22)
    add((np.sin(math.tau * hz(-24) * rise) * np.clip(rise, 0, 1)).astype(np.float32), 0, 0.16)

    # the drums
    for beat in range(int(DROP / BEAT), int(LAST / BEAT)):
        at = beat * BEAT
        calm, finale = 16 <= at < 20, at >= FINALE
        if not calm:
            add(kick, at, 0.85)
            add(openhat, at + BEAT / 2, 0.11, 0.6)
            if beat % 2 == 1:
                add(clap, at, 0.30)
        for e in range(4 if finale else 2):
            add(hat, at + e * BEAT / (4 if finale else 2), 0.07 if e % 2 else 0.11, 0.6)
    for i in range(24):                                          # a roll that doubles up, out of the breakdown
        at = 18 + i / 8 if i < 8 else 19 + (i - 8) / 16
        add(clap, at, 0.10 + 0.012 * i)
    for at in (DROP, 8, 12, 20, FINALE, LAST):
        add(crash, at, 0.28)
    for a, z in ((18.0, 20.0), (22.0, FINALE), (29.0, LAST)):    # risers into each section
        length = int((z - a) * sr)
        add(noise(length, 1500, 9000) * np.linspace(0, 1, length) ** 2, a, 0.20)
    add(kick, LAST, 1.0), add(drum, LAST, 0.8)

    # harmony, bass and the tune
    music = np.zeros(n, np.float32)
    pump = 1 - 0.55 * np.exp(-((t % BEAT) / BEAT) * 5)           # everything ducks under the kick
    pump[(t >= 16) & (t < 20)] = 1.0
    bars = int((LENGTH - DROP) / BAR)
    for bar in range(bars):
        s0 = DROP + bar * BAR
        chord, tune = CHORDS[bar % 4], MELODY[bar % 4]
        if s0 >= LAST:
            chord, tune = CHORDS[0], None                        # home, and held
        i0, i1 = int(s0 * sr), min(n, int((s0 + BAR + 0.3) * sr))
        lt = t[i0:i1] - s0
        env = np.clip(lt / 0.05, 0, 1) * np.clip((BAR + 0.3 - lt) / 0.3, 0, 1)
        pad = sum(saw(hz(c + 12) * dt, lt, 5) for c in chord for dt in (0.997, 1.003))
        music[i0:i1] += (pad * env * 0.020 * (1.4 if s0 >= FINALE else 1.0)).astype(np.float32)
        calm = 16 <= s0 < 20
        for e in range(8):
            at = s0 + e * BEAT / 2
            j = int(round(at * sr))
            if s0 < LAST and not calm and e % 2 == 1:            # the bass answers the kick on the off-beats
                bt = tone(0.24)[:n - j]
                bass = (np.sin(math.tau * hz(chord[0] - 12) * bt) + 0.35 * saw(hz(chord[0] - 12), bt, 4)) * np.exp(-bt * 7)
                music[j:j + len(bt)] += (bass * 0.15).astype(np.float32)
            if tune is not None and s0 >= 8:                     # the tune comes in after the opening
                pt = tone(0.7)[:n - j]
                f = hz(tune[e] + 12)
                note = saw(f, pt, 6) * np.exp(-pt * (5 if calm else 7))
                if s0 >= FINALE:
                    note = note + 0.6 * saw(f * 2, pt, 4) * np.exp(-pt * 8)   # an octave up for the finale
                music[j:j + len(pt)] += (note * (0.050 if calm else 0.040)).astype(np.float32)
    echo = int(0.375 * sr)                                       # a dotted-eighth echo, in time
    music[echo:] += music[:-echo] * 0.3
    out += (music * pump)[:, None]

    # the fireworks themselves, quieter than the drums they land on
    tt = tone(2.0)
    for at, kind, size in sounds:
        pan = float(rng.uniform(0.2, 0.8))
        if kind == "pop":
            add(noise(int(0.3 * sr), 200, 2500) * np.exp(-tone(0.3) * 16), at, 0.10 * size, pan)
        else:
            boom = noise(len(tt), 20, 450) * np.exp(-tt * 4.5) + np.sin(math.tau * 50 * tt) * np.exp(-tt * 9) * 0.7
            add(boom.astype(np.float32), at, 0.16 * min(size, 2.0), pan)
            if kind == "crackle" or size > 1.4:
                c = noise(len(tt), 2500, 9000) * (rng.random(len(tt)) < 0.02) * np.exp(-tt * 1.6)
                add(c.astype(np.float32), at + 0.3, 0.14, pan)
    out *= (np.clip((LENGTH - t) / 1.6, 0, 1) * np.clip(t / 0.05, 0, 1))[:, None]
    return np.tanh(out * 1.15)


def main():
    ap = argparse.ArgumentParser(description="Burj Khalifa New Year show in ASCII, cut to the beat")
    ap.add_argument("--export", metavar="FILE.mp4", help="render the video with sound (needs Pillow + ffmpeg)")
    ap.add_argument("--silent", action="store_true", help="export without the soundtrack")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--cols", type=int, help="width in characters (default: terminal width, or 180 for export)")
    ap.add_argument("--rows", type=int, help="height in characters (terminal playback only)")
    ap.add_argument("--size", default="1080x1920", help="video size for --export")
    ap.add_argument("--font", help="monospace .ttf to use for --export")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    args.countdown, args.seconds = int(DROP), LENGTH
    if not args.export:
        return play(args, BeatShow)
    args.cols = args.cols or 180                               # small characters, for a finer picture
    out, tmp = args.export, tempfile.mkdtemp()
    if not args.silent:
        args.export = os.path.join(tmp, "video.mp4")
    show = export(args, BeatShow)
    if not args.silent:
        audio = soundtrack(show.sounds, args.seed)
        with wave.open(os.path.join(tmp, "audio.wav"), "wb") as wf:
            wf.setnchannels(2), wf.setsampwidth(2), wf.setframerate(44100)
            wf.writeframes((audio * 32000).astype(np.int16).tobytes())
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", args.export, "-i", os.path.join(tmp, "audio.wav"),
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out], check=True)
        print("saved", out, "(with sound)")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
