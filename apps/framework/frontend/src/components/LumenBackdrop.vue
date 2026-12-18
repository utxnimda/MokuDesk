<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import type { Appearance } from '../../../module-sdk/src/index';

const props = withDefaults(defineProps<{ palette?: Appearance }>(), { palette: 'ocean' });
const canvasRef = ref<HTMLCanvasElement | null>(null);
const fallback = ref(false);

interface ShaderPalette {
  baseA: [number, number, number];
  baseB: [number, number, number];
  ribbonA: [number, number, number];
  ribbonB: [number, number, number];
  warm: [number, number, number];
  darkMode: number;
}

const PALETTES: Record<Appearance, ShaderPalette> = {
  ocean: {
    baseA: [0.90, 0.955, 0.998],
    baseB: [0.84, 0.905, 0.995],
    ribbonA: [0.24, 0.78, 0.99],
    ribbonB: [0.56, 0.50, 0.99],
    warm: [1.0, 0.78, 0.52],
    darkMode: 0,
  },
  sakura: {
    baseA: [0.995, 0.990, 0.986],
    baseB: [0.94, 0.95, 0.97],
    ribbonA: [0.99, 0.83, 0.86],
    ribbonB: [0.81, 0.85, 0.94],
    warm: [1.0, 0.95, 0.85],
    darkMode: 0,
  },
  light: {
    baseA: [0.955, 0.975, 0.998],
    baseB: [0.895, 0.932, 0.988],
    ribbonA: [0.36, 0.66, 0.99],
    ribbonB: [0.52, 0.76, 0.99],
    warm: [0.86, 0.92, 1.0],
    darkMode: 0,
  },
  dark: {
    baseA: [0.036, 0.044, 0.068],
    baseB: [0.056, 0.070, 0.112],
    ribbonA: [0.10, 0.56, 0.86],
    ribbonB: [0.34, 0.28, 0.78],
    warm: [0.86, 0.54, 0.24],
    darkMode: 1,
  },
  dusk: {
    baseA: [0.118, 0.146, 0.218],
    baseB: [0.168, 0.200, 0.292],
    ribbonA: [0.28, 0.66, 0.96],
    ribbonB: [0.52, 0.44, 0.94],
    warm: [0.94, 0.66, 0.40],
    darkMode: 0.88,
  },
};

const VERT_SRC = `#version 300 es
precision highp float;
const vec2 POS[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
out vec2 v_uv;
void main() {
  v_uv = POS[gl_VertexID] * 0.5 + 0.5;
  gl_Position = vec4(POS[gl_VertexID], 0.0, 1.0);
}`;

