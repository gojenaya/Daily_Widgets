#!/usr/bin/env python3
"""A night beach drawn in code, as a grid of coloured dots.

Nothing here is traced from footage: the cloud bank, the breakers, the pebbles
and the leaves are all generated. Only the colours were sampled from a phone
video of the real place, so the two can be cut together.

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

    # the pebbles never move, so they are painted once
    def _beach(self):
        X, Y = self.X, self.Y
        stones = noise(X * 95, Y * 150, 5.0)                   # one value per pebble, flattened by perspective
        patches = fbm(X * 6, Y * 14, 3, 9.0)
        lit = 0.35 + 0.65 * patches
        col = rgb(PEBBLE_DARK) + (rgb(PEBBLE) - rgb(PEBBLE_DARK)) * (stones * 1.1)[..., None]
        col = col + (rgb(PEBBLE_LIT) - rgb(PEBBLE)) * (smooth(0.72, 0.95, stones))[..., None]
        self.beach = col * lit[..., None]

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

        # the sea: smooth and dark, grey-green towards the beach, with slow bands of swell
        xs = X / self.aspect                                   # 0 at the left edge, 1 at the right
        rush = max(0.0, math.sin(math.tau * (t / 9.0 + 0.55))) # the wash running up the beach, once per wave
        shore_line = SHORE + 0.030 * (xs - 0.5) + 0.004 * (noise(xs * 5, xs * 0 + t * 0.05, 6.0) - 0.5)
        shore = shore_line + 0.014 * (1 - rush)
        sea = (Y >= HORIZON) & (Y < shore)
        d = np.clip((Y - HORIZON) / (SHORE - HORIZON), 0, 1)    # 0 at the horizon, 1 at the shore
        water = rgb(SEA_FAR) + (rgb(SEA_MID) - rgb(SEA_FAR)) * smooth(0, 0.5, d)[..., None] \
            + (rgb(SEA_NEAR) - rgb(SEA_MID)) * smooth(0.45, 1.0, d)[..., None]
        swell = np.sin(d ** 1.4 * 34 - t * 0.9 + 3 * fbm(xs * 2.5, d * 3, 2, 7.0))
        water = water * (0.96 + 0.04 * swell + 0.08 * (fbm(xs * 5, d * 14 - t * 0.2, 3, 8.0) - 0.5))[..., None]

        # two thin lines of surf far out on the reef: long, broken into pieces, barely moving
        for off, sd in ((0.022, 11.0), (0.047, 13.0)):
            y0 = HORIZON + off + 0.012 * (xs - 0.5) + 0.002 * np.sin(xs * 9 + t * 0.4 + sd)
            pieces = smooth(0.47, 0.56, fbm(xs * 4.0 + sd, xs * 0 + t * 0.025, 2, sd))
            line = np.exp(-((Y - y0) * h / 0.75) ** 2) * pieces * (0.3 + 0.3 * noise(xs * 70, xs * 0 + t * 1.2, sd + 1))
            water = water + (rgb(FOAM) - water) * line[..., None]

        # breakers: a green hump rises, breaks at one point, and the white peels sideways along it as it comes in
        for i in range(2):
            clock = t + i * 4.5 + 2.0
            age, cycle = clock % 9.0, int(clock // 9.0)
            r = np.random.default_rng(cycle * 7 + i)
            x0, way = r.uniform(0.3, 0.7), r.choice((-1, 1))
            tilt = 0.028 * way * (xs - 0.5)
            crest = HORIZON + 0.085 + 0.0175 * age + tilt + 0.006 * (fbm(xs * 3 + cycle + i * 7.0, xs * 0 + t * 0.03, 2, 20.0) - 0.5)
            dy = (Y - crest) * h                                # rows below (+) or above (-) the crest
            life = smooth(0.0, 1.5, age) * (1 - smooth(7.5, 9.0, age))
            hump = np.exp(-((dy - 2.5) / 3.0) ** 2) * life * (0.15 + 0.85 * np.exp(-((xs - x0) / 0.28) ** 2))
            water = water + rgb(GLOW) * hump[..., None]
            water = water * (1 - 0.10 * life * np.exp(-((dy + 4.5) / 3.0) ** 2))[..., None]   # the trough behind it
            run = max(0.0, age - 1.5)                            # the break spreads both ways, faster one way
            left, right = x0 - run * (0.10 if way > 0 else 0.03), x0 + run * (0.03 if way > 0 else 0.10)
            broken = smooth(left - 0.03, left + 0.03, xs) * (1 - smooth(right - 0.03, right + 0.03, xs))
            front = np.minimum(np.abs(xs - left), np.abs(xs - right))     # distance to the nearer peeling end
            lip = (0.2 + 1.7 * noise(xs * 75 + cycle, xs * 0 + t * 1.8, 30.0 + i)) * (1 + 0.8 * np.exp(-front / 0.05))
            white = smooth(-1.1, -0.2, dy) * (1 - smooth(lip, lip + 1.1, dy)) * (0.4 + 0.45 * np.exp(-front / 0.15))
            lace = (dy < 0) * np.exp(dy / 5.0) * smooth(0.55, 0.85, noise(xs * 60, Y * 130 + t * 0.25, 40.0 + i)) * 0.16
            water = water + (rgb(FOAM) - water) * np.clip((white + lace) * broken * life, 0, 1)[..., None]

        # the shore break: a ragged line of foam riding the wash up the pebbles, and lace left in the shallows
        edge = (Y - shore) * h
        wash = smooth(-1.6, -0.3, edge) * (1 - smooth(0.0, 0.9, edge)) * (0.25 + 0.75 * rush) \
            * smooth(0.25, 0.7, noise(xs * 45, xs * 0 + t * 0.5, 50.0))
        swirl = (edge < 0) * np.exp(edge / 6.0) * smooth(0.55, 0.85, noise(xs * 55 + t * 0.1, Y * 120, 51.0)) * 0.16
        water = water + (rgb(FOAM) - water) * np.clip(swirl, 0, 1)[..., None]
        img = np.where(sea[..., None], water, img)

        land = Y >= shore
        wet = np.exp(-np.clip((Y - shore_line) * h, 0, None) / 4.0)
        ground = self.beach * (1 - 0.72 * wet)[..., None] + rgb(WET) * (wet * 0.5)[..., None]
        img = np.where(land[..., None], ground, img)
        img = img + (rgb(FOAM) - img) * np.clip(wash * 0.75, 0, 1)[..., None]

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
