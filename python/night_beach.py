#!/usr/bin/env python3
"""A night beach drawn in code, as a grid of coloured dots.

Nothing here is traced from footage: the cloud bank, the breakers, the pebbles
and the leaves are all generated. Only the colours were sampled from a phone
video of the real place, so the two can be cut together.

The sea is worked out in metres and then seen through a camera standing on the
beach: crests slow down as the water shallows, break where the seabed is
lumpy so the white peels along the beach, leave foam that ages into a lace of
bubbles, and run up the stones and slide back. That way of building surf
(world space, shoaling, a break line that varies along the beach, foam with
an age, a ballistic swash) follows the plankton piece in
https://github.com/dang0321/code-art, studied as a reference; the code here
is written from scratch.

    pip install numpy          (and ffmpeg on your PATH)
    python night_beach.py      # writes night_beach.mp4, 1920x1080, 10 s
"""
import argparse
import math
import shutil
import subprocess
import sys

import numpy as np

# colours sampled from the video, 0..255
SKY_TOP, SKY_LOW = (8, 14, 22), (20, 25, 33)
CLOUD_DARK, CLOUD_LIT = (19, 22, 29), (58, 61, 69)
SEA_FAR, SEA_MID, SEA_NEAR = (17, 23, 28), (25, 32, 32), (40, 45, 39)
GLOW = (20, 34, 27)                       # light coming through a wave's face
FOAM = (190, 186, 172)
WET, PEBBLE_DARK, PEBBLE, PEBBLE_LIT = (44, 38, 30), (70, 57, 42), (128, 106, 80), (180, 158, 128)
LEAF_DARK, LEAF, LEAF_LIT = (9, 11, 8), (58, 54, 28), (150, 140, 62)
HORIZON, SHORE = 0.585, 0.835             # as fractions of the height
EYE, STAND = 2.2, 9.0                     # the camera: metres above the sea, and metres back from the waterline
PERIOD, GRAV = 8.0, 9.81                  # seconds between waves


def rgb(c):
    return np.array(c, np.float32) / 255


def smooth(a, b, x):
    x = np.clip((x - a) / (b - a), 0, 1)
    return x * x * (3 - 2 * x)


def noise(x, y, seed=0.0):
    """Smooth value noise in 0..1."""
    xi, yi = np.floor(x), np.floor(y)
    xf, yf = x - xi, y - yi

    def corner(i, j):
        return np.modf(np.abs(np.sin(i * 127.1 + j * 311.7 + seed * 74.7)) * 43758.5453)[0]

    u, v = xf * xf * (3 - 2 * xf), yf * yf * (3 - 2 * yf)
    top = corner(xi, yi) * (1 - u) + corner(xi + 1, yi) * u
    low = corner(xi, yi + 1) * (1 - u) + corner(xi + 1, yi + 1) * u
    return top * (1 - v) + low * v


def lace(x, y, age, blur):
    """Foam torn into a net of bubble walls: bright along the borders between scattered cells. Older foam
    keeps only its strongest strands; `blur` (0..1) flattens it where one dot covers many cells."""
    best = np.zeros_like(x)
    for size, sd in ((0.55, 1.0), (0.24, 2.0)):
        u, v = x / size, y / size
        ui, vi = np.floor(u), np.floor(v)
        f1, f2 = np.full(x.shape, 9.0), np.full(x.shape, 9.0)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                a, b = ui + di, vi + dj
                px = a + np.modf(np.abs(np.sin(a * 127.1 + b * 311.7 + sd)) * 43758.5453)[0]
                py = b + np.modf(np.abs(np.sin(a * 269.5 + b * 183.3 + sd)) * 43758.5453)[0]
                dist = np.hypot(px - u, py - v)
                f2 = np.where(dist < f1, f1, np.minimum(f2, dist))
                f1 = np.minimum(f1, dist)
        best = np.maximum(best, (1 - smooth(0, 0.22, f2 - f1)) * (1.0 if sd == 1.0 else 0.8))
    net = np.clip((best - 0.5 - 0.05 * np.minimum(age, 7)) / 0.16, 0, 1)
    return net + (0.1 - net) * blur