const FRAG_SRC = `#version 300 es
precision highp float;
in vec2 v_uv;
out vec4 outColor;

uniform vec2 u_res;
uniform float u_time;
uniform vec2 u_mouse;
uniform vec3 u_baseA;
uniform vec3 u_baseB;
uniform vec3 u_ribbonA;
uniform vec3 u_ribbonB;
uniform vec3 u_warm;
uniform float u_dark;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash(i + vec2(0.0, 0.0)), hash(i + vec2(1.0, 0.0)), u.x),
    mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  mat2 rot = mat2(0.80, 0.60, -0.60, 0.80);
  for (int i = 0; i < 4; i++) {
    v += a * noise(p);
    p = rot * p * 2.02 + vec2(1.7, 9.2);
    a *= 0.5;
  }
  return v;
}

float particleLayer(vec2 uv, float scale, float speed, float t) {
  vec2 p = uv * scale;
  p.y -= t * speed;
  p.x += sin(t * 0.25 + p.y * 0.7) * 0.18;
  vec2 id = floor(p);
  vec2 f = fract(p) - 0.5;
  float rnd = hash(id);
  if (rnd < 0.80) return 0.0;
  vec2 offset = vec2(hash(id + 11.3) - 0.5, hash(id + 27.9) - 0.5) * 0.54;
  float d = length(f - offset);
  float pulse = 0.65 + 0.35 * sin(t * (1.8 + rnd * 2.4) + rnd * 19.0);
  return smoothstep(0.13, 0.0, d) * pulse * (0.45 + 0.55 * rnd);
}

void main() {
  vec2 uv = v_uv;
  float aspect = u_res.x / max(u_res.y, 1.0);
  vec2 p = (uv - 0.5) * vec2(aspect, 1.0);
  vec2 m = (u_mouse - 0.5) * vec2(aspect, 1.0);

  float t = u_time * 0.16;

  vec2 q = vec2(fbm(p * 1.38 + vec2(t * 0.55, -t * 0.32)), fbm(p * 1.38 + vec2(-t * 0.42, t * 0.48) + 4.2));
  vec2 r = vec2(fbm(p * 1.75 + 2.25 * q + vec2(1.7, 9.2) + t * 0.28), fbm(p * 1.75 + 2.25 * q + vec2(8.3, 2.8) - t * 0.24));
  float f = fbm(p * 1.55 + 2.0 * r);

  float ribbonA = exp(-abs(p.y + 0.12 - 0.30 * sin(p.x * 1.75 + t * 1.35) - (f - 0.5) * 0.52) * 3.2);
  float ribbonB = exp(-abs(p.y - 0.24 + 0.24 * cos(p.x * 1.35 - t * 1.05) + (r.x - 0.5) * 0.46) * 3.8);
  float warmBloom = exp(-length(p - vec2(0.56 * aspect * 0.5, 0.30)) * 1.85);
  float spot = exp(-length(p - m) * 2.35);

  float horizonMask = smoothstep(0.54, 0.0, uv.y) * 0.24;
  float gridLine = 0.0;
  if (horizonMask > 0.002) {
    float z = 1.0 / (0.64 - uv.y + 0.12);
    vec2 g = vec2((uv.x - 0.5) * aspect * z * 1.15, z * 0.85 - u_time * 0.16);
    vec2 grid = abs(fract(g - 0.5) - 0.5) / max(fwidth(g), vec2(0.002));
    gridLine = (1.0 - min(min(grid.x, grid.y), 1.0)) * horizonMask;
  }

  float p1 = particleLayer(p, 7.0, 0.13, u_time * 0.34);
  float p2 = particleLayer(p + 3.1, 12.2, 0.08, u_time * 0.26);
  float motes = p1 * 0.45 + p2 * 0.28;

  // Bright palette composition (ocean / sakura / light)
  vec3 dayCol = mix(u_baseA, u_baseB, clamp(uv.y * 0.65 + f * 0.45, 0.0, 1.0));
  dayCol = mix(dayCol, u_ribbonA, clamp(ribbonA * (0.34 + 0.24 * f), 0.0, 0.52));
  dayCol = mix(dayCol, u_ribbonB, clamp(ribbonB * (0.30 + 0.22 * r.y), 0.0, 0.48));
  dayCol = mix(dayCol, u_warm, clamp(warmBloom * 0.24, 0.0, 0.30));
  dayCol = mix(dayCol, mix(u_ribbonA, vec3(1.0), 0.35), clamp(spot * 0.30, 0.0, 0.38));
  dayCol = mix(dayCol, mix(u_ribbonA, u_ribbonB, 0.4), clamp(gridLine * 0.42, 0.0, 0.28));
  dayCol += vec3(0.20, 0.22, 0.26) * motes;
  dayCol = clamp(dayCol, 0.0, 1.0);

  // Crisp low-glare obsidian dark palette
  vec3 nightCol = mix(u_baseA, u_baseB, clamp(f, 0.0, 1.0));
  nightCol += u_ribbonA * ribbonA * (0.16 + 0.14 * f);
  nightCol += u_ribbonB * ribbonB * (0.14 + 0.14 * r.y);
  nightCol += u_warm * warmBloom * 0.08;
  nightCol += mix(u_ribbonA, u_ribbonB, 0.45) * spot * 0.12;
  nightCol += u_ribbonA * gridLine * 0.22;
  nightCol += mix(u_ribbonA, vec3(0.76, 0.86, 0.96), 0.45) * motes * 0.34;
  float vig = smoothstep(1.52, 0.26, length(p * vec2(0.74, 1.02)));
  nightCol *= 0.82 + 0.18 * vig;
  nightCol = clamp(nightCol, 0.0, 1.0);

  outColor = vec4(mix(dayCol, nightCol, clamp(u_dark, 0.0, 1.0)), 1.0);
}`;

