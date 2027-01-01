#!/usr/bin/env python3
"""ASCII New Year fireworks over the Burj Khalifa, in the terminal.

    python burj_fireworks.py                 # play (Ctrl+C to quit)
    python burj_fireworks.py --countdown 10  # longer countdown first
    python burj_fireworks.py --export out.gif --seconds 12   # needs: pip install pillow

Playing needs only the standard library and a terminal with 24-bit colour
(Windows Terminal, iTerm2, GNOME Terminal, VS Code...). A tall window with a
small font looks best.
"""
import argparse
import colorsys
import datetime
import math
import os
import random
import shutil
import sys
import time

RAMP = ".,:;+*x%#@"          # dim -> bright
ASPECT = 2.0                  # a terminal cell is ~2x taller than wide
GRAVITY = 5.5                 # rows / s^2
HUES = [0.12, 0.0, 0.92, 0.52, 0.6, 0.78, 0.33, 0.07]
LEFT_STEPS = [0.16, 0.27, 0.40, 0.54, 0.68, 0.82]    # setbacks differ per side,
RIGHT_STEPS = [0.20, 0.33, 0.47, 0.61, 0.75, 0.88]   # like the real tower
DIGITS = {  # 3x5 font for the countdown
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111",
    "3": "111001111001111", "4": "101101111001001", "5": "111100111001111",
    "6": "111100111101111", "7": "111001010010010", "8": "111101111101111",
    "9": "111101111001111",
}


def hsv(h, s=1.0, v=1.0):
    return colorsys.hsv_to_rgb(h % 1.0, s, v)


