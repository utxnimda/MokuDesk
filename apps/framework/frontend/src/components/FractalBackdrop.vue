<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import type { Appearance } from '../../../module-sdk/src/index';
import { fractalMeta, type FractalFunctionId, type FractalSpeed } from '../core/fractal-state';

const props = withDefaults(defineProps<{
  palette?: Appearance;
  fractalId?: FractalFunctionId;
  speed?: FractalSpeed;
  paused?: boolean;
}>(), {
  palette: 'dark',
  fractalId: 'mandelbrot',
  speed: 'normal',
  paused: false,
});

const canvasRef = ref<HTMLCanvasElement | null>(null);
const fallback = ref(false);

// Inspired by BV1N441187Dh ("Eye of God" Mandelbrot 3.4E1091 zoom / Kalles Fraktaler palette grammar):
// Distinct saturated jewel bands separated cleanly by Deep Midnight Velvet & Crisp Porcelain White
// -> Zero muddy brown/oil-slick, zero milky grey haze, vivid high-contrast multi-layer depth!
interface EyeOfGodPalette {
  velvet: [number, number, number];   // deep midnight velvet interior & band separator
  white: [number, number, number];    // crisp ice/porcelain lace separator
  jewelA: [number, number, number];   // primary luminous turquoise / emerald-cyan
  jewelB: [number, number, number];   // vivid cerulean sky-blue radial glow
  jewelC: [number, number, number];   // deep royal violet / indigo outer lace
  jewelD: [number, number, number];   // vibrant ruby-rose / coral inner core accent
}