let raf: number | null = null;
let gl: WebGL2RenderingContext | null = null;
let program: WebGLProgram | null = null;
let vao: WebGLVertexArrayObject | null = null;
let mouseX = 0.62;
let mouseY = 0.64;
let targetX = 0.62;
let targetY = 0.64;
let reducedMotion = false;
let hidden = false;
let startTime = 0;

function clonePalette(p: ShaderPalette): ShaderPalette {
  return {
    baseA: [...p.baseA],
    baseB: [...p.baseB],
    ribbonA: [...p.ribbonA],
    ribbonB: [...p.ribbonB],
    warm: [...p.warm],
    darkMode: p.darkMode,
  };
}
let cur = clonePalette(PALETTES[props.palette] ?? PALETTES.ocean);
let tgt = clonePalette(cur);

function lerpVec3(a: [number, number, number], b: [number, number, number], k: number) {
  a[0] += (b[0] - a[0]) * k;
  a[1] += (b[1] - a[1]) * k;
  a[2] += (b[2] - a[2]) * k;
}

function compile(ctx: WebGL2RenderingContext, type: number, source: string): WebGLShader | null {
  const shader = ctx.createShader(type);
  if (!shader) return null;
  ctx.shaderSource(shader, source);
  ctx.compileShader(shader);
  if (!ctx.getShaderParameter(shader, ctx.COMPILE_STATUS)) {
    ctx.deleteShader(shader);
    return null;
  }
  return shader;
}