class Show:
    def __init__(self, w, h, countdown=3, seed=None):
        self.w, self.h = w, h
        self.rng = random.Random(seed)
        self.t = 0.0
        self.countdown = countdown
        self.buf = [[0.0, 0.0, 0.0] for _ in range(w * h)]   # light left by sparks
        self.particles = []   # [x, y, vx, vy, life, max, (r,g,b), drag, grav]
        self.rockets = []     # [x, y, vy, hue]
        self.next_shell = 0.3
        self.next_cascade = 2.5
        self.cascade = None   # [start, hue, last_row, done]
        now = datetime.date.today()
        year = now.year + 1 if now.month >= 7 else now.year
        self.banner = "H A P P Y   N E W   Y E A R   " + " ".join(str(year))
        self._build()

    # ── static scene ────────────────────────────────────────────────────────
    def _build(self):
        w, h = self.w, self.h
        rng = random.Random(2027)            # fixed seed: same skyline every run
        self.cx = cx = w // 2
        self.ground = ground = h - 3         # row of the ground line
        self.top, self.base = top, base = 1, ground - 1
        span = base - top

        self.tower, self.edges = {}, {}
        prev_l = prev_r = 0
        for r in range(top, base + 1):
            f = (r - top) / span
            L = sum(f >= s for s in LEFT_STEPS)
            R = sum(f >= s for s in RIGHT_STEPS)
            if r == base:
                L, R = L + 4, R + 4
            elif r == base - 1:
                L, R = L + 2, R + 2
            self.edges[r] = (cx - L, cx + R)
            if L == 0 and R == 0:
                self.tower[(cx, r)] = ("*" if r == top else "|", f)
            else:
                for c in range(cx - L, cx + R + 1):
                    if c == cx - L:
                        ch = "/" if L > prev_l else "|"
                    elif c == cx + R:
                        ch = "\\" if R > prev_r else "|"
                    elif r == base or (base - r) % 5 == 0:
                        ch = "="
                    else:
                        ch = "|" if (c - cx) % 2 == 0 else ":"
                    self.tower[(c, r)] = (ch, f)
            prev_l, prev_r = L, R

        self.skyline = {}
        c = 0
        while c < w:
            bw = rng.randint(2, 5)
            bh = 0 if abs(c + bw / 2 - cx) < 14 else rng.randint(1, max(2, h // 7))
            for x in range(c, min(w, c + bw)):
                for y in range(bh):
                    edge, roof = x in (c, c + bw - 1), y == bh - 1
                    lit = not edge and not roof and rng.random() < 0.45
                    ch = "_" if roof else "|" if edge else ":" if lit else " "
                    if ch != " ":
                        self.skyline[(x, ground - 1 - y)] = (ch, lit)
            c += bw + (rng.random() < 0.3)

        self.stars = [(rng.randrange(w), rng.randrange(max(1, int(h * 0.6))),
                       rng.random() * 6.28, 0.6 + rng.random() * 2)
                      for _ in range(w * h // 90)]

    # ── spawners ────────────────────────────────────────────────────────────
    def burst(self, x, y, hue, kind=None):
        rng = self.rng
        kind = kind or rng.choice(["sphere", "sphere", "ring", "willow", "duo"])
        scale = min(1.0, self.h / 45)         # smaller bursts in small terminals
        n = {"ring": 44, "willow": 60}.get(kind, 72)
        hue2 = rng.choice(HUES)
        for i in range(n):
            a = i / n * math.tau + rng.uniform(-0.05, 0.05)
            sp = {"ring": rng.uniform(8, 9), "willow": rng.uniform(2, 7)}.get(kind, rng.uniform(3, 10)) * scale
            life = rng.uniform(1.8, 2.8) if kind == "willow" else rng.uniform(0.9, 1.7)
            col = hsv(0.115, 0.75) if kind == "willow" else hsv(hue2 if kind == "duo" and i % 2 else hue, 0.85)
            self.particles.append([x, y, math.cos(a) * sp * ASPECT, math.sin(a) * sp, life, life, col,
                                   1.1 if kind == "willow" else 1.7, 1.4 if kind == "willow" else 1.0])
        # flash: a soft halo of dim dots around the burst
        rad = int(7 * scale) + 2
        fr, fg, fb = hsv(hue, 0.6)
        for dy in range(-rad, rad + 1):
            for dx in range(-rad * 2, rad * 2 + 1):
                d = math.hypot(dx / ASPECT, dy) / rad
                if d < 1:
                    self._add(x + dx, y + dy, fr, fg, fb, 0.28 * (1 - d) ** 2)

    def launch(self, x, target_row, hue=None):
        dist = max(4, self.ground - 1 - target_row)
        self.rockets.append([x, self.ground - 1, -math.sqrt(2 * 20 * dist),
                             self.rng.choice(HUES) if hue is None else hue])

    def _add(self, x, y, r, g, b, k):
        xi, yi = int(x), int(y)
        if 0 <= xi < self.w and 0 <= yi < self.ground:
            cell = self.buf[yi * self.w + xi]
            cell[0] = min(1.6, cell[0] + r * k)
            cell[1] = min(1.6, cell[1] + g * k)
            cell[2] = min(1.6, cell[2] + b * k)

    # ── simulation ──────────────────────────────────────────────────────────
    def step(self, dt):
        self.t += dt
        rng, w, h = self.rng, self.w, self.h
        for cell in self.buf:                 # fade old light: free trails
            cell[0] *= 0.74
            cell[1] *= 0.74
            cell[2] *= 0.74
        if self.t < self.countdown:
            return

        self.next_shell -= dt
        if self.next_shell <= 0:
            side = rng.choice((-1, 1))
            self.launch(self.cx + side * rng.uniform(9, w / 2 - 3), rng.uniform(h * 0.08, h * 0.5))
            self.next_shell = rng.uniform(0.25, 0.9)

        # cascade: sparks fire off the facade from base to tip, then the crown bursts
        self.next_cascade -= dt
        if self.next_cascade <= 0 and not self.cascade:
            self.cascade = [self.t, rng.choice(HUES), self.base + 1, False]
            self.next_cascade = rng.uniform(5, 8)
        if self.cascade:
            start, hue, last_row, done = self.cascade
            prog = (self.t - start) / 1.3
            row = max(self.top, round(self.base - prog * (self.base - self.top)))
            for r in range(last_row - 1, row - 1, -1):
                left, right = self.edges[r]
                for d, ex in ((-1, left), (1, right)):
                    for _ in range(2):
                        life = rng.uniform(0.5, 1.1)
                        col = hsv(0.13, 0.5) if rng.random() < 0.3 else hsv(hue, 0.8)
                        self.particles.append([ex, r, d * rng.uniform(4, 13) * ASPECT, rng.uniform(-5, -0.5),
                                               life, life, col, 2.4, 0.8])
            self.cascade[2] = min(last_row, row)
            if prog >= 1 and not done:
                self.cascade[3] = True
                self.burst(self.cx, self.top + 1, hue, "ring")
                self.burst(self.cx, self.top + 1, 0.115, "willow")
            if prog >= 1.4:
                self.cascade = None

        for k in self.rockets:
            k[2] += 20 * dt
            k[1] += k[2] * dt
            self._add(k[0], k[1], 1.0, 0.9, 0.6, 1.0)
            if k[2] >= -1.5:
                self.burst(k[0], k[1], k[3])
        self.rockets = [k for k in self.rockets if k[2] < -1.5]

        for p in self.particles:
            damp = math.exp(-p[7] * dt)
            p[2] *= damp
            p[3] = p[3] * damp + GRAVITY * p[8] * dt
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            p[4] -= dt
            r, g, b = p[6]
            self._add(p[0], p[1], r, g, b, 0.9 * (p[4] / p[5]) ** 0.6 if p[4] > 0 else 0)
        self.particles = [p for p in self.particles if p[4] > 0 and p[1] < self.ground]

    # ── compose one frame: rows of (char, (r, g, b)) with 0..255 colours ─────
    def frame(self):
        w, h, t = self.w, self.h, self.t
        grid = [[(" ", (0, 0, 0))] * w for _ in range(h)]

        def put(x, y, ch, rgb):
            if 0 <= x < w and 0 <= y < h:
                grid[y][x] = (ch, tuple(min(255, int(v * 255)) for v in rgb))

        for x, y, phase, speed in self.stars:
            tw = 0.5 + 0.5 * math.sin(t * speed + phase)
            put(x, y, "+" if tw > 0.85 else ".", (0.3 + tw * 0.4, 0.35 + tw * 0.4, 0.5 + tw * 0.45))
        for (x, y), (ch, lit) in self.skyline.items():
            put(x, y, ch, (1.0, 0.84, 0.5) if lit else (0.3, 0.36, 0.6))
        for x in range(w):
            if grid[self.ground - 1][x][0] == " ":
                put(x, self.ground - 1, "_", (0.2, 0.25, 0.42))

        show_hue = 0.58 + t * 0.04
        front = None
        if self.cascade:
            front = self.base - (t - self.cascade[0]) * (self.base - self.top) / 1.3
        for (x, y), (ch, f) in self.tower.items():
            if ch == "*":
                put(x, y, "*", (1, 0.3, 0.3) if math.sin(t * 4) > 0 else (0.45, 0.15, 0.15))
                continue
            wave = 0.5 + 0.5 * math.sin(f * 9 - t * 2.6)         # LED wave up the facade
            sat, val = 0.55 - wave * 0.2, 0.55 + wave * 0.45
            if front is not None and abs(y - front) < 4:          # bright band during a cascade
                sat, val = 0.1, 1.0
            put(x, y, ch, hsv(show_hue + f * 0.1, sat, val))

        # light from sparks on top of everything above the ground
        for y in range(self.ground):
            row, off = grid[y], y * w
            for x in range(w):
                r, g, b = self.buf[off + x]
                lum = max(r, g, b)
                if lum < 0.05:
                    continue
                if (x, y) in self.tower and lum < 0.55:           # facade lit by nearby sparks
                    ch, (tr, tg, tb) = row[x]
                    row[x] = (ch, (min(255, int(tr + r * 160)), min(255, int(tg + g * 160)), min(255, int(tb + b * 160))))
                else:
                    ch = RAMP[min(len(RAMP) - 1, int(lum * len(RAMP)))]
                    k = 255 * (0.45 + 0.55 * min(1, lum)) / max(lum, 1e-6) if lum < 1 else 255
                    row[x] = (ch, (min(255, int(r * k)), min(255, int(g * k)), min(255, int(b * k))))

        if t < self.countdown:
            self._draw_countdown(put)
        else:
            start = (w - len(self.banner)) // 2
            for i, ch in enumerate(self.banner):
                if ch != " ":
                    glow = 0.5 + 0.5 * math.sin(t * 3 - i * 0.35)
                    put(start + i, h - 1, ch, hsv(show_hue + i * 0.015, 0.75 - glow * 0.35, 0.8 + glow * 0.2))
        return grid

    def _draw_countdown(self, put):
        left = self.countdown - self.t
        text = str(math.ceil(left))
        pulse = left - math.floor(left)                           # 1 -> 0 within each second
        width = len(text) * 8 - 2
        x0, y0 = self.w // 4 - width // 2, max(1, self.h // 4)   # left of the tower
        col = hsv(0.12, 0.6 * (1 - pulse), 0.35 + 0.65 * pulse)
        for n, d in enumerate(text):
            for i, bit in enumerate(DIGITS[d]):
                if bit == "1":
                    for dx in (0, 1):
                        put(x0 + n * 8 + (i % 3) * 2 + dx, y0 + i // 3, "#" if pulse > 0.4 else "+", col)


# ── terminal playback ───────────────────────────────────────────────────────
def to_ansi(grid, color=True):
    out, last = [], None
    for row in grid:
        for ch, rgb in row:
            if color and ch != " ":
                q = (rgb[0] & 0xF8, rgb[1] & 0xF8, rgb[2] & 0xF8)
                if q != last:
                    out.append("\x1b[38;2;%d;%d;%dm" % q)
                    last = q
            out.append(ch)
        out.append("\x1b[K\n")
    return "".join(out[:-1]) + "\x1b[K"


def play(args):
    if os.name == "nt":
        os.system("")                          # turns on ANSI escapes on Windows
    size = shutil.get_terminal_size((90, 45))
    w, h = args.cols or size.columns, args.rows or size.lines - 1
    show = Show(max(40, w), max(20, h), args.countdown, args.seed)
    dt = 1.0 / args.fps
    sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")   # alt screen, hide cursor
    try:
        nxt = time.perf_counter()
        while args.seconds is None or show.t < args.seconds:
            show.step(dt)
            sys.stdout.write("\x1b[H" + to_ansi(show.frame(), not args.no_color))
            sys.stdout.flush()
            nxt += dt
            time.sleep(max(0, nxt - time.perf_counter()))
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()


# ── export to GIF (for sharing) ─────────────────────────────────────────────
def export(args):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        sys.exit("Export needs Pillow:  pip install pillow")
    font = None
    for path in filter(None, [args.font, "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
                              "C:/Windows/Fonts/consolab.ttf", "/System/Library/Fonts/Menlo.ttc"]):
        try:
            font = ImageFont.truetype(path, args.font_size)
            break
        except OSError:
            continue
    if font is None:
        sys.exit("No monospace font found; pass one with --font path/to/font.ttf")
    cw = round(font.getlength("M"))
    ch = round(args.font_size * 1.2)
    w, h = args.cols or 90, args.rows or 80
    show = Show(w, h, args.countdown, args.seed)
    fps = min(args.fps, 20)
    frames = []
    total = int((args.seconds or 12) * fps)
    for n in range(total):
        show.step(1.0 / fps)
        img = Image.new("RGB", (w * cw, h * ch), (5, 6, 15))
        draw = ImageDraw.Draw(img)
        for y, row in enumerate(show.frame()):
            for x, (c, rgb) in enumerate(row):
                if c != " ":
                    draw.text((x * cw, y * ch), c, fill=rgb, font=font)
        frames.append(img.quantize(64, dither=Image.Dither.NONE))
        print("\rrendering %d/%d" % (n + 1, total), end="", file=sys.stderr)
    frames[0].save(args.export, save_all=True, append_images=frames[1:], duration=round(1000 / fps), loop=0, optimize=True)
    print("\nsaved", args.export, file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description="ASCII New Year fireworks over the Burj Khalifa")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--cols", type=int, help="width in characters (default: terminal width)")
    ap.add_argument("--rows", type=int, help="height in characters (default: terminal height)")
    ap.add_argument("--countdown", type=int, default=3, help="seconds of countdown before the show (0 to skip)")
    ap.add_argument("--seconds", type=float, help="stop after this many seconds (default: run until Ctrl+C)")
    ap.add_argument("--seed", type=int, help="make the show repeatable")
    ap.add_argument("--no-color", action="store_true")
    ap.add_argument("--export", metavar="FILE.gif", help="render to a GIF instead of playing (needs Pillow)")
    ap.add_argument("--font", help="monospace .ttf to use for --export")
    ap.add_argument("--font-size", type=int, default=14)
    args = ap.parse_args()
    export(args) if args.export else play(args)


if __name__ == "__main__":
    main()
