<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import type { Appearance } from '../../../module-sdk/src/index';
import type { StageVisual } from '../core/stage-visuals';

const props = withDefaults(defineProps<{
  visual?: StageVisual;
  palette?: Appearance;
  mode?: 'hero' | 'mini' | 'fullscreen' | 'preview';
}>(), {
  visual: 'orbit',
  palette: 'ocean',
  mode: 'hero',
});

const containerRef = ref<HTMLElement | null>(null);
const canvasRef = ref<HTMLCanvasElement | null>(null);

interface VisualColors {
  primary: [number, number, number];
  secondary: [number, number, number];
  warm: [number, number, number];
  core: [number, number, number];
  dark: boolean;
}

const THEME_COLORS: Record<Appearance, VisualColors> = {
  ocean: {
    primary: [2, 132, 199],
    secondary: [79, 70, 229],
    warm: [245, 158, 11],
    core: [255, 255, 255],
    dark: false,
  },
  sakura: {
    primary: [190, 75, 118],
    secondary: [124, 98, 168],
    warm: [236, 154, 108],
    core: [255, 250, 252],
    dark: false,
  },
  light: {
    primary: [37, 99, 235],
    secondary: [14, 165, 233],
    warm: [99, 102, 241],
    core: [255, 255, 255],
    dark: false,
  },
  dark: {
    primary: [56, 189, 248],
    secondary: [167, 139, 250],
    warm: [251, 191, 36],
    core: [240, 249, 255],
    dark: true,
  },
  dusk: {
    primary: [96, 165, 250],
    secondary: [165, 180, 252],
    warm: [251, 191, 36],
    core: [248, 250, 252],
    dark: true,
  },
};

