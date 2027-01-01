#!/usr/bin/env python3
"""The Burj Khalifa show as points of light, full frame, cut to the beat.

Same scene as dubai.py (tower, skyline, fountain, lake), without the editor
panel and with the show written against the 120 bpm soundtrack: the opening
ribbons coil up the tower, rings open around it, and every shell breaks on a
beat.

    pip install numpy pillow          (and ffmpeg on your PATH)
    python beat_show.py               # writes Burj_Beat.mp4, 1080x1920, 32 s
    python beat_show.py --preview 7   # one frame, as preview.png
"""
import argparse
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave

import numpy as np
from PIL import Image

import dubai

dubai.SH, dubai.HORIZON, dubai.FOCAL = 1920, 1080, 2150.0      # fill the whole frame with a tall tower
dubai.SLIM = 0.8                                              # and a slender one
dubai.ARC_R, dubai.RING_X, dubai.RING_R = 200.0, 228.0, 30.0  # the fountain fits inside the frame, across the tower's foot
dubai.WATER_GAIN = 0.34
dubai.REFLECT = 0.4                                           # only a hint of reflection in the lake
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from burj_beat import BAR, BEAT, DROP, FINALE, LAST, LENGTH, dance, soundtrack  # noqa: E402
from dubai import BODY, GOLD, Burj, Fountain, Scene, rgb  # noqa: E402

WHITE, ICE, ROSE, JADE = rgb("#FFF4DC"), rgb("#9AD8FF"), rgb("#FF497E"), rgb("#45F4DB")
RED, GREEN, VIOLET = rgb("#FF3B30"), rgb("#34E27A"), rgb("#B388FF")
PALETTE = (GOLD, ROSE, JADE, ICE, VIOLET, WHITE)