def fbm(x, y, octaves=4, seed=0.0):
    total, amp, norm = 0.0, 1.0, 0.0
    for o in range(octaves):
        total = total + amp * noise(x * 2 ** o, y * 2 ** o, seed + o * 3.1)
        norm += amp
        amp *= 0.5
    return total / norm


class Beach:
    def __init__(self, w, h, seed=3):
        self.w, self.h = w, h
        self.rng = np.random.default_rng(seed)
        self.Y, self.X = np.mgrid[0:h, 0:w].astype(np.float32)
        self.Y /= h                                            # 0 at the top, 1 at the bottom
        self.X /= h                                            # same scale, so shapes are not stretched
        self.aspect = w / h
        self._world()
        self._beach()
        self._leaves()
        self._cloud()

    # the cloud: one soft cumulus bank, built from overlapping puffs, thick in the middle and
    # trailing off to wisps at both ends, with a flat base
    def _cloud(self):
        rng, puffs = self.rng, []
        mid, half, base = 0.5 * self.aspect, 0.40 * self.aspect, 0.50
        for _ in range(110):
            u = rng.uniform(-1, 1)
            thick = 0.19 * (1 - u * u) ** 0.7 * (0.75 + 0.25 * math.sin(u * 7 + 1))
            puffs.append((mid + u * half, base - rng.uniform(0.05, 1) * thick, rng.uniform(0.025, 0.055) * (0.6 + 0.7 * (1 - abs(u))), rng.uniform(0, 6.28)))
        for _ in range(16):                                    # the big lobes along the top
            u = rng.uniform(-0.6, 0.6)
            thick = 0.19 * (1 - u * u) ** 0.7 * (0.75 + 0.25 * math.sin(u * 7 + 1))
            puffs.append((mid + u * half, base - thick * rng.uniform(0.85, 1.05), rng.uniform(0.045, 0.075), rng.uniform(0, 6.28)))
        self.puffs = np.array(puffs, np.float32)

    def _cloud_density(self, t):
        P = self.puffs
        dens = np.zeros_like(self.X)
        for x, y, r, ph in P:
            x = x + t * 0.003 + 0.004 * math.sin(t * 0.2 + ph)
            r = r * (1 + 0.05 * math.sin(t * 0.3 + ph))
            dens += np.exp(-((self.X - x) ** 2 + (self.Y - y) ** 2) / (r * r))
        return dens

    # where every dot below the horizon lands on the ground: metres along the beach (x) and metres out to
    # sea from the waterline (d, negative on the stones), and how many metres one dot covers there
    def _world(self):
        h, w = self.h, self.w
        self.r0 = int(HORIZON * h) + 1                         # first row below the horizon
        rows = (np.arange(self.r0, h) + 0.5)[:, None] - HORIZON * h
        cols = (np.arange(w) + 0.5)[None, :] - w / 2
        self.fh = (SHORE - HORIZON) * h * STAND                # focal length (in dots) times eye height
        self.far = self.fh / rows + 0 * cols                   # metres in front of the camera
        self.wx = cols * self.far / (self.fh / EYE)
        self.wd = self.far - STAND + 0.04 * self.wx            # the shore runs slightly across the view
        self.foot = self.far / rows                            # metres of ground under one dot
        self.blur = smooth(0.25, 1.2, self.foot)
        dg = np.linspace(0, 400, 8001)                         # seconds for a crest to reach the waterline from d
        slow = 1 / np.sqrt(GRAV * (0.15 + 0.05 * dg))          # it travels at the shallow-water speed
        self.dg, self.tt = dg, np.concatenate([[0.0], np.cumsum(0.5 * (slow[1:] + slow[:-1]) * np.diff(dg))])

    # the pebbles never move, so they are painted once, on the ground and in perspective
    def _beach(self):
        x, y = self.wx, self.far
        stones = noise(x * 7, y * 7, 5.0) * 0.7 + noise(x * 19, y * 19, 6.0) * 0.3
        stones = stones + (0.5 - stones) * self.blur * 0.6
        patches = fbm(x * 0.5, y * 0.5, 3, 9.0)
        col = rgb(PEBBLE_DARK) + (rgb(PEBBLE) - rgb(PEBBLE_DARK)) * (stones * 1.25)[..., None]
        col = col + (rgb(PEBBLE_LIT) - rgb(PEBBLE)) * smooth(0.62, 0.9, stones)[..., None]
        self.beach = col * (0.55 + 0.55 * patches)[..., None]

    # leaves: fronds hanging in from the top right, and a drooping mass on the left edge
    def _leaves(self):
        rng, pts = self.rng, []

        def frond(x, y, angle, length, droop, spread, shade):
            steps = int(length * 260)
            for i in range(steps):
                f = i / steps
                angle += droop / steps
                x, y = x + math.cos(angle) * length / steps, y + math.sin(angle) * length / steps
                for side in (-1, 1):                           # leaflets either side of the stem
                    for j in range(3):
                        d = spread * (1 - 0.6 * f) * (j + 1) / 3 * rng.uniform(0.6, 1.1)
                        a = angle + side * 1.15
                        pts.append((x + math.cos(a) * d, y + math.sin(a) * d, f, shade * rng.uniform(0.5, 1.0) * (0.6 + 0.4 * j / 2),
                                    rng.uniform(0, math.tau)))

        for _ in range(26):                                    # top right: branches reaching down and left
            x, y = rng.uniform(0.62, 1.02) * self.aspect, rng.uniform(-0.06, 0.02)
            frond(x, y, rng.uniform(1.7, 2.7), rng.uniform(0.08, 0.2), rng.uniform(-0.5, 0.9), rng.uniform(0.012, 0.022), rng.uniform(0.2, 1.0))
        for _ in range(10):                                    # right edge, lower down
            frond(self.aspect * rng.uniform(0.97, 1.03), rng.uniform(0.1, 0.55), rng.uniform(2.2, 3.4), rng.uniform(0.05, 0.13),
                  rng.uniform(-0.8, 0.4), rng.uniform(0.01, 0.018), rng.uniform(0.1, 0.8))
        for _ in range(34):                                    # left edge: long drooping sprays
            frond(rng.uniform(-0.04, 0.02) * self.aspect, rng.uniform(0.18, 0.62), rng.uniform(-0.2, 1.0), rng.uniform(0.07, 0.19),
                  rng.uniform(0.3, 1.3), rng.uniform(0.01, 0.02), rng.uniform(0.15, 1.0))
        self.leaf = np.array(pts, np.float32)                  # x, y, distance along the frond, shade, phase

    def _draw_leaves(self, img, t):
        L = self.leaf
        gust = 0.55 + 0.45 * math.sin(t * 0.7) * math.sin(t * 0.23 + 1)
        sway = L[:, 2] ** 1.5 * (0.010 * gust * np.sin(t * 1.6 + L[:, 4] * 0.3 + L[:, 0] * 4) + 0.003 * np.sin(t * 5 + L[:, 4]))
        px = np.rint((L[:, 0] + sway) * self.h).astype(int)
        py = np.rint((L[:, 1] + sway * 0.5) * self.h).astype(int)
        ok = (px >= 0) & (px < self.w) & (py >= 0) & (py < self.h)
        shade = L[:, 3] * (0.85 + 0.15 * np.sin(t * 2.3 + L[:, 4]))
        col = rgb(LEAF_DARK) + (rgb(LEAF) - rgb(LEAF_DARK)) * np.clip(shade * 1.6, 0, 1)[:, None] \
            + (rgb(LEAF_LIT) - rgb(LEAF)) * smooth(0.7, 1.0, shade)[:, None]
        order = np.argsort(shade[ok])                           # lit leaves are drawn over dark ones
        img[py[ok][order], px[ok][order]] = col[ok][order]

    def _sea(self, t):
        """Everything below the horizon: water, surf, the wash on the stones, the stones themselves."""
        x, d, foot, blur = self.wx, self.wd, self.foot, self.blur
        dots_per_m = (self.fh / EYE) / self.far                # how tall a metre stands on screen here
        foam, shade, glow, stand = (np.zeros_like(x) for _ in range(4))
        cover, wet, film = (np.zeros_like(x) for _ in range(3))
        first = int(math.floor((t - 14) / PERIOD))
        for k in range(first, first + 8):
            r = np.random.default_rng(1000 + k)
            lands = k * PERIOD + r.normal(0, 0.5)              # when this crest reaches the waterline
            size, way = r.uniform(0.8, 1.15), (1 if k % 2 else -1)
            skew = 0.09 * way * x + 0.6 * np.sin(x / 13 + 1.7 * k) + 0.25 * np.sin(x / 4.7 + 0.9 * k)
            togo = lands + skew - t                            # seconds until it lands, at each place along the beach
            if togo.min() > 38 or togo.max() < -9:
                continue
            afloat = togo > 0
            dk = np.interp(np.maximum(togo, 0), self.tt, self.dg)          # where the crest is now
            bar = np.maximum(6.0 * size + 5.0 * np.sin(x / 9 + 1.3 * k) + 2.0 * np.sin(x / 3.7 + 0.7 * k), 1.2)
            since = np.interp(bar, self.dg, self.tt) - togo    # seconds since it broke here (negative: not yet)
            broken = since > 0
            near = np.clip(1 - (dk - bar) / 14, 0, 1) ** 2     # how close it is to breaking
            tall = np.where(broken, 0.3 + 0.7 * np.exp(-np.maximum(since, 0) / 1.5), 0.25 + 0.75 * near) * size
            wide = np.where(broken, 0.6, 2.4 - 1.3 * near)
            seen = np.sqrt(wide ** 2 + (0.7 * foot) ** 2)      # no narrower than one dot can show
            s_ = d - dk                                        # behind the crest (+) or in front of it (-)
            hump = afloat * tall * wide / seen * np.exp(-(s_ / seen) ** 2)
            shade += hump * np.clip(-s_ / seen, -1, 1)         # the face towards us catches light, the back is dark
            glow = np.maximum(glow, hump * (0.35 + 0.65 * near) * ~broken + hump * 0.5 * broken)

            # the white: a tumbling roller at the crest, and behind it foam that thins into lace
            rise = smooth(0, 0.5, since) * afloat
            clump = 0.35 + 0.65 * smooth(0.2, 0.65, noise(x / 1.5 + 7.1 * k, 0.6 * np.maximum(since, 0) + x * 0, 3.0))
            thick = 0.5 + 0.7 * noise(x / 3.0 + 3.3 * k, x * 0 + 0.3 * k, 4.0)
            roller = rise * clump * np.clip((s_ + thick) / 0.3, 0, 1) * np.exp(-np.maximum(s_, 0) / (0.7 + thick)) \
                * (0.55 + 0.45 * np.exp(-np.maximum(since, 0) / 4))
            feather = ~broken * afloat * near ** 4 * np.exp(-(s_ / 0.45) ** 2) * 0.5
            age = np.interp(np.maximum(d, 0), self.dg, self.tt) - togo     # since the white water passed this spot
            behind = (s_ > 0) & (d < bar) & (age > 0) & (d > 0)
            trail = behind * np.maximum(0.55 * np.exp(-age / 0.7), 0.6 * lace(x, d + 0.3 * age, age, blur) * np.exp(-age / 2.5))
            foam = np.maximum(foam, np.maximum(roller + feather, trail))
            stand = np.maximum(stand, roller * tall * 0.28)     # how high the roller stands, in metres

            # the wash: thrown up the stones, it slows, stalls and slides back
            ta = -togo
            speed = 1.1 * math.sqrt(size) * (1 + 0.14 * np.sin(x / 3.2 + k) + 0.06 * np.sin(x / 1.1 + 2 * k))
            up, back = speed / 0.5, speed / 0.25               # seconds to the top, and until it is all the way back
            reach = np.clip(speed * ta - 0.25 * ta ** 2, 0, None) * (ta > 0) * (ta < back)
            run = -d                                           # how far up the beach this spot is
            under = (ta > 0) & (ta < back) & (run <= reach) & (run > -0.5)
            edge = np.exp(-((run - reach + 0.08) / 0.22) ** 2) * (run <= reach + 0.1) * (ta > 0) * (ta < back) \
                * np.where(ta < up, 0.8, 0.45 * np.exp(-(ta - up) / 1.0)) * (0.45 + 0.55 * lace(x, d, 0.5, blur))
            sheet = under * lace(x, d - 0.4 * ta, ta, blur) * np.exp(-ta / 3) * 0.8
            foam = np.maximum(foam, np.maximum(edge, sheet))
            cover = np.maximum(cover, under * np.clip((reach - run) / 0.5, 0.2, 1))
            top = speed ** 2 / 1.0                             # the highest the wash gets
            wet = np.maximum(wet, (run <= top) * (ta > 0) * np.exp(-np.maximum(ta - back, 0) / 9) * smooth(top, top - 0.5, run))

        # two lines of surf on the reef far out; at that distance only their height shows
        reef = np.zeros_like(x)
        rows = (np.arange(self.r0, self.h) + 0.5)[:, None] - HORIZON * self.h
        for out, sd in ((125.0, 11.0), (68.0, 13.0)):
            where = out + 3 * np.sin(x[-1:] / 40 + sd) + 1.5 * np.sin(t * 0.15 + sd)
            row = self.fh / (where + STAND) + 0.012 * self.h * (np.arange(self.w)[None, :] / self.w - 0.5) * (1 if sd > 12 else -0.6)
            pieces = smooth(0.47, 0.57, fbm(np.arange(self.w)[None, :] / self.w * 3.5 + sd, x[-1:] * 0 + t * 0.02, 3, sd))
            reef = np.maximum(reef, np.exp(-((rows - row) / 0.75) ** 2) * pieces * (0.4 + 0.3 * noise(np.arange(self.w)[None, :] / 4.0, x[-1:] * 0 + t * 1.2, sd + 1)))

        # a roller stands up off the water, so its white is carried upwards on screen by its height
        lifted = foam.copy()
        height = stand * dots_per_m
        for n in range(1, 9):
            lifted[:-n] = np.maximum(lifted[:-n], np.where(height[n:] >= n - 0.5, foam[n:], 0))
        foam = np.maximum(lifted, reef)

        # colour the water: darker far out, grey-green in the shallows, with faint chop
        water = rgb(SEA_NEAR) + (rgb(SEA_MID) - rgb(SEA_NEAR)) * smooth(2, 22, d)[..., None] \
            + (rgb(SEA_FAR) - rgb(SEA_MID)) * smooth(20, 90, d)[..., None]
        chop = (fbm(x / 2.5, d / 1.2 - 0.4 * t, 3, 7.0) - 0.5) * (1 - blur)
        water = water * np.clip(1 + 0.55 * shade + 0.25 * chop, 0.6, 1.6)[..., None] + rgb(GLOW) * np.clip(glow * 0.7, 0, 1.0)[..., None]

        # the stones, dark and glossy where the wash has been, and the thin sheet of water over them
        ground = self.beach * (1 - 0.6 * wet)[..., None] + rgb(WET) * (wet * 0.35)[..., None]
        ground = ground + (rgb(SEA_NEAR) * 1.1 - ground) * (cover * 0.7)[..., None]
        out = np.where((d > 0)[..., None], water, ground)
        return out + (rgb(FOAM) - out) * np.clip(foam, 0, 1)[..., None] * 0.92

    def frame(self, t):
        X, Y, h = self.X, self.Y, self.h
        img = np.zeros((h, self.w, 3), np.float32)

        # sky, with a little grain like the phone's
        g = smooth(0.0, HORIZON, Y)
        img[:] = rgb(SKY_TOP) + (rgb(SKY_LOW) - rgb(SKY_TOP)) * g[..., None]

        # the cloud: soft everywhere, a little brighter where nothing hangs above it
        dens = self._cloud_density(t) * (0.7 + 0.6 * fbm(X * 5 + t * 0.004, Y * 5, 3, 4.0))
        above = np.roll(dens, 7, axis=0)
        above[:7] = 0
        body = smooth(0.3, 1.9, dens) * (1 - smooth(0.50, 0.57, Y)) * 0.92
        lobes = np.clip((dens - above) / (dens + above + 0.4), -1, 1)       # bright where a puff stands clear of those above
        lit = np.clip(0.42 + 0.5 * lobes + 0.25 * smooth(3.0, 0.3, above) + 0.22 * (fbm(X * 8, Y * 8, 3, 5.0) - 0.5), 0, 1) \
            * (1 - 0.55 * smooth(0.40, 0.52, Y))                          # and the flat base is in shadow
        cloud = rgb(CLOUD_DARK) + (rgb(CLOUD_LIT) - rgb(CLOUD_DARK)) * lit[..., None]
        img = img + (cloud - img) * body[..., None]

        img[self.r0:] = self._sea(t)

        self._draw_leaves(img, t)
        img = img * (0.9 + 0.2 * self.rng.random((h, self.w, 1), np.float32)) \
            + 0.012 * (self.rng.random((h, self.w, 1), np.float32) - 0.3)         # a phone's grain in the dark
        return img