const PALETTES: Record<Appearance, EyeOfGodPalette> = {
  // Exact BV1N441187Dh cover ("上帝之眼"): Midnight Teal -> Electric Turquoise -> Ice White -> Royal Indigo -> Cerulean -> Ruby-Rose
  dark: {
    velvet: [0.014, 0.055, 0.095],
    white:  [0.95, 0.99, 1.00],
    jewelA: [0.00, 0.84, 0.78],   // vivid turquoise (#00d6c7)
    jewelB: [0.10, 0.62, 0.98],   // radiant cerulean (#1a9efa)
    jewelC: [0.22, 0.14, 0.78],   // deep royal indigo (#3824c7)
    jewelD: [0.84, 0.22, 0.48],   // ruby rose core accent (#d6387a)
  },
  // Ocean Eye: Deep Marine -> Aquamarine -> Crisp White -> Cobalt Sapphire -> Periwinkle
  ocean: {
    velvet: [0.020, 0.082, 0.155],
    white:  [0.96, 0.995, 1.00],
    jewelA: [0.02, 0.82, 0.86],   // glacier aquamarine
    jewelB: [0.12, 0.56, 0.98],   // azure sky
    jewelC: [0.24, 0.28, 0.84],   // cobalt indigo
    jewelD: [0.14, 0.76, 0.58],   // seafoam emerald
  },
  // Sakura Eye: Deep Plum Midnight -> Cherry Rose -> Pearl Blush White -> Wisteria Violet -> Cyan Starlight
  sakura: {
    velvet: [0.072, 0.024, 0.115],
    white:  [1.00, 0.955, 0.980],
    jewelA: [0.92, 0.24, 0.56],   // vibrant sakura crimson-rose
    jewelB: [0.58, 0.26, 0.92],   // royal wisteria violet
    jewelC: [0.22, 0.18, 0.76],   // midnight periwinkle
    jewelD: [0.06, 0.78, 0.82],   // contrasting turquoise star accent
  },
  // Crisp Porcelain Eye: Deep Prussian -> Cobalt -> Pure White -> Jade Teal -> Amethyst
  light: {
    velvet: [0.028, 0.072, 0.148],
    white:  [0.97, 0.99, 1.00],
    jewelA: [0.04, 0.74, 0.70],   // clean jade-teal
    jewelB: [0.14, 0.50, 0.96],   // vivid cobalt
    jewelC: [0.34, 0.20, 0.78],   // amethyst indigo
    jewelD: [0.86, 0.30, 0.46],   // porcelain carmine accent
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
uniform int u_mode;
uniform vec3 u_velvet;
uniform vec3 u_white;
uniform vec3 u_jA;
uniform vec3 u_jB;
uniform vec3 u_jC;
uniform vec3 u_jD;

mat2 rot2(float a) {
  float c = cos(a), s = sin(a);
  return mat2(c, -s, s, c);
}

// =========================================================================
// Exact "Eye of God" (BV1N441187Dh) Multi-Band Cyclic Spline Palette:
// Separates every vivid jewel band with either Deep Midnight Velvet OR Crisp Ice-White
// so colors NEVER cross-mix into muddy brown/grey and every concentric ring pops cleanly!
// =========================================================================
vec3 eyeOfGodPalette(float t) {
  float x = fract(t) * 10.0;
  int idx = int(floor(x));
  float f = smoothstep(0.0, 1.0, fract(x));

  // 10-stop loop matching cover.jpg & storyboard sheets:
  // 0: Deep Velvet -> 1: Radiant Cerulean -> 2: Electric Turquoise -> 3: Crisp Ice-White
  // 4: Slate-Teal/Velvet -> 5: Royal Indigo -> 6: Lavender-White -> 7: Deep Velvet
  // 8: Ruby-Rose Core -> 9: Crisp Pearl-White -> (loops cleanly to 0: Deep Velvet)
  vec3 c0 = u_velvet;
  vec3 c1 = u_jB;
  vec3 c2 = u_jA;
  vec3 c3 = u_white;
  vec3 c4 = mix(u_velvet, u_jA, 0.34);
  vec3 c5 = u_jC;
  vec3 c6 = mix(u_white, u_jC, 0.16);
  vec3 c7 = u_velvet * 0.85;
  vec3 c8 = u_jD;
  vec3 c9 = mix(u_white, u_jA, 0.10);

  if (idx == 0) return mix(c0, c1, f);
  if (idx == 1) return mix(c1, c2, f);
  if (idx == 2) return mix(c2, c3, f);
  if (idx == 3) return mix(c3, c4, f);
  if (idx == 4) return mix(c4, c5, f);
  if (idx == 5) return mix(c5, c6, f);
  if (idx == 6) return mix(c6, c7, f);
  if (idx == 7) return mix(c7, c8, f);
  if (idx == 8) return mix(c8, c9, f);
  return mix(c9, c0, f);
}

// =========================================================================
// 0: 3D Mandelbox / KIFS Cathedral colored with Eye-of-God Jewel & White-Lace Rings
// =========================================================================
vec3 mapMandelbox(vec3 p) {
  vec3 q = p;
  q.xy = mod(q.xy + 2.4, 4.8) - 2.4;
  q.z  = mod(q.z  + 2.4, 4.8) - 2.4;

  vec3 z = q;
  float scale = 1.0;
  float band = 0.0;
  float trim = 0.0;
  for (int i = 0; i < 5; i++) {
    z = abs(z);
    if (z.x < z.y) z.xy = z.yx;
    if (z.x < z.z) z.xz = z.zx;
    if (z.y < z.z) z.yz = z.zy;

    z = z * 2.0 - vec3(2.2, 1.65, 1.15);
    scale *= 2.0;
    if (z.z < -0.55) z.z += 1.10;
    if (i == 2) band = length(z.xy) * 0.22;
    if (i == 3) trim = smoothstep(0.16, 0.02, abs(z.z));
  }
  vec3 b = abs(z) - vec3(0.92, 0.88, 0.88);
  float dBox = (length(max(b, 0.0)) + min(max(b.x, max(b.y, b.z)), 0.0) - 0.03) / scale;
  float squareNave = 0.64 - max(abs(q.x), abs(q.y));
  return vec3(max(dBox, squareNave), band, trim);
}

// =========================================================================
// 1: 3D Menger Sponge Cathedral with Eye-of-God Depth Rings
// =========================================================================
vec3 mapMenger(vec3 p) {
  vec3 q = mod(p + 1.5, 3.0) - 1.5;
  float d = max(abs(q.x), max(abs(q.y), abs(q.z))) - 1.48;
  float s = 1.0;
  float band = 0.0;
  float trim = 0.0;
  for (int i = 0; i < 4; i++) {
    vec3 a = mod(q * s, 2.0) - 1.0;
    s *= 3.0;
    vec3 r = abs(1.0 - 3.0 * abs(a));
    float c = (min(max(r.x, r.y), min(max(r.y, r.z), max(r.z, r.x))) - 1.0) / s;
    if (c > d) {
      d = c;
      band = float(i) * 0.23;
      trim = float(i == 2) * 0.85;
    }
  }
  vec2 cell = mod(p.xy + 1.5, 3.0) - 1.5;
  float shaft = 0.48 - max(abs(cell.x), abs(cell.y));
  return vec3(max(d, shaft), band, trim);
}

// =========================================================================
// 2: 3D Apollonian Crystal Spheres with Eye-of-God Concentric Jewel Bands
// =========================================================================
vec3 mapApollonian(vec3 p) {
  float s = 1.0;
  float trap = 1e5;
  for (int i = 0; i < 5; i++) {
    p = -1.0 + 2.0 * fract(0.5 * p + 0.5);
    float r2 = dot(p, p);
    trap = min(trap, r2);
    float k = 1.24 / max(r2, 0.24);
    p *= k;
    s *= k;
  }
  float d = 0.24 * abs(p.y) / s;
  return vec3(d, clamp(trap * 0.9, 0.0, 1.0), smoothstep(0.22, 0.08, trap));
}

vec3 map3D(vec3 p) {
  if (u_mode == 0) return mapMandelbox(p);
  if (u_mode == 1) return mapMenger(p);
  return mapApollonian(p);
}

vec3 normal3D(vec3 p, float dist) {
  float h = max(0.0022, dist * 0.0024);
  vec2 e = vec2(h, -h);
  return normalize(
    e.xyy * map3D(p + e.xyy).x +
    e.yyx * map3D(p + e.yyx).x +
    e.yxy * map3D(p + e.yxy).x +
    e.xxx * map3D(p + e.xxx).x
  );
}

float calcAO(vec3 pos, vec3 n) {
  float occ = 0.0;
  float sca = 1.0;
  for (int i = 0; i < 4; i++) {
    float h = 0.025 + 0.085 * float(i);
    float d = map3D(pos + h * n).x;
    occ += (h - d) * sca;
    sca *= 0.72;
  }
  return clamp(1.0 - 2.3 * occ, 0.08, 1.0);
}

vec3 render3D(vec2 p, float t) {
  vec2 mOff = (u_mouse - 0.5) * 0.36;
  float speed = u_mode == 2 ? 0.30 : 0.52;
  vec3 ro = u_mode == 2
    ? vec3(0.24 * sin(t * 0.20), 0.20 * cos(t * 0.17), t * speed)
    : vec3(0.08 * sin(t * 0.24), 0.08 * cos(t * 0.20), t * speed);

  vec3 rd = normalize(vec3(p, 1.48));
  rd.xy = rot2(sin(t * 0.11) * 0.20) * rd.xy;
  rd.xz = rot2(mOff.x * 0.30 + 0.08 * sin(t * 0.16)) * rd.xz;
  rd.yz = rot2(-mOff.y * 0.22 + 0.06 * cos(t * 0.14)) * rd.yz;

  float dist = 0.0;
  vec3 hit = vec3(10.0, 0.0, 0.0);
  const float MAX_DIST = 16.0;
  for (int i = 0; i < 84; i++) {
    vec3 pos = ro + rd * dist;
    hit = map3D(pos);
    float eps = max(0.0012, dist * 0.0012);
    if (hit.x < eps || dist > MAX_DIST) break;
    dist += hit.x * 0.88;
  }

  vec3 col = u_velvet * 0.65;
  if (dist < MAX_DIST) {
    vec3 pos = ro + rd * dist;
    vec3 n = normal3D(pos, dist);
    vec3 v = -rd;
    float ao = calcAO(pos, n);

    // Sample the clean Eye-of-God palette smoothly along depth Z + architectural band
    float palPhase = pos.z * 0.085 + hit.y * 0.55 - t * 0.025;
    vec3 baseCol = eyeOfGodPalette(palPhase);
    // Keep recessed crevices deep velvet while raised trims gleam crisp porcelain-white & turquoise
    vec3 albedo = mix(u_velvet, baseCol, 0.30 + 0.70 * ao);
    albedo = mix(albedo, u_white, hit.z * 0.45 * ao);

    vec3 lKey = normalize(vec3(0.55, 0.74, -0.46));
    vec3 lFill = normalize(vec3(-0.70, -0.25, -0.64));
    float dKey = max(dot(n, lKey), 0.0);
    float dFill = max(dot(n, lFill), 0.0);
    float spec = pow(max(dot(n, normalize(lKey + v)), 0.0), 36.0);
    float fresnel = pow(1.0 - max(dot(n, v), 0.0), 3.4);

    vec3 lit = albedo * (0.22 + 0.86 * dKey + 0.34 * dFill) * ao
             + u_white * spec * 0.48 * ao
             + mix(u_jA, u_jB, 0.5) * fresnel * 0.42 * ao;

    float fog = 1.0 - exp(-dist * dist * (u_mode == 2 ? 0.018 : 0.014));
    col = mix(lit, u_velvet * 0.65, clamp(fog, 0.0, 1.0));
  }
  return clamp(col, 0.0, 1.0);
}

// =========================================================================
// 3: 2D Mandelbrot "Eye of God" Deep Zoom (BV1N441187Dh Exact Aesthetic!)
// Crisp logarithmic-density jewel bands, ice-white filigree lace & velvet minibrot core!
// =========================================================================
vec3 mandelbrotEye(vec2 p, float phase, float t) {
  float zoom = pow(2.0, phase * 11.2);
  // Iconic double-spiral Seahorse Valley minibrot coordinate (high symmetry & filigree rosettes!)
  vec2 center = vec2(-0.743643887037151, 0.131825904205330);
  vec2 c = center + (rot2(t * 0.08) * p) * (1.32 / zoom);

  vec2 z = vec2(0.0);
  vec2 dz = vec2(0.0);
  float iter = 0.0;
  const float MAX_I = 140.0;
  for (int i = 0; i < 140; i++) {
    dz = 2.0 * vec2(z.x * dz.x - z.y * dz.y, z.x * dz.y + z.y * dz.x) + vec2(1.0, 0.0);
    z = vec2(z.x * z.x - z.y * z.y, 2.0 * z.x * z.y) + c;
    if (dot(z, z) > 256.0) break;
    iter += 1.0;
  }

  // Minibrot / interior core stays crisp deep velvet black (just like the video!)
  if (iter >= MAX_I - 0.5) return u_velvet * 0.45;

  float r2 = dot(z, z);
  float smoothI = iter + 1.0 - log2(max(1.0, 0.5 * log2(r2)));
  // Rich Kalles Fraktaler logarithmic ring density matching BV1N441187Dh
  float logColor = log(smoothI + 1.6) * 0.78 - t * 0.028;
  vec3 col = eyeOfGodPalette(logColor);

  float de = 0.5 * sqrt(r2) * log(max(r2, 1.01)) / max(length(dz), 1e-12);
  float laceContrast = clamp(pow(de * zoom * 6.5, 0.15), 0.48, 1.08);
  return clamp(col * laceContrast, 0.0, 1.0);
}

vec3 renderMandelbrot(vec2 p, float t) {
  float p1 = fract(t * 0.052);
  float p2 = fract(t * 0.052 + 0.5);
  float w1 = sin(p1 * 3.14159265);
  float w2 = sin(p2 * 3.14159265);
  return (mandelbrotEye(p, p1, t) * w1 + mandelbrotEye(p, p2, t) * w2) / max(w1 + w2, 0.001);
}

// =========================================================================
// 4: 2D Julia "Eye of God" Concentric Spiral Filigree (Zero big black interior!)
// =========================================================================
vec3 renderJulia(vec2 p, float t) {
  // Classic spiral filigree Julia parameter right outside the seahorse boundary (100% lush nested spirals!)
  float a = t * 0.16;
  vec2 mShift = (u_mouse - 0.5) * 0.09;
  vec2 c0 = vec2(-0.742 + 0.032 * cos(a), 0.186 + 0.032 * sin(a * 1.15)) + mShift;
  float breathe = 1.06 + 0.20 * sin(t * 0.24);
  vec2 z = (rot2(t * 0.08) * p) * breathe;
  vec2 dz = vec2(1.0, 0.0);

  float iter = 0.0;
  const float MAX_I = 128.0;
  for (int i = 0; i < 128; i++) {
    dz = 2.0 * vec2(z.x * dz.x - z.y * dz.y, z.x * dz.y + z.y * dz.x);
    z = vec2(z.x * z.x - z.y * z.y, 2.0 * z.x * z.y) + c0;
    if (dot(z, z) > 256.0) break;
    iter += 1.0;
  }

  if (iter >= MAX_I - 0.5) return u_velvet * 0.45;
  float r2 = dot(z, z);
  float smoothI = iter + 1.0 - log2(max(1.0, 0.5 * log2(r2)));
  float logColor = log(smoothI + 1.4) * 0.82 - t * 0.028;
  vec3 col = eyeOfGodPalette(logColor);

  float de = 0.5 * sqrt(r2) * log(max(r2, 1.01)) / max(length(dz), 1e-12);
  float laceContrast = clamp(pow(de * 5.6, 0.15), 0.46, 1.08);
  return clamp(col * laceContrast, 0.0, 1.0);
}

// =========================================================================
// 5: 2D Newton "Eye of God" Radial Mandala (z^6 - 1 = 0 Symmetrical Starburst!)
// =========================================================================
vec2 cMul(vec2 a, vec2 b) { return vec2(a.x * b.x - a.y * b.y, a.x * b.y + a.y * b.x); }
vec2 cDiv(vec2 a, vec2 b) { return vec2(a.x * b.x + a.y * b.y, a.y * b.x - a.x * b.y) / max(dot(b, b), 1e-6); }

vec3 newtonEye(vec2 p, float phase, float t) {
  float zoom = pow(2.1, phase * 4.8);
  vec2 z = (rot2(t * 0.09 + phase * 0.75) * p) * (1.75 / zoom);
  float iter = 0.0;
  float prevStep = 1.0;
  for (int i = 0; i < 48; i++) {
    vec2 z2 = cMul(z, z);
    vec2 z3 = cMul(z2, z);
    vec2 z5 = cMul(z3, z2);
    vec2 z6 = cMul(z3, z3);
    vec2 f = z6 - vec2(1.0, 0.0);
    if (dot(f, f) < 1e-4) break;
    vec2 stepV = cDiv(f, 6.0 * z5);
    prevStep = length(stepV);
    z -= stepV;
    iter += 1.0;
  }
  float smoothI = iter + clamp(log2(max(prevStep, 1e-4)) * 0.24, 0.0, 1.0);
  // Radial starburst angular modulation + logarithmic Eye-of-God palette rings!
  float ang = atan(z.y, z.x) / 6.2831853;
  float logColor = log(smoothI + 1.6) * 0.44 + fract(ang * 3.0) * 0.18 - t * 0.025;
  vec3 col = eyeOfGodPalette(logColor);
  // Dark velvet starburst rays echoing cover.jpg's iconic radial eye beams
  float rays = 0.74 + 0.26 * cos(atan(p.y, p.x) * 24.0);
  return clamp(col * mix(0.84, 1.06, rays), 0.0, 1.0);
}

vec3 renderNewton(vec2 p, float t) {
  float p1 = fract(t * 0.056);
  float p2 = fract(t * 0.056 + 0.5);
  float w1 = sin(p1 * 3.14159265);
  float w2 = sin(p2 * 3.14159265);
  return (newtonEye(p, p1, t) * w1 + newtonEye(p, p2, t) * w2) / max(w1 + w2, 0.001);
}

void main() {
  vec2 uv = v_uv;
  float aspect = u_res.x / max(u_res.y, 1.0);
  vec2 p = (uv - 0.5) * vec2(aspect, 1.0);

  vec3 col;
  if (u_mode <= 2) col = render3D(p, u_time);
  else if (u_mode == 3) col = renderMandelbrot(p, u_time);
  else if (u_mode == 4) col = renderJulia(p, u_time);
  else col = renderNewton(p, u_time);

  // Clean subtle edge vignette
  float vig = smoothstep(1.75, 0.28, length(p * vec2(0.75, 1.0)));
  col *= 0.86 + 0.14 * vig;

  outColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}`;

let raf = 0;
let gl: WebGL2RenderingContext | null = null;
let program: WebGLProgram | null = null;
let vao: WebGLVertexArrayObject | null = null;
let mouseX = 0.54;
let mouseY = 0.52;
let targetX = 0.54;
let targetY = 0.52;
let reducedMotion = false;
let hidden = false;
let lastNow = 0;
let simTime = 3.2;
let requestSingleFrame: (() => void) | null = null;

function cloneP(p: EyeOfGodPalette): EyeOfGodPalette {
  return {
    velvet: [...p.velvet],
    white: [...p.white],
    jewelA: [...p.jewelA],
    jewelB: [...p.jewelB],
    jewelC: [...p.jewelC],
    jewelD: [...p.jewelD],
  };
}
let cur = cloneP(PALETTES[props.palette] ?? PALETTES.dark);
let tgt = cloneP(cur);
let modeIdx = fractalMeta(props.fractalId).modeIndex;

function speedFactor(): number {
  if (props.paused || reducedMotion) return 0;
  return props.speed === 'slow' ? 0.42 : props.speed === 'fast' ? 1.85 : 1.0;
}

function lerp3(a: [number, number, number], b: [number, number, number], k: number) {
  a[0] += (b[0] - a[0]) * k;
  a[1] += (b[1] - a[1]) * k;
  a[2] += (b[2] - a[2]) * k;
}

watch(() => props.palette, (value) => {
  tgt = cloneP(PALETTES[value] ?? PALETTES.dark);
  requestSingleFrame?.();
});
watch(() => props.fractalId, (value) => {
  modeIdx = fractalMeta(value).modeIndex;
  requestSingleFrame?.();
});
watch(() => [props.paused, props.speed], () => {
  requestSingleFrame?.();
});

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
  reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  hidden = document.hidden;
  cur = cloneP(PALETTES[props.palette] ?? PALETTES.dark);
  tgt = cloneP(cur);
  modeIdx = fractalMeta(props.fractalId).modeIndex;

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
  const uMode = ctx.getUniformLocation(prog, 'u_mode');
  const uVelvet = ctx.getUniformLocation(prog, 'u_velvet');
  const uWhite = ctx.getUniformLocation(prog, 'u_white');
  const uJA = ctx.getUniformLocation(prog, 'u_jA');
  const uJB = ctx.getUniformLocation(prog, 'u_jB');
  const uJC = ctx.getUniformLocation(prog, 'u_jC');
  const uJD = ctx.getUniformLocation(prog, 'u_jD');

  const resize = () => {
    if (!canvas || !gl) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 1.35) * 0.82;
    const w = Math.max(400, Math.floor(window.innerWidth * dpr));
    const h = Math.max(240, Math.floor(window.innerHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
    }
  };

  const draw = (now: number) => {
    if (!gl || !program) return;
    const dt = lastNow ? Math.min(0.05, Math.max(0, (now - lastNow) * 0.001)) : 0;
    lastNow = now;
    simTime += dt * speedFactor();

    mouseX += (targetX - mouseX) * 0.06;
    mouseY += (targetY - mouseY) * 0.06;
    const k = reducedMotion ? 1.0 : 0.14;
    lerp3(cur.velvet, tgt.velvet, k);
    lerp3(cur.white, tgt.white, k);
    lerp3(cur.jewelA, tgt.jewelA, k);
    lerp3(cur.jewelB, tgt.jewelB, k);
    lerp3(cur.jewelC, tgt.jewelC, k);
    lerp3(cur.jewelD, tgt.jewelD, k);

    gl.useProgram(program);
    gl.bindVertexArray(vao);
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uTime, simTime);
    gl.uniform2f(uMouse, mouseX, mouseY);
    gl.uniform1i(uMode, modeIdx);
    gl.uniform3fv(uVelvet, cur.velvet);
    gl.uniform3fv(uWhite, cur.white);
    gl.uniform3fv(uJA, cur.jewelA);
    gl.uniform3fv(uJB, cur.jewelB);
    gl.uniform3fv(uJC, cur.jewelC);
    gl.uniform3fv(uJD, cur.jewelD);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    if (!hidden && !reducedMotion) {
      raf = window.requestAnimationFrame(draw);
    } else {
      raf = 0;
    }
  };

  requestSingleFrame = () => {
    if (!hidden && !raf) {
      lastNow = performance.now();
      raf = window.requestAnimationFrame(draw);
    }
  };

  const onPointerMove = (event: PointerEvent) => {
    const w = Math.max(1, window.innerWidth);
    const h = Math.max(1, window.innerHeight);
    targetX = Math.min(1, Math.max(0, event.clientX / w));
    targetY = Math.min(1, Math.max(0, 1 - event.clientY / h));
  };

  const onVisibility = () => {
    hidden = document.hidden;
    if (hidden && raf) {
      window.cancelAnimationFrame(raf);
      raf = 0;
    } else if (!hidden && !raf) {
      lastNow = performance.now();
      raf = window.requestAnimationFrame(draw);
    }
  };

  resize();
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', onPointerMove, { passive: true });
  document.addEventListener('visibilitychange', onVisibility);
  lastNow = performance.now();
  raf = window.requestAnimationFrame(draw);

  onUnmounted(() => {
    requestSingleFrame = null;
    if (raf) window.cancelAnimationFrame(raf);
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
  <div class="lumen-backdrop fractal-backdrop" :class="[`is-${palette}`, { 'is-fallback': fallback, 'is-dark': palette === 'dark' }]" aria-hidden="true">
    <canvas v-if="!fallback" ref="canvasRef" class="lumen-canvas"></canvas>
  </div>
</template>