class BeatScene(Scene):
    def __init__(self, seed):
        burj, lake = Burj(), Fountain()
        burj.count = (0.0, DROP)                                # 4, 3, 2, 1 on the facade
        super().__init__(burj, lake, seed)
        self.plan()

    # the fountain dances a different figure in each section (see burj_beat.dance)
    def jets(self):
        v, lean, tint = dance(self.t, self.arc, len(self.noz_i))
        return v * 1.3, lean, tint                              # a third faster off the nozzle: two thirds higher

    def step(self, dt):
        t = self.t + dt
        on = DROP <= t < LAST + 0.5
        self.pulse = 1 + (0.8 * math.exp(-((t % BEAT) / BEAT) * 5) if on else 0)
        super().step(dt)

    # ── firing ──────────────────────────────────────────────────────────────
    def colour(self, col):
        self.tint_to = (col * 0.35 + np.array((0.55, 0.75, 1.0)) * 0.65).astype(np.float32)   # a wash over the tower's own blue-white

    def volley(self, ters, col, elev=20, speed=250, n=3):
        for ter in ters:
            self.comet(ter, elev, speed, col, 1.3, n)

    def tree(self, col):
        for ter in self.terraces:
            for elev in (8, 34, 60):
                self.comet(ter, elev, 130 + 190 * max(0.15, 1 - ter[0] / BODY), col, 1.4, 2)

    def crown(self, col):
        for y in (BODY + 40, BODY + 130, self.top - 8):
            for az in np.linspace(0, math.tau, 14, endpoint=False):
                for elev in (20, 48, 72):
                    self.comet(np.array([y, 0, 0, math.cos(az), math.sin(az)]), elev, 330, col, 1.6, 1)

    def pour(self, col):
        for ter in self.terraces[::2]:
            vel = np.stack([ter[3] * self.rng.uniform(5, 40, 3), self.rng.uniform(-10, 10, 3),
                            ter[4] * self.rng.uniform(5, 40, 3)], 1)
            self.emit((ter[1], ter[0], ter[2]), vel, self.rng.uniform(1.6, 2.6, 3), col, 0.6, 1.0, 0.7)

    def swirl(self, p, col, flip):
        """One shot of the opening: comets fired straight out of the tower, the firing point climbing it and
        turning around it, so that two strands of shots draw a double helix; p runs 0 (base) to 1 (tip)."""
        a = math.tau * 3 * p + (math.pi if flip else 0)
        d = np.array([math.cos(a), 0.12, math.sin(a)])
        n = 6
        vel = d * (380 * (1 - 0.4 * p)) * self.rng.uniform(0.8, 1.0, (n, 1)) + self.rng.normal(0, 5, (n, 3))
        self.emit((d[0] * 10, p * (self.top - 6), d[2] * 10), vel, self.rng.uniform(0.8, 1.1, n), col, 2.2, 0.08, 2.4, 1.0)

    def halo(self, y, col, size=1.0):
        """A horizontal ring of sparks opening out around the tower."""
        n = 220
        a = np.linspace(0, math.tau, n, endpoint=False) + self.rng.uniform(0, 0.1)
        sp = 230 * size * self.rng.uniform(0.95, 1.0, n)
        vel = np.stack([np.cos(a) * sp, self.rng.uniform(-4, 10, n), np.sin(a) * sp], 1)
        self.emit((0, y, 0), vel, self.rng.uniform(1.1, 1.6, n), col, 1.6, 0.15, 1.0, 0.2)
        self.sounds.append((self.t, "pop", 0.8))

    def burst(self, pos, col, kind="peony", size=1.0):
        rng = self.rng
        if kind == "glitter":                                    # a cloud of sparks that keeps twinkling
            for j in range(12):
                self.at(self.t + j * 0.1, self._twinkle, pos, 150 * size * (0.45 + 0.05 * j), col)
            return self.sounds.append((self.t, "crackle", size))
        if kind == "ring":
            return super().burst(pos, col, kind, size)
        # a chrysanthemum: a full ball of separate stars, with a ring of a second colour and a bright heart
        second = (ROSE, JADE, ICE, VIOLET, GOLD)[int(rng.integers(5))]
        for n, reach, c, bright in ((900, 1.0, col, 1.5), (320, 0.58, second, 1.7), (120, 0.26, WHITE, 2.2)):
            d = rng.normal(size=(n, 3))
            d /= np.linalg.norm(d, axis=1, keepdims=True)
            if reach == 0.58:
                d[:, 2] *= 0.25                                  # the second colour is a ring facing us
                d /= np.linalg.norm(d, axis=1, keepdims=True)
            self.emit(pos, d * (250 * size * reach * rng.uniform(0.96, 1.0, (n, 1))), rng.uniform(1.4, 2.0, n), c, 1.9, 0.45, bright)
        self.emit(pos, (0, 0, 0), 0.18, (1, 0.95, 0.85), 0, 0, 9 * size)
        self.sounds.append((self.t, "boom", size))

    def _twinkle(self, pos, radius, col):
        n = 70
        d = self.rng.normal(size=(n, 3))
        d *= (radius * self.rng.random(n) ** (1 / 3) / np.linalg.norm(d, axis=1))[:, None]
        for tint, part in ((WHITE, d[::2]), (col, d[1::2])):
            for p in part:
                self.emit(pos + p, (0, -8, 0), float(self.rng.uniform(0.1, 0.22)), tint, 0, 0, 3.0)

    def mine(self, x, z, col, size=1.0):
        """A column of sparks thrown straight up from the lake."""
        n = 90
        vel = np.stack([self.rng.normal(0, 14, n), self.rng.uniform(120, 420, n) * size, self.rng.normal(0, 14, n)], 1)
        self.emit((x, 0, z), vel, self.rng.uniform(0.9, 1.6, n), col, 1.5, 1.2, 1.0, 1.0)
        self.sounds.append((self.t, "pop", 0.9))

    def shell(self, when, pos, col, kind="peony", size=1.5):
        """A rocket that leaves early so that it breaks exactly at `when`."""
        rise = 0.75
        self.at(when - rise, self.emit, (pos[0], 0, pos[2]), (0, pos[1] / rise, 0), rise, (1.0, 0.8, 0.5), 0, 0, 1.2, 1.0)
        self.at(when, self.burst, pos, col, kind, size)

    # ── the show, bar by bar ────────────────────────────────────────────────
    def plan(self):
        rng = self.rng
        eighths = np.array_split(self.terraces, 8)               # the tower in eight slices, base to tip

        def sky(when, size=1.1, col=None, kind=None):
            a, r = rng.uniform(0, math.tau), rng.uniform(170, 330)
            pos = (r * math.cos(a), rng.uniform(430, 920), r * math.sin(a) * 0.6)
            self.shell(when, pos, PALETTE[int(rng.integers(6))] if col is None else col,
                       kind or "peony", size)

        # bars 3-4: the opening. Shots fly out of the tower in a double helix that climbs from base to tip
        self.at(DROP, self.colour, ROSE)
        shots = 168
        for i in range(shots):
            when, p = DROP + 3.5 * i / shots, i / (shots - 1)
            self.at(when, self.swirl, p, ROSE, False)
            self.at(when, self.swirl, p, ICE, True)
        for e in range(14):
            self.at(DROP + e * BEAT / 2, self.sounds.append, (DROP + e * BEAT / 2, "pop", 0.4 + e * 0.03))
        self.at(DROP + 3.5, self.halo, self.top - 20, WHITE, 1.2)
        sky(DROP + BAR + BEAT), sky(DROP + BAR + 3 * BEAT)
        # bars 5-6: fans from every level on each beat, shells on the off-beats
        self.at(8, self.colour, WHITE)
        for b in range(8):
            self.at(8 + b * BEAT, self.tree, WHITE if b % 2 == 0 else GOLD)
            if b % 2:
                sky(8 + b * BEAT)
        # bars 7-8: comets climb on the eighth notes while rings step down the tower on the beats
        self.at(12, self.colour, RED)
        for e in range(16):
            self.at(12 + e * BEAT / 2, self.volley, eighths[e % 8], RED if e < 8 else ROSE, 30, 270)
            if e % 2 == 0:
                b = e // 2
                self.at(12 + b * BEAT, self.halo, 760 - b * 95, ICE if b % 2 else WHITE, 0.8 + b * 0.07)
            if e % 4 == 0:
                sky(12 + e * BEAT / 2)
        # bars 9-10: the breakdown. Gold rain off the terraces, the facade strobing, slow willows
        self.at(16, self.colour, GOLD)
        for i in range(44):
            self.at(16 + i * 0.085, self.pour, GOLD)
        self.at(16, setattr, self, "strobe_until", 19.6)
        for b in range(8):                                       # the tower is quiet here, so the sky fills with shells
            sky(16 + b * BEAT, 1.2, PALETTE[b % 6])
        # bars 11-12: the classic. Red comets fly off the terraces in turn, climbing the tower twice
        self.at(20, self.colour, RED)
        for p in range(2):
            for i, ter in enumerate(self.terraces):
                self.at(20 + p * BAR + 1.8 * i / len(self.terraces), self.comet, ter, 38, 340, RED, 1.4, 9)
            for e in range(8):
                self.at(20 + p * BAR + e * BEAT / 2, self.sounds.append, (20 + p * BAR + e * BEAT / 2, "pop", 0.6))
        for b in range(1, 8, 2):
            sky(20 + b * BEAT, 1.1, (JADE, GOLD, ICE, GREEN)[b // 2])
        # bars 13-15: the finale, with new fireworks: fans sweeping up and down the tower, mines off the lake,
        # chrysanthemums on the beats and glitter between them
        self.at(FINALE, setattr, self, "strobe_until", LAST)
        for b in range(12):
            t = FINALE + b * BEAT
            self.at(t, self.colour, PALETTE[b % 6])
            for e in range(2):
                q = b * 2 + e
                elev = 12 + 13 * (q % 6 if (q // 6) % 2 == 0 else 5 - q % 6)       # the fan waves up, then down
                self.at(t + e * BEAT / 2, self.volley, self.terraces[::2], GOLD if q % 2 == 0 else WHITE, elev, 280, 2)
            for side in (-1, 1):
                self.at(t, self.mine, side * (120 if b % 2 == 0 else 230), -250, PALETTE[(b + 2) % 6], 1.0 + 0.3 * (b % 2))
            a, r = rng.uniform(0, math.tau), rng.uniform(180, 320)
            pos = (r * math.cos(a), rng.uniform(520, 900), r * math.sin(a) * 0.6)
            self.shell(t, pos, PALETTE[(b + 4) % 6] if b % 3 else GOLD, "peony", 1.15)
            self.shell(t + BEAT / 2, (-pos[0], rng.uniform(480, 900), pos[2]), PALETTE[(b + 1) % 6], "glitter", 1.3)
            if b % 4 == 0:
                self.at(t, self.crown, PALETTE[(b + 1) % 6])
        # bar 16: one last hit, then chrysanthemums and glitter hanging in the quiet
        self.at(LAST, self.colour, GOLD)
        self.at(LAST, self.tree, WHITE)
        self.at(LAST, self.crown, GOLD)
        for x in (-320, -160, 160, 320):
            self.shell(LAST, (x, 900 - abs(x) * 0.9, 60), GOLD, "peony", 1.4)
            self.at(LAST, self.mine, x * 0.7, -250, WHITE, 1.4)
        self.shell(LAST, (0, 960, 0), WHITE, "glitter", 2.2)


def main():
    ap = argparse.ArgumentParser(description="Burj Khalifa show as points of light, cut to the beat")
    ap.add_argument("--out", default="Burj_Beat.mp4")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--preview", type=float, metavar="SECOND", help="save one frame as preview.png instead")
    ap.add_argument("--silent", action="store_true", help="leave out the soundtrack")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    scene = BeatScene(args.seed)
    dt, total = 1.0 / args.fps, int(LENGTH * args.fps)
    tmp = tempfile.mkdtemp()
    video = args.out if args.silent else os.path.join(tmp, "video.mp4")
    ff = None
    if args.preview is None:
        if not shutil.which("ffmpeg"):
            sys.exit("ffmpeg is needed to write the video")
        ff = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                               "-s", "%dx%d" % (dubai.W, dubai.SH), "-r", str(args.fps), "-i", "-", "-c:v", "libx264",
                               "-pix_fmt", "yuv420p", "-crf", "17", "-movflags", "+faststart", video], stdin=subprocess.PIPE)
    for n in range(total):
        scene.step(dt)
        if args.preview is not None and scene.t < args.preview - 1.5:
            continue                                               # nothing on screen depends on these frames
        frame = (np.clip(scene.render(), 0, 1) * 255).astype(np.uint8)
        if args.preview is not None:
            if scene.t >= args.preview:
                Image.fromarray(frame).save("preview.png")
                return print("saved preview.png")
            continue
        ff.stdin.write(frame.tobytes())
        if (n + 1) % args.fps == 0:
            print("\rrendering %d/%d s" % ((n + 1) // args.fps, LENGTH), end="", file=sys.stderr)
    ff.stdin.close()
    ff.wait()
    if not args.silent:
        audio = soundtrack(scene.sounds, args.seed)
        with wave.open(os.path.join(tmp, "audio.wav"), "wb") as wf:
            wf.setnchannels(2), wf.setsampwidth(2), wf.setframerate(44100)
            wf.writeframes((audio * 32000).astype(np.int16).tobytes())
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", video, "-i", os.path.join(tmp, "audio.wav"), "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", args.out], check=True)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\nsaved", args.out, file=sys.stderr)


if __name__ == "__main__":
    main()
