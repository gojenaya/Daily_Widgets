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
CLOUD_DARK, CLOUD_LIT = (12, 15, 22), (66, 70, 80)
SEA_FAR, SEA_MID, SEA_NEAR = (14, 20, 26), (20, 28, 29), (34, 42, 34)
GLOW = (22, 58, 44)                       # light coming through a wave's face
FOAM = (215, 208, 190)
WET, PEBBLE_DARK, PEBBLE, PEBBLE_LIT = (44, 38, 30), (62, 50, 37), (118, 97, 72), (176, 152, 120)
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

        # the cloud bank: a billowing top edge, lit from above, its base lost in the dark
        drift = t * 0.006
        xc = X + drift
        puff = sum(np.sqrt(np.abs(np.sin(math.pi * (xc * f + 3 * noise(xc * f * 0.5, X * 0 + f, 2.0 + f))))) * a
                   for f, a in ((2.2, 0.5), (5.0, 0.3), (11.0, 0.2)))      # rounded domes with creases between them
        top = 0.42 - 0.10 * fbm(xc * 1.3, X * 0 + 3.0, 3, 1.0) - 0.15 * puff
        body = smooth(0.0, 0.02, Y - top) * (1 - smooth(0.50, 0.585, Y))
        billow = sum((1 - np.abs(2 * noise(xc * f, Y * f, 4.0 + f) - 1)) * a for f, a in ((4.0, 0.5), (9.0, 0.3), (20.0, 0.2)))
        depth = np.clip((Y - top) / 0.22, 0, 1)
        lit = np.clip((1 - depth) ** 1.2 * (0.05 + 1.5 * billow ** 2.2) + 0.35 * np.exp(-((Y - top) / 0.010) ** 2), 0, 1)
        cloud = rgb(CLOUD_DARK) + (rgb(CLOUD_LIT) - rgb(CLOUD_DARK)) * lit[..., None]
        img = img + (cloud - img) * body[..., None]

        # the sea: darker far out, green-grey near the shore, with moving ripples
        shore = SHORE + 0.010 * math.sin(t * 0.8) + 0.006 * (noise(X * 3 + t * 0.05, X * 0, 6.0) - 0.5) - 0.01 * (X / self.aspect - 0.5)
        sea = (Y >= HORIZON) & (Y < shore)
        d = np.clip((Y - HORIZON) / (SHORE - HORIZON), 0, 1)    # 0 at the horizon, 1 at the shore
        water = rgb(SEA_FAR) + (rgb(SEA_MID) - rgb(SEA_FAR)) * smooth(0, 0.5, d)[..., None] \
            + (rgb(SEA_NEAR) - rgb(SEA_MID)) * smooth(0.45, 1.0, d)[..., None]
        ripple = fbm(X * 22, d * 70 - t * 0.5, 3, 7.0)
        water = water * (0.78 + 0.45 * ripple)[..., None]

        # a thin line of surf on the far reef, always there
        far = np.exp(-((Y - (HORIZON + 0.028 + 0.004 * noise(X * 2, X * 0 + t * 0.1, 8.0))) * h / 0.8) ** 2)
        far = far * smooth(0.3, 0.6, fbm(X * 1.3 + 2, X * 0 + t * 0.06, 2, 11.0)) * (0.6 + 0.4 * noise(X * 40, X * 0 + t * 2, 12.0))
        water = water + (rgb(FOAM) - water) * (far * 0.75)[..., None]

        # breakers: each rolls from the reef to the beach, and breaks along more of its length as it comes in
        for i in range(3):
            p = (t / 12.0 + i / 3 + 0.13) % 1.0
            line = HORIZON + 0.05 + (SHORE - HORIZON - 0.06) * p ** 1.5 + 0.012 * (fbm(X * 2.4 + i * 9, X * 0 + t * 0.03, 3, 20.0 + i) - 0.5) \
                + 0.02 * (X / self.aspect - 0.5) * (1 if i % 2 else -1)
            dy = (Y - line) * h                                 # rows below (+) or above (-) the crest
            power = smooth(0.05, 0.3, p) * (1 - smooth(0.9, 1.0, p))
            where = smooth(0.56 - 0.08 * p, 0.63 - 0.08 * p, fbm(X * 1.1 + i * 5.3, X * 0 + t * 0.04, 3, 30.0 + i))
            face = np.exp(-((dy - (1.5 + 4 * p)) / (1.5 + 4 * p)) ** 2) * power * (0.15 + 0.85 * where)
            water = water + rgb(GLOW)[None, None] * (face * 0.55)[..., None]
            crest = np.exp(-(dy / (0.55 + 1.5 * p)) ** 2)
            froth = (dy < 0) * np.exp(dy / (1.0 + 4 * p)) * smooth(0.45, 0.8, noise(X * 55, Y * 110 - t * 0.8, 40.0 + i)) * 0.4
            foam = np.clip((crest + froth) * power * where, 0, 1)
            water = water + (rgb(FOAM) - water) * foam[..., None]

        # the wash running up the beach, and the wet stones it leaves
        edge = (Y - shore) * h
        wash = np.exp(-(edge / 1.1) ** 2) * (0.45 + 0.55 * noise(X * 30, X * 0 + t * 0.6, 50.0))
        swirl = (edge < 0) * np.exp(edge / 5.0) * smooth(0.5, 0.85, noise(X * 40 + t * 0.2, Y * 90, 51.0)) * 0.22
        water = water + (rgb(FOAM) - water) * np.clip(wash * 0.0 + swirl, 0, 1)[..., None]
        img = np.where(sea[..., None], water, img)

        land = Y >= shore
        wet = np.exp(-np.clip(edge, 0, None) / 4.5)
        ground = self.beach * (1 - 0.72 * wet)[..., None] + rgb(WET) * (wet * 0.5)[..., None]
        img = np.where(land[..., None], ground, img)
        img = img + (rgb(FOAM) - img) * np.clip(wash * 0.6, 0, 1)[..., None]

        self._draw_leaves(img, t)
        img *= 0.93 + 0.14 * self.rng.random((h, self.w, 1), np.float32)      # sensor grain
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