function rgba(c: [number, number, number], a: number): string {
  return `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;
}

function mixRgb(a: [number, number, number], b: [number, number, number], t: number): [number, number, number] {
  const k = Math.max(0, Math.min(1, t));
  return [
    Math.round(a[0] + (b[0] - a[0]) * k),
    Math.round(a[1] + (b[1] - a[1]) * k),
    Math.round(a[2] + (b[2] - a[2]) * k),
  ];
}

// Precomputed 4D Tesseract vertices (16) and edges (32)
const TESSERACT_VERTS: Array<[number, number, number, number]> = [];
for (let i = 0; i < 16; i++) {
  TESSERACT_VERTS.push([
    i & 1 ? 1 : -1,
    i & 2 ? 1 : -1,
    i & 4 ? 1 : -1,
    i & 8 ? 1 : -1,
  ]);
}
const TESSERACT_EDGES: Array<[number, number, boolean]> = [];
for (let i = 0; i < 16; i++) {
  for (let bit = 0; bit < 4; bit++) {
    const j = i | (1 << bit);
    if (j !== i) TESSERACT_EDGES.push([i, j, bit === 3]);
  }
}

// Deterministic pseudo-random stars for nebula vortex
interface StarSeed {
  arm: number;
  r: number;
  spread: number;
  zOff: number;
  size: number;
  phase: number;
  tint: number;
}
function buildStars(count: number): StarSeed[] {
  const out: StarSeed[] = [];
  let s = 1337;
  const rand = () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
  for (let i = 0; i < count; i++) {
    const u = Math.pow(rand(), 0.78);
    out.push({
      arm: i % 3,
      r: 0.08 + u * 0.92,
      spread: (rand() - 0.5) * (0.48 + u * 0.42),
      zOff: (rand() - 0.5) * 0.16 * (1 - u * 0.55),
      size: 0.7 + rand() * 1.9,
      phase: rand() * Math.PI * 2,
      tint: rand(),
    });
  }
  return out;
}
const STARS_HIGH = buildStars(280);
const STARS_MED = buildStars(150);
const STARS_LOW = buildStars(64);

function drawOrbit(ctx: CanvasRenderingContext2D, w: number, h: number, t: number, col: VisualColors, mode: string) {
  const cx = w * 0.5;
  const cy = h * 0.5;
  const scale = Math.min(w, h) * (mode === 'fullscreen' ? 0.36 : mode === 'mini' ? 0.41 : 0.40);
  const alphaBoost = col.dark ? 1.0 : 0.92;

  // Ambient soft nebula halo
  const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, scale * 1.25);
  halo.addColorStop(0, rgba(col.primary, col.dark ? 0.30 : 0.24));
  halo.addColorStop(0.5, rgba(col.secondary, col.dark ? 0.14 : 0.11));
  halo.addColorStop(1, rgba(col.primary, 0));
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(cx, cy, scale * 1.25, 0, Math.PI * 2);
  ctx.fill();

  const rings = [
    { rx: 1.0, ry: 0.38, tilt: -0.34, speed: 0.52, color: col.primary, width: mode === 'mini' ? 1.4 : 2.0, dashed: true },
    { rx: 0.76, ry: 0.72, tilt: 0.58, speed: -0.38, color: col.secondary, width: mode === 'mini' ? 1.2 : 1.7, dashed: false },
    { rx: 0.52, ry: 0.26, tilt: -0.92, speed: 0.85, color: col.warm, width: mode === 'mini' ? 1.1 : 1.5, dashed: false },
  ];

  const steps = mode === 'mini' || mode === 'preview' ? 56 : 96;
  for (let ri = 0; ri < rings.length; ri++) {
    const ring = rings[ri];
    const rotY = t * ring.speed + ri * 1.1;
    const rotX = 0.55 + Math.sin(t * 0.32 + ri) * 0.22;
    const cosT = Math.cos(ring.tilt);
    const sinT = Math.sin(ring.tilt);

    ctx.save();
    ctx.beginPath();
    if (ring.dashed) ctx.setLineDash(mode === 'mini' ? [4, 4] : [10, 6, 3, 6]);
    for (let i = 0; i <= steps; i++) {
      const a = (i / steps) * Math.PI * 2;
      const x0 = Math.cos(a) * ring.rx;
      const y0 = Math.sin(a) * ring.ry;
      // 3D rotation
      const x1 = x0 * Math.cos(rotY);
      const z1 = x0 * Math.sin(rotY);
      const y1 = y0 * Math.cos(rotX) - z1 * Math.sin(rotX);
      const z2 = y0 * Math.sin(rotX) + z1 * Math.cos(rotX);
      // Tilt in 2D plane
      const px = cx + (x1 * cosT - y1 * sinT) * scale * (1 + z2 * 0.14);
      const py = cy + (x1 * sinT + y1 * cosT) * scale * (1 + z2 * 0.14);
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.strokeStyle = rgba(ring.color, 0.72 * alphaBoost);
    ctx.lineWidth = ring.width;
    ctx.stroke();
    ctx.restore();

    // Orbiting energy node + luminous comet trail
    const trailSteps = mode === 'mini' ? 8 : 16;
    const headAngle = t * (0.95 + ri * 0.35) + ri * 2.1;
    for (let k = trailSteps; k >= 0; k--) {
      const a = headAngle - k * 0.09;
      const x0 = Math.cos(a) * ring.rx;
      const y0 = Math.sin(a) * ring.ry;
      const x1 = x0 * Math.cos(rotY);
      const z1 = x0 * Math.sin(rotY);
      const y1 = y0 * Math.cos(rotX) - z1 * Math.sin(rotX);
      const z2 = y0 * Math.sin(rotX) + z1 * Math.cos(rotX);
      const px = cx + (x1 * cosT - y1 * sinT) * scale * (1 + z2 * 0.14);
      const py = cy + (x1 * sinT + y1 * cosT) * scale * (1 + z2 * 0.14);
      const frac = 1 - k / (trailSteps + 1);
      const radius = (mode === 'mini' ? 2.6 : mode === 'fullscreen' ? 5.2 : 3.8) * frac;
      ctx.fillStyle = rgba(k === 0 ? col.core : ring.color, (k === 0 ? 0.96 : frac * 0.65));
      ctx.beginPath();
      ctx.arc(px, py, Math.max(0.6, radius), 0, Math.PI * 2);
      ctx.fill();
    }
  }

  // Pulsing radiant star core + 4-point flare
  const pulse = 1 + Math.sin(t * 2.4) * 0.1;
  const coreR = scale * 0.24 * pulse;
  const coreGrad = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
  coreGrad.addColorStop(0, rgba(col.core, 0.96));
  coreGrad.addColorStop(0.4, rgba(col.primary, 0.75));
  coreGrad.addColorStop(1, rgba(col.secondary, 0));
  ctx.fillStyle = coreGrad;
  ctx.beginPath();
  ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
  ctx.fill();

  const flare = scale * (mode === 'mini' ? 0.30 : 0.34) * pulse;
  ctx.strokeStyle = rgba(col.primary, col.dark ? 0.75 : 0.62);
  ctx.lineWidth = mode === 'mini' ? 1.1 : 1.5;
  ctx.beginPath();
  ctx.moveTo(cx - flare, cy);
  ctx.lineTo(cx + flare, cy);
  ctx.moveTo(cx, cy - flare);
  ctx.lineTo(cx, cy + flare);
  ctx.stroke();
}

function drawMobius(ctx: CanvasRenderingContext2D, w: number, h: number, t: number, col: VisualColors, mode: string) {
  const cx = w * 0.5;
  const cy = h * 0.5;
  const scale = Math.min(w, h) * (mode === 'fullscreen' ? 0.17 : mode === 'mini' ? 0.20 : 0.19);
  const segs = mode === 'mini' || mode === 'preview' ? 110 : 190;
  const strands = mode === 'mini' ? 2 : 3;

  const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, scale * 2.4);
  halo.addColorStop(0, rgba(col.secondary, col.dark ? 0.26 : 0.18));
  halo.addColorStop(0.6, rgba(col.primary, col.dark ? 0.12 : 0.08));
  halo.addColorStop(1, rgba(col.primary, 0));
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(cx, cy, scale * 2.4, 0, Math.PI * 2);
  ctx.fill();

  const ax = t * 0.38;
  const ay = t * 0.56;
  const cosX = Math.cos(ax), sinX = Math.sin(ax);
  const cosY = Math.cos(ay), sinY = Math.sin(ay);

  function projectKnot(u: number, offset: number) {
    const p = 3, q = 2;
    const r = 1.45 + 0.58 * Math.cos(q * u + offset);
    const x0 = r * Math.cos(p * u);
    const y0 = r * Math.sin(p * u);
    const z0 = 0.68 * Math.sin(q * u + offset);
    // Rotate Y then X
    const x1 = x0 * cosY + z0 * sinY;
    const z1 = -x0 * sinY + z0 * cosY;
    const y2 = y0 * cosX - z1 * sinX;
    const z2 = y0 * sinX + z1 * cosX;
    const persp = 4.6 / (4.6 - z2 * 0.72);
    return {
      x: cx + x1 * scale * persp,
      y: cy + y2 * scale * persp,
      z: z2,
    };
  }

  for (let s = 0; s < strands; s++) {
    const off = (s - (strands - 1) * 0.5) * 0.32;
    let prev = projectKnot(0, off);
    for (let i = 1; i <= segs; i++) {
      const u = (i / segs) * Math.PI * 2;
      const pt = projectKnot(u, off);
      const depth = Math.max(0.18, Math.min(1, (pt.z + 1.8) / 3.4));
      const colorMix = mixRgb(col.primary, s === strands - 1 ? col.warm : col.secondary, (Math.sin(u * 2 + t) + 1) * 0.5);
      ctx.strokeStyle = rgba(colorMix, depth * (s === 0 ? 0.88 : 0.52));
      ctx.lineWidth = (mode === 'mini' ? 1.5 : mode === 'fullscreen' ? 3.2 : 2.3) * (0.6 + depth * 0.7);
      ctx.beginPath();
      ctx.moveTo(prev.x, prev.y);
      ctx.lineTo(pt.x, pt.y);
      ctx.stroke();
      prev = pt;
    }
  }

  // Energy pulses gliding smoothly along the knot
  const pulseCount = mode === 'mini' ? 3 : 6;
  for (let k = 0; k < pulseCount; k++) {
    const u = ((t * 0.75 + (k / pulseCount) * Math.PI * 2) % (Math.PI * 2));
    const pt = projectKnot(u, 0);
    const pr = mode === 'mini' ? 3.2 : mode === 'fullscreen' ? 6.5 : 4.6;
    const g = ctx.createRadialGradient(pt.x, pt.y, 0, pt.x, pt.y, pr * 2.4);
    g.addColorStop(0, rgba(col.core, 0.95));
    g.addColorStop(0.45, rgba(k % 2 === 0 ? col.primary : col.warm, 0.65));
    g.addColorStop(1, rgba(col.primary, 0));
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(pt.x, pt.y, pr * 2.4, 0, Math.PI * 2);
    ctx.fill();
  }
}

function drawAuroraWave(ctx: CanvasRenderingContext2D, w: number, h: number, t: number, col: VisualColors, mode: string) {
  const cy = h * 0.52;
  const layers = mode === 'mini' ? 3 : 5;
  const padX = mode === 'fullscreen' ? 0 : w * 0.07;
  const spanW = w - padX * 2;
  const ampBase = h * (mode === 'fullscreen' ? 0.16 : 0.22);
  const steps = mode === 'mini' ? 36 : 84;

  // Clip into a soft emblem circle in mini mode so corners stay super tidy
  ctx.save();
  if (mode === 'mini') {
    ctx.beginPath();
    ctx.arc(w * 0.5, h * 0.5, Math.min(w, h) * 0.45, 0, Math.PI * 2);
    ctx.clip();
  }

  for (let l = 0; l < layers; l++) {
    const frac = l / Math.max(1, layers - 1);
    const freq = 1.6 + l * 0.45;
    const speed = 0.72 + l * 0.18;
    const phase = l * 1.35;
    const yBase = cy + (frac - 0.5) * h * (mode === 'fullscreen' ? 0.26 : 0.28);
    const c = mixRgb(col.primary, l === layers - 1 ? col.warm : col.secondary, frac);

    ctx.beginPath();
    for (let i = 0; i <= steps; i++) {
      const u = i / steps;
      const env = mode === 'fullscreen' ? 1 : Math.sin(u * Math.PI);
      const x = padX + u * spanW;
      const y = yBase
        + Math.sin(u * Math.PI * 2 * freq + t * speed + phase) * ampBase * (0.55 + 0.45 * frac) * env
        + Math.cos(u * Math.PI * 3.1 - t * 0.48 + l) * ampBase * 0.28 * env;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }

    ctx.strokeStyle = rgba(c, col.dark ? 0.85 : 0.78);
    ctx.lineWidth = (mode === 'mini' ? 1.5 : mode === 'fullscreen' ? 2.6 : 2.1) * (1.15 - frac * 0.35);
    ctx.stroke();

    // Soft translucent ribbon curtain fill underneath
    ctx.lineTo(padX + spanW, h);
    ctx.lineTo(padX, h);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, yBase - ampBase, 0, yBase + ampBase * 2.2);
    grad.addColorStop(0, rgba(c, col.dark ? 0.22 : 0.18));
    grad.addColorStop(0.55, rgba(c, col.dark ? 0.06 : 0.04));
    grad.addColorStop(1, rgba(c, 0));
    ctx.fillStyle = grad;
    ctx.fill();
  }

  // Shimmering crest motes
  const moteCount = mode === 'mini' ? 6 : mode === 'fullscreen' ? 26 : 14;
  for (let i = 0; i < moteCount; i++) {
    const u = ((i / moteCount) + t * 0.04) % 1;
    const env = mode === 'fullscreen' ? 1 : Math.sin(u * Math.PI);
    const x = padX + u * spanW;
    const y = cy + Math.sin(u * Math.PI * 3.8 + t * 0.9 + i) * ampBase * 0.9 * env - ((t * 14 + i * 19) % 28);
    const r = (mode === 'mini' ? 1.5 : 2.5) * (0.6 + 0.4 * Math.sin(t * 3 + i));
    ctx.fillStyle = rgba(i % 3 === 0 ? col.warm : col.core, 0.72 * env);
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

function drawNebulaVortex(ctx: CanvasRenderingContext2D, w: number, h: number, t: number, col: VisualColors, mode: string) {
  const cx = w * 0.5;
  const cy = h * 0.5;
  const radius = Math.min(w, h) * (mode === 'fullscreen' ? 0.44 : 0.46);
  const stars = mode === 'fullscreen' ? STARS_HIGH : mode === 'hero' ? STARS_MED : STARS_LOW;

  // Radiant galactic core glow
  const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius * 0.92);
  core.addColorStop(0, rgba(col.core, col.dark ? 0.85 : 0.72));
  core.addColorStop(0.22, rgba(col.warm, col.dark ? 0.42 : 0.30));
  core.addColorStop(0.52, rgba(col.primary, col.dark ? 0.22 : 0.16));
  core.addColorStop(0.82, rgba(col.secondary, col.dark ? 0.10 : 0.07));
  core.addColorStop(1, rgba(col.secondary, 0));
  ctx.fillStyle = core;
  ctx.beginPath();
  ctx.ellipse(cx, cy, radius * 0.95, radius * 0.52, -0.24, 0, Math.PI * 2);
  ctx.fill();

  const spin = t * 0.34;
  const cosTilt = Math.cos(-0.24), sinTilt = Math.sin(-0.24);
  const tiltY = 0.54;

  // Draw faint spiral arm guide curves
  for (let arm = 0; arm < 3; arm++) {
    ctx.beginPath();
    const steps = mode === 'mini' ? 24 : 48;
    for (let i = 0; i <= steps; i++) {
      const r = (i / steps) * 0.95;
      const angle = arm * ((Math.PI * 2) / 3) + r * 3.8 - spin;
      const lx = Math.cos(angle) * r * radius;
      const ly = Math.sin(angle) * r * radius * tiltY;
      const px = cx + lx * cosTilt - ly * sinTilt;
      const py = cy + lx * sinTilt + ly * cosTilt;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.strokeStyle = rgba(arm === 1 ? col.secondary : col.primary, col.dark ? 0.24 : 0.20);
    ctx.lineWidth = mode === 'mini' ? 1.2 : 2.0;
    ctx.stroke();
  }

  // Depth-projected swirling galaxy stars
  for (let i = 0; i < stars.length; i++) {
    const st = stars[i];
    const angle = st.arm * ((Math.PI * 2) / 3) + st.r * 3.8 + st.spread - spin * (1.25 - st.r * 0.45);
    const lx = Math.cos(angle) * st.r * radius;
    const ly = (Math.sin(angle) * st.r * tiltY + st.zOff) * radius;
    const px = cx + lx * cosTilt - ly * sinTilt;
    const py = cy + lx * sinTilt + ly * cosTilt;
    const twinkle = 0.55 + 0.45 * Math.sin(t * 2.8 + st.phase);
    const c = st.tint > 0.82 ? col.warm : mixRgb(col.primary, col.secondary, st.r);
    const sz = st.size * (mode === 'fullscreen' ? 1.35 : mode === 'mini' ? 0.72 : 0.95);
    ctx.fillStyle = rgba(c, (0.35 + (1 - st.r) * 0.62) * twinkle);
    ctx.beginPath();
    ctx.arc(px, py, sz, 0, Math.PI * 2);
    ctx.fill();
  }
}

function drawCyberCube(ctx: CanvasRenderingContext2D, w: number, h: number, t: number, col: VisualColors, mode: string) {
  const cx = w * 0.5;
  const cy = h * 0.5;
  const scale = Math.min(w, h) * (mode === 'fullscreen' ? 0.26 : mode === 'mini' ? 0.30 : 0.29);

  // Subtle central energy core
  const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, scale * 1.5);
  halo.addColorStop(0, rgba(col.primary, col.dark ? 0.26 : 0.18));
  halo.addColorStop(0.6, rgba(col.secondary, col.dark ? 0.10 : 0.08));
  halo.addColorStop(1, rgba(col.secondary, 0));
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(cx, cy, scale * 1.5, 0, Math.PI * 2);
  ctx.fill();

  const aXW = t * 0.52;
  const aYZ = t * 0.36;
  const aXY = t * 0.22;
  const cXW = Math.cos(aXW), sXW = Math.sin(aXW);
  const cYZ = Math.cos(aYZ), sYZ = Math.sin(aYZ);
  const cXY = Math.cos(aXY), sXY = Math.sin(aXY);

  const projected = TESSERACT_VERTS.map(([vx, vy, vz, vw]) => {
    // Rotate XW hyperplane
    const x1 = vx * cXW - vw * sXW;
    const w1 = vx * sXW + vw * cXW;
    // Rotate YZ
    const y1 = vy * cYZ - vz * sYZ;
    const z1 = vy * sYZ + vz * cYZ;
    // Rotate XY
    const x2 = x1 * cXY - y1 * sXY;
    const y2 = x1 * sXY + y1 * cXY;
    // 4D -> 3D perspective
    const d4 = 2.85 / (2.85 - w1);
    const x3 = x2 * d4;
    const y3 = y2 * d4;
    const z3 = z1 * d4;
    // 3D -> 2D perspective
    const d3 = 4.2 / (4.2 - z3);
    return {
      x: cx + x3 * scale * d3 * 0.62,
      y: cy + y3 * scale * d3 * 0.62,
      z: z3,
      w: w1,
    };
  });

  // Draw 32 hypercube edges
  for (let i = 0; i < TESSERACT_EDGES.length; i++) {
    const [aIdx, bIdx, isWEdge] = TESSERACT_EDGES[i];
    const pa = projected[aIdx];
    const pb = projected[bIdx];
    const depth = Math.max(0.22, Math.min(1, ((pa.z + pb.z) * 0.5 + 2.4) / 4.2));
    const edgeColor = isWEdge ? col.warm : (pa.w + pb.w > 0 ? col.primary : col.secondary);
    ctx.strokeStyle = rgba(edgeColor, depth * (col.dark ? 0.90 : 0.80));
    ctx.lineWidth = (mode === 'mini' ? 1.15 : mode === 'fullscreen' ? 2.1 : 1.65) * (0.65 + depth * 0.55);
    ctx.beginPath();
    ctx.moveTo(pa.x, pa.y);
    ctx.lineTo(pb.x, pb.y);
    ctx.stroke();
  }

  // Draw 16 glowing vertices
  for (let i = 0; i < projected.length; i++) {
    const p = projected[i];
    const depth = Math.max(0.3, Math.min(1, (p.z + 2.4) / 4.2));
    const vr = (mode === 'mini' ? 1.8 : mode === 'fullscreen' ? 3.8 : 2.8) * (0.6 + depth * 0.6);
    ctx.fillStyle = rgba(p.w > 0 ? col.primary : col.secondary, depth * 0.95);
    ctx.beginPath();
    ctx.arc(p.x, p.y, vr, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = rgba(col.core, depth * 0.85);
    ctx.beginPath();
    ctx.arc(p.x, p.y, vr * 0.45, 0, Math.PI * 2);
    ctx.fill();
  }
}

let raf = 0;
let resizeObserver: ResizeObserver | null = null;
let redrawStatic: (() => void) | null = null;

watch(() => [props.visual, props.palette, props.mode], () => {
  redrawStatic?.();
});

onMounted(() => {
  const container = containerRef.value;
  const canvas = canvasRef.value;
  if (!container || !canvas || typeof window === 'undefined') return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  let hidden = document.hidden;
  let width = 320;
  let height = 200;
  let dpr = 1;
  let start = 0;
  let lastFrame = 0;

  const syncSize = () => {
    const rect = container.getBoundingClientRect();
    width = Math.max(64, Math.round(rect.width || (props.mode === 'mini' ? 104 : 460)));
    height = Math.max(64, Math.round(rect.height || (props.mode === 'mini' ? 104 : 270)));
    dpr = Math.min(window.devicePixelRatio || 1, props.mode === 'preview' ? 1.5 : 2);
    const pw = Math.round(width * dpr);
    const ph = Math.round(height * dpr);
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
  };

  const renderAt = (seconds: number) => {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const col = THEME_COLORS[props.palette] ?? THEME_COLORS.ocean;
    switch (props.visual) {
      case 'mobius':
        drawMobius(ctx, width, height, seconds, col, props.mode);
        break;
      case 'aurora-wave':
        drawAuroraWave(ctx, width, height, seconds, col, props.mode);
        break;
      case 'nebula-vortex':
        drawNebulaVortex(ctx, width, height, seconds, col, props.mode);
        break;
      case 'cyber-cube':
        drawCyberCube(ctx, width, height, seconds, col, props.mode);
        break;
      case 'orbit':
      default:
        drawOrbit(ctx, width, height, seconds, col, props.mode);
        break;
    }
  };

  const tick = (now: number) => {
    if (!start) start = now;
    // Preview thumbnails smoothly pace at ~30fps to keep settings light
    if (props.mode !== 'preview' || now - lastFrame >= 32) {
      lastFrame = now;
      renderAt(reduced ? 4.2 : (now - start) * 0.001);
    }
    if (!reduced && !hidden) {
      raf = window.requestAnimationFrame(tick);
    }
  };

  redrawStatic = () => {
    syncSize();
    if (reduced) renderAt(4.2);
  };

  const onVisibility = () => {
    hidden = document.hidden;
    if (hidden && raf) {
      window.cancelAnimationFrame(raf);
      raf = 0;
    } else if (!hidden && !reduced && !raf) {
      raf = window.requestAnimationFrame(tick);
    }
  };

  syncSize();
  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      syncSize();
      if (reduced) renderAt(4.2);
    });
    resizeObserver.observe(container);
  }
  document.addEventListener('visibilitychange', onVisibility);
  if (reduced) renderAt(4.2);
  else raf = window.requestAnimationFrame(tick);

  onUnmounted(() => {
    redrawStatic = null;
    if (raf) window.cancelAnimationFrame(raf);
    raf = 0;
    resizeObserver?.disconnect();
    resizeObserver = null;
    document.removeEventListener('visibilitychange', onVisibility);
  });
});
</script>

<template>
  <div ref="containerRef" class="stage-dynamic-graphic" :class="`is-${mode}`" :data-visual="visual" aria-hidden="true">
    <canvas ref="canvasRef" class="stage-dynamic-canvas"></canvas>
  </div>
</template>

<style scoped>
.stage-dynamic-graphic {
  position: relative;
  width: 100%;
  height: 100%;
  pointer-events: none;
  overflow: hidden;
}
.stage-dynamic-canvas {
  display: block;
  width: 100%;
  height: 100%;
}
</style>
