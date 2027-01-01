#!/usr/bin/env python3
"""Burj Khalifa New Year show in ASCII, cut to the beat, with the Dubai Fountain.

The music is generated here at 120 beats a minute, and every cue in the show
is placed on its bars and beats: comets fire on the eighth notes, shells break
on the beat, the fountain and the tower's lights pulse with the kick drum.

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


class BeatShow(Show):
    HORIZON_F, TOP_F = 0.72, 0.09          # leave a deep lake for the fountain
    REFLECT = 0.4                          # a hint of reflection, so the fountain reads clearly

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

    def _mode(self):
        t = self.t
        for start, mode in ((LAST + 1, "idle"), (FINALE, "shoot"), (20, "wave"), (16, "sway"), (12, "shoot"), (8, "sway"), (DROP, "wave")):
            if t >= start:
                return mode
        return "idle"

    def _fountain_step(self, dt):
        t, rng, u = self.t, self.rng, self.noz_u
        mode, n = self._mode(), len(self.noz_u)
        if t < DROP:                                           # the lake stays dark until the countdown ends
            return
        lean = np.zeros(n, np.float32)
        if mode == "idle":
            v = 25 + 8 * np.sin(u * 20 + t * 2)
        elif mode == "wave":
            v = 35 + 60 * (0.5 + 0.5 * np.sin(math.tau * (u * 3 - t / BAR))) ** 2        # one wave per bar
        elif mode == "sway":
            v = np.full(n, 82.0)
            lean = 0.42 * np.sin(math.tau * t / BAR + u * 9)                            # one sway per bar
        else:
            v = 45 + 20 * np.sin(u * 30 + t * 3)
            v = v + 105 * np.exp(-((((u * 6 - t / BAR) % 1) - 0.5) / 0.12) ** 2)        # tall jets chase the bar
        if DROP <= t < LAST + 0.6:                             # every jet kicks on the beat
            v = v * (1 + (0.45 if t >= FINALE else 0.28) * math.exp(-((t % BEAT) / BEAT) * 5))
        if LAST <= t < LAST + 0.35:
            v = np.full(n, 135.0)                              # the last hit: everything, as high as it goes
        reps = 3
        nz = np.repeat(self.noz, reps, 0)
        vv = np.repeat(v, reps) * rng.uniform(0.9, 1.0, len(nz))
        ll = np.repeat(lean, reps) + rng.normal(0, 0.035, len(nz))
        new = np.zeros((len(nz), 9), np.float32)
        new[:, 0], new[:, 2] = nz[:, 0], nz[:, 1]
        new[:, 3], new[:, 4], new[:, 5] = nz[:, 2] * ll * vv, vv, nz[:, 3] * ll * vv
        new[:, 6:9] = {"idle": (0.55, 0.75, 1.0), "wave": (0.7, 0.85, 1.0), "sway": (1.0, 0.85, 0.6), "shoot": (1.0, 0.95, 0.85)}[mode]
        D = np.vstack([self.drops, new])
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
        rise = D[:, 1] * kx / ASPECT / depth
        ok = (cols >= 0) & (cols < w)
        crest = 0.55 + 1.0 * np.clip(1 - np.abs(D[:, 4]) / 50, 0, 1)                    # crests catch the light
        lit = D[:, 6:9] * (0.045 * (0.8 + 0.5 * near) * crest)[:, None]
        rows = np.clip(np.rint(foot - rise).astype(int), 0, h - 1)
        np.add.at(wet, (rows[ok], cols[ok]), lit[ok])
        rows = np.clip(np.rint(foot + rise * 0.5).astype(int), 0, h - 1)                # and its mirror in the lake
        np.add.at(wet, (rows[ok], cols[ok]), lit[ok] * 0.12)
        img += np.minimum(wet, 1.1) + blur(wet) * 0.12

    # ── firing, with a sound logged for each ────────────────────────────────
    def burst(self, x, y, col, kind="sphere", size=1.0):
        super().burst(x, y, col, kind, size)
        if kind != "ring":                                     # a core of another colour
            n, rng = 40, self.rng
            a = rng.uniform(0, math.tau, n)
            sp = rng.uniform(1, 3.5, n) * self.k * size
            tint = (ROSE, JADE, ICE, WHITE, VIOLET)[int(rng.integers(5))]
            self._spawn(x, y, np.cos(a) * sp * ASPECT, np.sin(a) * sp, rng.uniform(0.8, 1.3, n), tint, 1.7, 0.6, 1.2)
        self.sounds.append((self.t, "crackle" if kind == "willow" else "boom", size))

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
        """One puff of a ribbon of sparks that snakes up the tower in an S; p runs 0 (base) to 1 (tip)."""
        rng, n = self.rng, 7
        phase = math.tau * 2.5 * p + (math.pi if flip else 0)
        x = self.cx + (0.17 * self.w * (1 - p) ** 0.8 + 2) * math.sin(phase)
        y = self.base - p * (self.base - self.top)
        front = 0.75 + 0.45 * math.cos(phase)                  # the near side of the coil is brighter
        self._spawn(x, y, rng.normal(0, 1.6, n), rng.normal(0, 0.8, n), rng.uniform(0.9, 2.1, n), col, 2.0, 0.25, front)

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
        self.tint_to = np.array(col) * 0.6 + 0.4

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
                       kind or ("sphere", "sphere", "ring", "willow")[int(rng.integers(4))], size)

        # bars 3-4: the opening. Two ribbons of sparks coil up the tower in an S, crossing on every beat
        self.at(DROP, self.colour, ROSE)
        puffs = 192
        for i in range(puffs):
            when, p = DROP + 2 * BAR * i / puffs, i / (puffs - 1)
            self.at(when, self.swirl, p, ROSE, False)
            self.at(when, self.swirl, p, GOLD, True)
        for e in range(16):
            self.at(DROP + e * BEAT / 2, self.sounds.append, (DROP + e * BEAT / 2, "pop", 0.4 + e * 0.03))
        self.at(DROP + 2 * BAR, self.burst, cx, self.top, GOLD, "ring", 1.1)
        self.at(DROP + 2 * BAR, self.halo, self.top + 2, WHITE, 1.2)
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
            if e % 2 == 0:                                     # a ring around the tower on each beat, stepping upwards
                b = e // 2
                self.at(12 + b * BEAT, self.halo, int(self.base - (b + 1) / 9 * self.span), ICE if b % 2 else WHITE, 1.25 - b * 0.07)
        # bars 9-10: the breakdown. Gold rain off the setbacks, the facade strobing, slow big shells
        self.at(16, self.colour, GOLD)
        for i in range(40):
            self.at(16 + i * 0.09, self.pour, GOLD)
        self.at(16, setattr, self, "strobe_until", 19.6)
        for b in range(4):
            sky(16 + b * 2 * BEAT, 1.5, GOLD, "willow")
        # bars 11-12: the crown, a fan from the spire on every beat
        self.at(20, self.colour, GREEN)
        for b in range(8):
            self.at(20 + b * BEAT, self.crown, GREEN if b % 2 == 0 else GOLD)
            sky(20 + b * BEAT + BEAT / 2, 1.0)
            self.at(20 + b * BEAT, self.halo, self.top + 2 + (b % 2) * int(self.span * 0.12), WHITE if b % 2 == 0 else JADE, 1.0 + (b % 2) * 0.4)
        # bars 13-15: the finale, everything on every beat
        self.at(FINALE, setattr, self, "strobe_until", LAST)
        for b in range(12):
            t = FINALE + b * BEAT
            self.at(t, self.colour, palette[b % 6])
            self.at(t, self.tree, GOLD if b % 2 == 0 else WHITE)
            self.at(t, self.crown, palette[(b + 1) % 6])
            sky(t, 1.2), sky(t + BEAT / 2, 1.0)
            self.at(t, self.halo, int(self.top + 2 + (b % 4) / 4 * self.span * 0.7), palette[(b + 3) % 6], 1.3)
            for e in range(2):
                self.at(t + e * BEAT / 2, self.volley, eighths[(b * 2 + e) % 8], GOLD)
        # bar 16: one last hit, then gold willows hanging in the quiet
        self.at(LAST, self.colour, GOLD)
        self.at(LAST, self.tree, WHITE)
        self.at(LAST, self.crown, GOLD)
        for dx in (-0.36, -0.2, 0.0, 0.2, 0.36):
            self.shell(LAST, cx + dx * w, h * (0.13 + abs(dx) * 0.35), GOLD, "willow", 1.7)
        self.shell(LAST, cx, h * 0.05, WHITE, "ring", 1.6)
        for f in (0.05, 0.3, 0.55):
            self.at(LAST, self.halo, int(self.top + f * self.span), WHITE, 1.5)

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
        self._fountain_step(dt)


# ── the music and the sound of the show ─────────────────────────────────────
def soundtrack(sounds, seed=7, sr=44100):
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

    # drums
    k = tone(0.32)
    kick = (np.sin(math.tau * (45 * k + 38 * (1 - np.exp(-k * 28)) / 28 * 2.4)) * np.exp(-k * 11)).astype(np.float32)
    snare = noise(int(0.22 * sr), 900, 6000) * np.exp(-tone(0.22) * 20)
    hat = noise(int(0.05 * sr), 6000, 14000) * np.exp(-tone(0.05) * 90)
    crash = noise(int(2.5 * sr), 3000, 12000) * np.exp(-tone(2.5) * 1.8)
    beats = int(LENGTH / BEAT)
    for b in range(beats):
        at = b * BEAT
        if at < DROP or at > LAST:
            continue
        calm = 16 <= at < 20                                   # the breakdown keeps only a heartbeat
        if not calm or b % 4 == 0:
            add(kick, at, 0.85)
        if b % 2 == 1 and not calm:
            add(snare, at, 0.32)
        for e in range(4 if at >= FINALE else 2):
            add(hat, at + e * BEAT / (4 if at >= FINALE else 2), 0.10 if e % 2 else 0.16, 0.6)
    for at in (DROP, 12, 20, FINALE, LAST):
        add(crash, at, 0.30)
    for a, b in ((2.0, DROP), (22.0, FINALE), (29.0, LAST)):   # risers into each section
        length = int((b - a) * sr)
        ramp = np.linspace(0, 1, length) ** 2
        add(noise(length, 1500, 9000) * ramp, a, 0.20)

    # harmony: D minor, B flat, F, C; four seconds each, home again for the last hit
    chords = [(146.83, 174.61, 220.0), (116.54, 146.83, 174.61), (174.61, 220.0, 261.63), (130.81, 164.81, 196.0)]
    music = np.zeros(n, np.float32)
    for c in range(8):
        start, end = c * 4.0, c * 4.0 + 4.0
        notes = chords[c % 4]
        if c == 7:
            end = LAST
        segs = [(start, end, notes)] + ([(LAST, LENGTH, chords[0])] if c == 7 else [])
        for s0, s1, ns in segs:
            i0, i1 = int(s0 * sr), min(n, int((s1 + 0.4) * sr))
            lt = t[i0:i1] - s0
            env = np.clip(lt / 0.6, 0, 1) * np.clip((s1 + 0.4 - s0 - lt) / 0.5, 0, 1)
            pad = sum(np.sin(math.tau * f * d * lt) / hh for f in ns for d, hh in ((1, 1), (1.004, 1), (2, 3), (3, 6)))
            music[i0:i1] += (pad * env * 0.045).astype(np.float32)
            for e in range(int(round((s1 - s0) / (BEAT / 2)))):      # bass and a plucked line on the eighths
                at = s0 + e * BEAT / 2
                j = int(round(at * sr))
                if at >= DROP and at < LAST:
                    bt = tone(0.22)
                    bass = (np.sin(math.tau * ns[0] / 2 * bt) + 0.3 * np.sin(math.tau * ns[0] * bt)) * np.exp(-bt * 9)
                    music[j:j + len(bass)] += (bass[:n - j] * (0.16 if e % 2 == 0 else 0.10)).astype(np.float32)
                if at >= 1.0:
                    pt = tone(0.8)[:n - j]
                    f = ns[(e * 2 + e // 4) % 3] * (4 if e % 4 == 2 else 2)
                    music[j:j + len(pt)] += (np.sin(math.tau * f * pt) * np.exp(-pt * 6) * 0.05).astype(np.float32)
    echo = int(0.375 * sr)                                    # a dotted-eighth echo, in time
    music[echo:] += music[:-echo] * 0.3
    out += music[:, None]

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
    out *= (np.clip((LENGTH - t) / 1.6, 0, 1) * np.clip(t / 0.3, 0, 1))[:, None]
    return np.tanh(out * 1.15)


def main():
    ap = argparse.ArgumentParser(description="Burj Khalifa New Year show in ASCII, cut to the beat")
    ap.add_argument("--export", metavar="FILE.mp4", help="render the video with sound (needs Pillow + ffmpeg)")
    ap.add_argument("--silent", action="store_true", help="export without the soundtrack")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--cols", type=int, help="width in characters (default: terminal width, or 135 for export)")
    ap.add_argument("--rows", type=int, help="height in characters (terminal playback only)")
    ap.add_argument("--size", default="1080x1920", help="video size for --export")
    ap.add_argument("--font", help="monospace .ttf to use for --export")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    args.countdown, args.seconds = int(DROP), LENGTH
    if not args.export:
        return play(args, BeatShow)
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
