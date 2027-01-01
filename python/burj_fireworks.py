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
import heapq
import math
import os
import random
import shutil
import sys
import time

RAMP = ".,:;+*x%#@"          # dim -> bright
ASPECT = 2.0                  # a terminal cell is ~2x taller than wide
GRAVITY = 5.5                 # rows / s^2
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


GOLD, WHITE, RED, GREEN = (1.0, 0.78, 0.32), (1.0, 1.0, 1.0), (1.0, 0.16, 0.12), (0.2, 1.0, 0.35)


class Show:
    """The show follows how the real one is staged: the tower itself is the
    launch pad (hundreds of firing positions up its height), the facade is an
    LED screen that carries the countdown, light beams sweep from the spire and
    the fountain plays at its foot."""

    def __init__(self, w, h, countdown=5, seed=None):
        self.w, self.h = w, h
        self.rng = random.Random(seed)
        self.t = 0.0
        self.countdown = countdown
        self.k = h / 50                       # scales speeds to the terminal size
        self.buf = [[0.0, 0.0, 0.0] for _ in range(w * h)]   # light left by sparks
        self.particles = []   # [x, y, vx, vy, life, max, (r,g,b), drag, grav]
        self.rockets = []     # [x, y, vy, colour]
        self.events = []      # (time, n, fn, args) heap: the firing script
        self.n = 0
        self.seq = 0
        self.next_seq = countdown
        self.next_shell = countdown + 1.0
        self.strobe_until = 0.0
        now = datetime.date.today()
        self.year = str(now.year + 1 if now.month >= 7 else now.year)
        self.banner = "H A P P Y   N E W   Y E A R   " + " ".join(self.year)
        self._build()

    # ── static scene ────────────────────────────────────────────────────────
    def _build(self):
        w, h = self.w, self.h
        rng = random.Random(2027)            # fixed seed: same skyline every run
        self.cx = cx = w // 2
        self.ground = ground = h - 3         # row of the ground line
        self.top, self.base = top, base = max(2, int(h * 0.15)), ground - 1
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
        self.fire_rows = list(range(base - 2, top, -1))       # firing positions, base -> tip

        self.skyline = {}
        c = 0
        while c < w:
            bw = rng.randint(2, 5)
            bh = 0 if abs(c + bw / 2 - cx) < 24 else rng.randint(1, max(2, h // 8))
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
                      for _ in range(w * h // 110)]

    # ── firing primitives ───────────────────────────────────────────────────
    def at(self, when, fn, *args):
        self.n += 1
        heapq.heappush(self.events, (when, self.n, fn, args))

    def comet(self, row, side, elev, speed, col, life=1.0, drag=1.6, grav=0.5, n=2):
        """A comet shot off the facade at `row`; elev is degrees above horizontal."""
        x = self.edges[row][0 if side < 0 else 1]
        a = math.radians(elev + self.rng.uniform(-3, 3))
        for _ in range(n):
            sp = speed * self.k * self.rng.uniform(0.82, 1.0)
            self.particles.append([x, row, side * math.cos(a) * sp * ASPECT, -math.sin(a) * sp,
                                   life, life, col, drag, grav])

    def burst(self, x, y, col, kind="sphere", size=1.0):
        rng = self.rng
        scale = self.k * size
        n = {"ring": 44, "willow": 60}.get(kind, 72)
        for i in range(n):
            a = i / n * math.tau + rng.uniform(-0.05, 0.05)
            sp = {"ring": rng.uniform(8, 9), "willow": rng.uniform(2, 7)}.get(kind, rng.uniform(3, 10)) * scale
            life = rng.uniform(1.8, 2.8) if kind == "willow" else rng.uniform(0.9, 1.7)
            self.particles.append([x, y, math.cos(a) * sp * ASPECT, math.sin(a) * sp, life, life,
                                   GOLD if kind == "willow" else col,
                                   1.1 if kind == "willow" else 1.7, 1.4 if kind == "willow" else 1.0])
        rad = int(7 * scale) + 2               # flash: a soft halo of dim dots
        for dy in range(-rad, rad + 1):
            for dx in range(-rad * 2, rad * 2 + 1):
                d = math.hypot(dx / ASPECT, dy) / rad
                if d < 1:
                    self._add(x + dx, y + dy, col[0], col[1], col[2], 0.25 * (1 - d) ** 2)

    def _add(self, x, y, r, g, b, k):
        xi, yi = int(x), int(y)
        if 0 <= xi < self.w and 0 <= yi < self.ground:
            cell = self.buf[yi * self.w + xi]
            cell[0] = min(1.6, cell[0] + r * k)
            cell[1] = min(1.6, cell[1] + g * k)
            cell[2] = min(1.6, cell[2] + b * k)

    # ── the sequences (each schedules its shots and returns its length) ─────
    def seq_chase(self, t0, col):
        """Comets race up both sides of the tower, base to tip."""
        rows = self.fire_rows
        for i, r in enumerate(rows):
            for side in (-1, 1):
                self.at(t0 + 1.4 * i / len(rows), self.comet, r, side, 20, 13, col)
        self.at(t0 + 1.45, self.burst, self.cx, self.top, col, "ring")
        return 2.3

    def seq_spiral(self, t0, col):
        """Shots alternate left and right as they climb, so they read as a helix."""
        rows = self.fire_rows
        for p in range(2):
            for i, r in enumerate(rows):
                side = 1 if ((i // 3) + p) % 2 else -1
                self.at(t0 + p * 1.3 + 1.2 * i / len(rows), self.comet, r, side, 35, 15, col)
        return 3.0

    def seq_tree(self, t0, col, volleys=3):
        """Every level fires a fan at once, reaching further lower down: the fir-tree shape."""
        span = self.base - self.top
        for v in range(volleys):
            for r in self.fire_rows[::2]:
                f = (r - self.top) / span
                for elev in (12, 38, 64):
                    for side in (-1, 1):
                        self.at(t0 + v * 0.6, self.comet, r, side, elev, 6 + 14 * f, col, 1.1)
        return volleys * 0.6 + 1.0

    def seq_waterfall(self, t0, col):
        """Gold rain pours off the setbacks while the whole facade strobes white."""
        def pour():
            for r in self.fire_rows[::3]:
                for side in (-1, 1):
                    x = self.edges[r][0 if side < 0 else 1]
                    life = self.rng.uniform(1.2, 2.0)
                    self.particles.append([x, r, side * self.rng.uniform(0.5, 4) * ASPECT, self.rng.uniform(-1, 1),
                                           life, life, col, 0.8, 1.5])
        for i in range(24):
            self.at(t0 + i * 0.09, pour)
        self.strobe_until = t0 + 2.8
        return 3.2

    def seq_crown(self, t0, col):
        """A peacock fan of mines from the spire, with shells breaking around it."""
        tip = self.top + 1
        for v in range(3):
            c = col if v % 2 == 0 else GOLD
            for i in range(9):
                elev = 12 + i * 9.5
                for side in (-1, 1):
                    self.at(t0 + v * 0.5, self.comet, tip, side, elev, 17, c, 1.3, 1.4, 0.7)
        for i in range(6):
            x = self.cx + self.rng.choice((-1, 1)) * self.rng.uniform(6, 22)
            y = self.top + self.rng.uniform(-self.top * 0.5, self.h * 0.12)
            self.at(t0 + 0.3 + i * 0.3, self.burst, x, y, self.rng.choice((col, GOLD, WHITE)),
                    self.rng.choice(("sphere", "ring", "willow")), 0.8)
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
              ("crown", GOLD), ("spiral", WHITE), ("chase", RED), ("crown", GREEN), ("finale", WHITE)]

    # ── simulation ──────────────────────────────────────────────────────────
    def step(self, dt):
        self.t += dt
        rng, w, h, t = self.rng, self.w, self.h, self.t
        for cell in self.buf:                 # fade old light: free trails
            cell[0] *= 0.74
            cell[1] *= 0.74
            cell[2] *= 0.74
        if t < self.countdown:
            return

        if t >= self.next_seq:                # cue the next sequence of the script
            name, col = self.SCRIPT[self.seq % len(self.SCRIPT)]
            self.next_seq = t + getattr(self, "seq_" + name)(t, col) + 0.25
            self.seq += 1
        while self.events and self.events[0][0] <= t:
            _, _, fn, args = heapq.heappop(self.events)
            fn(*args)

        # supporting shells from the rooftops around the tower
        self.next_shell -= dt
        if self.next_shell <= 0:
            x = self.cx + rng.choice((-1, 1)) * rng.uniform(min(24, w / 2 - 6), w / 2 - 3)
            dist = max(4, self.ground - 1 - rng.uniform(h * 0.45, h * 0.7))
            self.rockets.append([x, self.ground - 1, -math.sqrt(2 * 20 * dist), rng.choice((GOLD, WHITE, RED, GREEN))])
            self.next_shell = rng.uniform(0.8, 2.0)
        for k in self.rockets:
            k[2] += 20 * dt
            k[1] += k[2] * dt
            self._add(k[0], k[1], 1.0, 0.9, 0.6, 1.0)
            if k[2] >= -1.5:
                self.burst(k[0], k[1], k[3], rng.choice(("sphere", "ring")), 0.6)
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

    # ── the LED facade: countdown digits, then the year ─────────────────────
    def _led(self):
        t = self.t
        if t < self.countdown:
            text, pulse = str(math.ceil(self.countdown - t)), 1 - (t % 1.0) * 0.6
        elif t < self.countdown + 4:
            text, pulse = self.year, 0.7 + 0.3 * math.sin(t * 10)
        else:
            return {}, 0
        room = int((self.base - self.top) * 0.5) - 3          # rows wide enough for a digit
        sy = 2 if len(text) * 11 <= room else 1
        if len(text) * (5 * sy + 1) > room:
            return {}, 0
        cells = set()
        y0 = self.base - 3 - len(text) * (5 * sy + 1)
        for n, d in enumerate(text):
            for i, bit in enumerate(DIGITS[d]):
                if bit == "1":
                    for dy in range(sy):
                        for dx in (0, 1):
                            cells.add((self.cx - 3 + (i % 3) * 2 + dx, y0 + n * (5 * sy + 1) + (i // 3) * sy + dy))
        return cells, pulse

    # ── compose one frame: rows of (char, (r, g, b)) with 0..255 colours ─────
    def frame(self):
        w, h, t = self.w, self.h, self.t
        live = t >= self.countdown
        grid = [[(" ", (0, 0, 0))] * w for _ in range(h)]

        def put(x, y, ch, rgb):
            if 0 <= x < w and 0 <= y < h:
                grid[y][x] = (ch, tuple(min(255, int(v * 255)) for v in rgb))

        if live:                               # light beams sweeping from the spire
            for i in range(4):
                for side in (-1, 1):
                    elev = -30 + i * 22 + 14 * math.sin(t * 0.7 + i * 1.7 + side)
                    a = math.radians(elev)
                    ch = "-" if abs(elev) < 14 else ("/" if (elev > 0) == (side > 0) else "\\")
                    v = 0.16 + 0.08 * math.sin(t * 3 + i)
                    for s in range(2, w):
                        x = round(self.cx + side * math.cos(a) * s)
                        y = round(self.top + 2 - math.sin(a) * s / ASPECT)
                        if not (0 <= x < w and 0 <= y < self.ground - 1):
                            break
                        put(x, y, ch, (v * 0.6, v, v * 1.25))

        for x, y, phase, speed in self.stars:
            tw = 0.5 + 0.5 * math.sin(t * speed + phase)
            put(x, y, "+" if tw > 0.85 else ".", (0.3 + tw * 0.4, 0.35 + tw * 0.4, 0.5 + tw * 0.45))
        for (x, y), (ch, lit) in self.skyline.items():
            put(x, y, ch, (1.0, 0.84, 0.5) if lit else (0.3, 0.36, 0.6))
        for x in range(w):
            if grid[self.ground - 1][x][0] == " ":
                put(x, self.ground - 1, "_", (0.2, 0.25, 0.42))

        # the fountain at the foot of the tower
        for x in range(self.cx - 22, self.cx + 23, 2):
            if abs(x - self.cx) < 11:
                continue
            jet = (0.5 + 0.5 * math.sin(t * 2.2 + abs(x - self.cx) * 0.45)) * h * (0.13 if live else 0.06)
            for j in range(int(jet) + 1):
                put(x, self.ground - 1 - j, "'" if j == int(jet) else "|", (0.55, 0.75, 1.0) if j < jet - 1 else (0.9, 0.95, 1.0))

        led, pulse = self._led()
        strobe = t < self.strobe_until
        show_hue = 0.58 + t * 0.04
        for (x, y), (ch, f) in self.tower.items():
            if ch == "*":
                put(x, y, "*", (1, 0.3, 0.3) if math.sin(t * 4) > 0 else (0.45, 0.15, 0.15))
            elif (x, y) in led:
                put(x, y, "#", (pulse, pulse, pulse))
            elif strobe and self.rng.random() < 0.12:
                put(x, y, "*", WHITE)
            elif led:
                put(x, y, ch, hsv(0.62, 0.6, 0.3))              # facade dims behind the digits
            else:
                wave = 0.5 + 0.5 * math.sin(f * 9 - t * 2.6)     # LED wave up the facade
                put(x, y, ch, hsv(show_hue + f * 0.1, 0.55 - wave * 0.2, 0.55 + wave * 0.45))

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

        if live:
            start = (w - len(self.banner)) // 2
            for i, ch in enumerate(self.banner):
                if ch != " ":
                    glow = 0.5 + 0.5 * math.sin(t * 3 - i * 0.35)
                    put(start + i, h - 1, ch, hsv(0.115, 0.7 - glow * 0.5, 0.8 + glow * 0.2))
        return grid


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
    w, h = args.cols or 80, args.rows or 64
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
    ap.add_argument("--countdown", type=int, default=5, help="seconds of countdown before the show (0 to skip)")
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
