import { useEffect, useRef } from "react";

// ── Grid + simulation settings ─────────────────────────────────────────────
const COLS = 72; // characters across; rows are derived from the card height
const CELL_RATIO = 1.9; // a character cell is ~1.9x taller than it is wide
const FPS = 30; // throttled on purpose, it keeps the chunky ASCII feel
const GRAVITY = 5.5; // rows / s²
const MAX_PARTICLES = 1400;
const HUES = [45, 0, 330, 190, 210, 280, 120, 25];
const SPARK_CHARS = ["@", "#", "*", "+", "'", "."];
const BANNER = "H A P P Y   N E W   Y E A R";

const rand = (min, max) => min + Math.random() * (max - min);
const pick = (list) => list[Math.floor(Math.random() * list.length)];

// Small seeded RNG so the skyline and stars stay put across resizes.
const seeded = (seed) => () => {
  seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};

// Setbacks on each side happen at different heights, like the real tower.
const LEFT_STEPS = [0.16, 0.27, 0.4, 0.54, 0.68, 0.82];
const RIGHT_STEPS = [0.2, 0.33, 0.47, 0.61, 0.75, 0.88];
const stepsPassed = (steps, t) => steps.filter((s) => t >= s).length;

function buildScene(rows) {
  const rng = seeded(2027);
  const cx = Math.floor(COLS / 2);
  const groundRow = rows - 3;
  const top = 2;
  const base = groundRow - 1;
  const height = base - top;

  // Tower
  const tower = [];
  const edges = []; // per-row left/right edge, used to fire sparks off the facade
  let prevL = 0;
  let prevR = 0;
  for (let r = top; r <= base; r++) {
    const t = (r - top) / height;
    let L = stepsPassed(LEFT_STEPS, t);
    let R = stepsPassed(RIGHT_STEPS, t);
    if (r === base) {
      L += 4;
      R += 4;
    } else if (r === base - 1) {
      L += 2;
      R += 2;
    }
    edges.push({ r, left: cx - L, right: cx + R });
    if (L === 0 && R === 0) {
      tower.push({ c: cx, r, t, ch: r === top ? "*" : "|", tip: r === top });
    } else {
      for (let c = cx - L; c <= cx + R; c++) {
        let ch;
        if (c === cx - L) ch = L > prevL ? "/" : "|";
        else if (c === cx + R) ch = R > prevR ? "\\" : "|";
        else if (r === base) ch = "=";
        else if ((base - r) % 5 === 0) ch = "=";
        else ch = (c - cx) % 2 === 0 ? "|" : ":";
        tower.push({ c, r, t, ch });
      }
    }
    prevL = L;
    prevR = R;
  }

  // Low skyline either side of the tower
  const skyline = [];
  let c = 0;
  while (c < COLS) {
    const w = 2 + Math.floor(rng() * 4);
    const nearTower = Math.abs(c + w / 2 - cx) < 14;
    const h = nearTower ? 0 : 1 + Math.floor(rng() * 6);
    for (let x = c; x < Math.min(COLS, c + w); x++) {
      for (let y = 0; y < h; y++) {
        const r = groundRow - 1 - y;
        const edge = x === c || x === c + w - 1;
        const roof = y === h - 1;
        const lit = !edge && !roof && rng() < 0.45;
        skyline.push({
          c: x,
          r,
          ch: roof ? "_" : edge ? "|" : lit ? ":" : " ",
          lit,
        });
      }
    }
    c += w + (rng() < 0.3 ? 1 : 0);
  }

  // Stars
  const stars = [];
  for (let i = 0; i < 46; i++) {
    stars.push({
      c: Math.floor(rng() * COLS),
      r: Math.floor(rng() * (rows * 0.6)),
      phase: rng() * Math.PI * 2,
      speed: 0.6 + rng() * 2,
    });
  }

  return { rows, cx, groundRow, top, base, tower, edges, skyline, stars };
}