onMounted(() => {
  const canvas = canvasRef.value;
  if (!canvas || typeof window === 'undefined') return;
  const motion = window.matchMedia?.('(prefers-reduced-motion: reduce)');
  reducedMotion = motion?.matches ?? false;
  hidden = document.hidden;
  cur = clonePalette(PALETTES[props.palette] ?? PALETTES.ocean);
  tgt = clonePalette(cur);

  const ctx = canvas.getContext('webgl2', { alpha: false, antialias: false, depth: false, stencil: false, powerPreference: 'low-power' });
  if (!ctx) {
    fallback.value = true;
    return;
  }
  const vs = compile(ctx, ctx.VERTEX_SHADER, VERT_SRC);
  const fs = compile(ctx, ctx.FRAGMENT_SHADER, FRAG_SRC);
  if (!vs || !fs) {
    if (vs) ctx.deleteShader(vs);
    if (fs) ctx.deleteShader(fs);
    fallback.value = true;
    return;
  }
  const prog = ctx.createProgram();
  if (!prog) {
    fallback.value = true;
    return;
  }
  ctx.attachShader(prog, vs);
  ctx.attachShader(prog, fs);
  ctx.linkProgram(prog);
  ctx.deleteShader(vs);
  ctx.deleteShader(fs);
  if (!ctx.getProgramParameter(prog, ctx.LINK_STATUS)) {
    ctx.deleteProgram(prog);
    fallback.value = true;
    return;
  }

  gl = ctx;
  program = prog;
  vao = ctx.createVertexArray();
  const uRes = ctx.getUniformLocation(prog, 'u_res');
  const uTime = ctx.getUniformLocation(prog, 'u_time');
  const uMouse = ctx.getUniformLocation(prog, 'u_mouse');
  const uBaseA = ctx.getUniformLocation(prog, 'u_baseA');
  const uBaseB = ctx.getUniformLocation(prog, 'u_baseB');
  const uRibbonA = ctx.getUniformLocation(prog, 'u_ribbonA');
  const uRibbonB = ctx.getUniformLocation(prog, 'u_ribbonB');
  const uWarm = ctx.getUniformLocation(prog, 'u_warm');
  const uDark = ctx.getUniformLocation(prog, 'u_dark');

  // A single pending frame also covers a static redraw on resize, theme change or restore.
  function schedule() {
    if (gl && !hidden && raf === null) raf = window.requestAnimationFrame(renderFrame);
  }
  function cancel() {
    if (raf !== null) window.cancelAnimationFrame(raf);
    raf = null;
  }
  const resize = () => {
    if (!canvas || !gl) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 1.25) * 0.72;
    const w = Math.max(320, Math.floor(window.innerWidth * dpr));
    const h = Math.max(200, Math.floor(window.innerHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
      schedule();
    }
  };

  function renderFrame(now: number) {
    raf = null;
    if (hidden || !canvas || !gl || !program) return;
    if (!startTime) startTime = now;
    mouseX += (targetX - mouseX) * 0.06;
    mouseY += (targetY - mouseY) * 0.06;
    const k = reducedMotion ? 1.0 : 0.12;
    lerpVec3(cur.baseA, tgt.baseA, k);
    lerpVec3(cur.baseB, tgt.baseB, k);
    lerpVec3(cur.ribbonA, tgt.ribbonA, k);
    lerpVec3(cur.ribbonB, tgt.ribbonB, k);
    lerpVec3(cur.warm, tgt.warm, k);
    cur.darkMode += (tgt.darkMode - cur.darkMode) * k;

    gl.useProgram(program);
    gl.bindVertexArray(vao);
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uTime, reducedMotion ? 12.4 : (now - startTime) * 0.001);
    gl.uniform2f(uMouse, mouseX, mouseY);
    gl.uniform3fv(uBaseA, cur.baseA);
    gl.uniform3fv(uBaseB, cur.baseB);
    gl.uniform3fv(uRibbonA, cur.ribbonA);
    gl.uniform3fv(uRibbonB, cur.ribbonB);
    gl.uniform3fv(uWarm, cur.warm);
    gl.uniform1f(uDark, cur.darkMode);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    if (!reducedMotion) schedule();
  }

  watch(() => props.palette, value => {
    tgt = clonePalette(PALETTES[value] ?? PALETTES.ocean);
    schedule();
  });
  const onMotion = () => {
    reducedMotion = motion?.matches ?? false;
    schedule();
  };
  const onPointerMove = (event: PointerEvent) => {
    const w = Math.max(1, window.innerWidth);
    const h = Math.max(1, window.innerHeight);
    targetX = Math.min(1, Math.max(0, event.clientX / w));
    targetY = Math.min(1, Math.max(0, 1 - event.clientY / h));
  };

  const onVisibility = () => {
    hidden = document.hidden;
    if (hidden) cancel();
    else {
      resize();
      schedule();
    }
  };

  resize();
  motion?.addEventListener('change', onMotion);
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', onPointerMove, { passive: true });
  document.addEventListener('visibilitychange', onVisibility);
  schedule();

  onUnmounted(() => {
    cancel();
    motion?.removeEventListener('change', onMotion);
    window.removeEventListener('resize', resize);
    window.removeEventListener('pointermove', onPointerMove);
    document.removeEventListener('visibilitychange', onVisibility);
    if (gl && vao) gl.deleteVertexArray(vao);
    if (gl && program) gl.deleteProgram(program);
    gl = null;
    program = null;
    vao = null;
  });
});
</script>

<template>
  <div class="lumen-backdrop" :class="[`is-${palette}`, { 'is-fallback': fallback, 'is-dark': palette === 'dark' }]" aria-hidden="true">
    <canvas v-if="!fallback" ref="canvasRef" class="lumen-canvas"></canvas>
    <div class="lumen-noise"></div>
  </div>
</template>