def dots(img, cell, yy, xx):
    """Each cell becomes a dot of its own colour; brighter cells get bigger dots."""
    lum = img.mean(2)
    radius = cell * (0.30 + 0.24 * np.clip(lum * 3.0, 0, 1) ** 0.5)
    big = np.repeat(np.repeat(np.clip(img * 1.45, 0, 1), cell, 0), cell, 1)
    r = np.repeat(np.repeat(radius, cell, 0), cell, 1)
    dist = np.hypot(yy, xx)
    inside = np.clip(r - dist + 0.5, 0, 1)[..., None]
    return big * (0.30 + 0.70 * inside)


def main():
    ap = argparse.ArgumentParser(description="A night beach drawn in code, as coloured dots")
    ap.add_argument("--out", default="night_beach.mp4")
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--size", default="1920x1080")
    ap.add_argument("--cell", type=int, default=6, help="size of one dot's cell in pixels")
    ap.add_argument("--still", type=float, metavar="SECOND", help="save one frame as a PNG instead")
    ap.add_argument("--seed", type=int, default=3)
    args = ap.parse_args()
    width, height = (int(v) for v in args.size.lower().split("x"))
    cell = args.cell
    w, h = width // cell, height // cell
    W, H = w * cell, h * cell
    scene = Beach(w, h, args.seed)
    yy, xx = np.mgrid[0:H, 0:W]
    yy, xx = (yy % cell) - (cell - 1) / 2, (xx % cell) - (cell - 1) / 2

    if args.still is not None:
        from PIL import Image
        Image.fromarray((dots(scene.frame(args.still), cell, yy, xx) * 255).astype(np.uint8)).save(args.out)
        return print("saved", args.out)
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is needed to write the video")
    ff = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H),
                           "-r", str(args.fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
                           "-movflags", "+faststart", args.out], stdin=subprocess.PIPE)
    total = int(args.seconds * args.fps)
    for n in range(total):
        ff.stdin.write((dots(scene.frame(n / args.fps), cell, yy, xx) * 255).astype(np.uint8).tobytes())
        if (n + 1) % args.fps == 0:
            print("\rrendering %d/%d s" % ((n + 1) // args.fps, args.seconds), end="", file=sys.stderr)
    ff.stdin.close()
    ff.wait()
    print("\nsaved", args.out, file=sys.stderr)


if __name__ == "__main__":
    main()