const BurjBlast = () => {
  const wrapRef = useRef(null);
  const canvasRef = useRef(null);

  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    const ctx = canvas.getContext("2d");

    let cw = 10; // cell width in CSS px
    let chh = 19; // cell height in CSS px
    let scene = buildScene(40);
    let particles = [];
    let rockets = [];
    let flashes = [];
    let time = 0;
    let nextShell = 0.4;
    let nextCascade = 2.5;
    let cascade = null; // { start, hue }
    let showHue = 45;

    const now = new Date();
    const year = now.getMonth() >= 6 ? now.getFullYear() + 1 : now.getFullYear();
    const banner = `${BANNER}   ${String(year).split("").join(" ")}`;

    const resize = () => {
      const { width, height } = wrap.getBoundingClientRect();
      if (!width || !height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      cw = width / COLS;
      chh = cw * CELL_RATIO;
      const rows = Math.max(24, Math.floor(height / chh));
      if (rows !== scene.rows) scene = buildScene(rows);
    };

    // ── Spawners ────────────────────────────────────────────────────────────
    const addParticle = (p) => {
      if (particles.length < MAX_PARTICLES) particles.push(p);
    };

    const burst = (x, y, hue, kind = pick(["sphere", "sphere", "ring", "willow", "duo"])) => {
      flashes.push({ x, y, hue, life: 1 });
      const count = kind === "ring" ? 40 : kind === "willow" ? 56 : 64;
      const hue2 = pick(HUES);
      for (let i = 0; i < count; i++) {
        const angle = (i / count) * Math.PI * 2 + rand(-0.05, 0.05);
        let speed = rand(3, 10);
        if (kind === "ring") speed = rand(8, 9);
        if (kind === "willow") speed = rand(2, 7);
        const life = kind === "willow" ? rand(1.8, 2.8) : rand(0.9, 1.7);
        addParticle({
          x,
          y,
          // x velocity is stretched so bursts come out round, not oval
          vx: Math.cos(angle) * speed * CELL_RATIO,
          vy: Math.sin(angle) * speed,
          life,
          max: life,
          hue: kind === "willow" ? 42 : kind === "duo" && i % 2 ? hue2 : hue,
          drag: kind === "willow" ? 1.1 : 1.7,
          grav: kind === "willow" ? 1.4 : 1,
        });
      }
    };

    const launch = (x, targetY, hue = pick(HUES)) => {
      const startY = scene.groundRow - 1;
      const dist = Math.max(4, startY - targetY);
      rockets.push({ x, y: startY, vy: -Math.sqrt(2 * 20 * dist), hue });
    };

    const facadeSparks = (row, hue) => {
      const edge = scene.edges[row - scene.top];
      if (!edge) return;
      for (const dir of [-1, 1]) {
        for (let i = 0; i < 2; i++) {
          const life = rand(0.5, 1.1);
          addParticle({
            x: dir < 0 ? edge.left : edge.right,
            y: row,
            vx: dir * rand(4, 13) * CELL_RATIO,
            vy: rand(-5, -0.5),
            life,
            max: life,
            hue: Math.random() < 0.3 ? 50 : hue,
            drag: 2.4,
            grav: 0.8,
          });
        }
      }
    };

    // ── Drawing ─────────────────────────────────────────────────────────────
    const put = (ch, c, r, color) => {
      ctx.fillStyle = color;
      ctx.fillText(ch, (c + 0.5) * cw, (r + 0.5) * chh);
    };

    const drawStatic = () => {
      const { stars, skyline, tower, groundRow, rows, top, base } = scene;

      for (const s of stars) {
        const tw = 0.5 + 0.5 * Math.sin(time * s.speed + s.phase);
        put(tw > 0.85 ? "+" : ".", s.c, s.r, `rgba(200,215,255,${0.15 + tw * 0.5})`);
      }

      for (const b of skyline) {
        if (b.ch === " ") continue;
        put(b.ch, b.c, b.r, b.lit ? "rgba(255,214,140,0.75)" : "rgba(110,130,190,0.7)");
      }
      for (let c = 0; c < COLS; c++) put("_", c, groundRow - 1, "rgba(110,130,190,0.35)");

      // Tower, with an LED wave travelling up the facade
      const span = base - top;
      for (const cell of tower) {
        if (cell.tip) {
          const blink = Math.sin(time * 4) > 0;
          put("*", cell.c, cell.r, blink ? "#ff4d4d" : "rgba(255,120,120,0.35)");
          continue;
        }
        const wave = 0.5 + 0.5 * Math.sin(cell.t * 9 - time * 2.6);
        let light = 52 + wave * 30;
        let sat = 45 + wave * 35;
        if (cascade) {
          // a bright band races up the tower during a cascade
          const front = base - (time - cascade.start) * (span / 1.3);
          const d = Math.abs(cell.r - front);
          if (d < 4) {
            light = 96 - d * 6;
            sat = 90;
          }
        }
        put(cell.ch, cell.c, cell.r, `hsl(${showHue + cell.t * 40}, ${sat}%, ${light}%)`);
      }

      // Banner
      const start = Math.floor((COLS - banner.length) / 2);
      for (let i = 0; i < banner.length; i++) {
        if (banner[i] === " ") continue;
        const glow = 0.5 + 0.5 * Math.sin(time * 3 - i * 0.35);
        put(banner[i], start + i, rows - 1.6, `hsl(${(showHue + i * 6) % 360}, 90%, ${62 + glow * 28}%)`);
      }
    };

    const drawFlashes = (dt) => {
      ctx.globalCompositeOperation = "lighter";
      for (const f of flashes) {
        const x = (f.x + 0.5) * cw;
        const y = (f.y + 0.5) * chh;
        const radius = chh * 9;
        const g = ctx.createRadialGradient(x, y, 0, x, y, radius);
        g.addColorStop(0, `hsla(${f.hue}, 100%, 80%, ${0.22 * f.life})`);
        g.addColorStop(1, `hsla(${f.hue}, 100%, 60%, 0)`);
        ctx.fillStyle = g;
        ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
        f.life -= dt * 4;
      }
      ctx.globalCompositeOperation = "source-over";
      flashes = flashes.filter((f) => f.life > 0);
    };

    const step = (dt) => {
      time += dt;
      const { rows, groundRow, top, base, cx } = scene;
      showHue = (200 + time * 14) % 360;

      // Shells from the ground
      nextShell -= dt;
      if (nextShell <= 0) {
        const side = Math.random() < 0.5 ? -1 : 1;
        launch(cx + side * rand(9, COLS / 2 - 4), rand(rows * 0.08, rows * 0.5));
        nextShell = rand(0.25, 0.9);
      }

      // Cascade: sparks fire off the facade from base to tip, then the crown bursts
      nextCascade -= dt;
      if (nextCascade <= 0 && !cascade) {
        cascade = { start: time, hue: pick(HUES), lastRow: base + 1, done: false };
        nextCascade = rand(5, 8);
      }
      if (cascade) {
        const progress = (time - cascade.start) / 1.3;
        const row = Math.round(base - progress * (base - top));
        for (let r = cascade.lastRow - 1; r >= Math.max(row, top); r--) facadeSparks(r, cascade.hue);
        cascade.lastRow = Math.min(cascade.lastRow, Math.max(row, top));
        if (progress >= 1 && !cascade.done) {
          cascade.done = true;
          burst(cx, top, cascade.hue, "ring");
          burst(cx, top, 45, "willow");
        }
        if (progress >= 1.4) cascade = null;
      }

      // Rockets
      for (const k of rockets) {
        k.vy += 20 * dt;
        k.y += k.vy * dt;
        if (Math.random() < 0.6) {
          const life = rand(0.2, 0.45);
          addParticle({ x: k.x + rand(-0.3, 0.3), y: k.y + 1, vx: rand(-1, 1), vy: rand(1, 4), life, max: life, hue: 40, drag: 2, grav: 0.3 });
        }
        if (k.vy >= -1.5) {
          k.dead = true;
          burst(k.x, k.y, k.hue);
        }
      }
      rockets = rockets.filter((k) => !k.dead);

      // Particles
      for (const p of particles) {
        const damp = Math.exp(-p.drag * dt);
        p.vx *= damp;
        p.vy = p.vy * damp + GRAVITY * p.grav * dt;
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        p.life -= dt;
      }
      particles = particles.filter((p) => p.life > 0 && p.y < groundRow && p.x > -1 && p.x < COLS);
    };

    const draw = (dt) => {
      // Fade the previous frame instead of clearing it: free light trails.
      ctx.globalCompositeOperation = "destination-out";
      ctx.fillStyle = "rgba(0,0,0,0.32)";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.globalCompositeOperation = "source-over";

      ctx.font = `700 ${chh * 0.82}px ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      drawFlashes(dt);
      drawStatic();

      for (const k of rockets) put("|", Math.round(k.x), Math.round(k.y), "#fff3c4");

      ctx.globalCompositeOperation = "lighter";
      for (const p of particles) {
        const age = 1 - p.life / p.max;
        const ch = SPARK_CHARS[Math.min(SPARK_CHARS.length - 1, Math.floor(age * SPARK_CHARS.length))];
        const light = 74 - age * 22;
        const alpha = Math.min(1, (p.life / p.max) * 1.8);
        put(ch, Math.round(p.x), Math.round(p.y), `hsla(${p.hue}, 100%, ${light}%, ${alpha})`);
      }
      ctx.globalCompositeOperation = "source-over";
    };

    // ── Loop ────────────────────────────────────────────────────────────────
    let raf;
    let last = performance.now();
    const frame = (t) => {
      raf = requestAnimationFrame(frame);
      const elapsed = t - last;
      if (elapsed < 1000 / FPS - 1) return;
      last = t;
      const dt = Math.min(0.05, elapsed / 1000);
      step(dt);
      draw(dt);
    };

    const onPointerDown = (e) => {
      const rect = canvas.getBoundingClientRect();
      const col = (e.clientX - rect.left) / cw;
      const row = (e.clientY - rect.top) / chh;
      launch(col, Math.min(row, scene.groundRow - 6));
    };

    const observer = new ResizeObserver(resize);
    observer.observe(wrap);
    resize();
    canvas.addEventListener("pointerdown", onPointerDown);
    raf = requestAnimationFrame(frame);

    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      canvas.removeEventListener("pointerdown", onPointerDown);
    };
  }, []);

  return (
    <div className="flex justify-center items-center w-screen h-screen overflow-hidden fixed inset-0 bg-[#05060f]">
      {/* Widget Container */}
      <div
        ref={wrapRef}
        className="aspect-[3/4] h-[92vh] max-w-[94vw] rounded-3xl relative overflow-hidden"
        style={{
          background:
            "radial-gradient(120% 70% at 50% 100%, #2a1b4d 0%, #10132e 45%, #060814 100%)",
        }}
      >
        <canvas
          ref={canvasRef}
          className="absolute inset-0 w-full h-full"
          aria-label="ASCII animation of New Year fireworks over the Burj Khalifa. Tap to launch a firework."
          role="img"
        />
      </div>
    </div>
  );
};

export default BurjBlast;
