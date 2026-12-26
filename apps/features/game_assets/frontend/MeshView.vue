<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';

const props = defineProps<{ lines: number[] }>();
const canvas = ref<HTMLCanvasElement>();
let points = new Float32Array();
let yaw = 0, pitch = 0, zoom = 1;
let frame = 0;
let resize: ResizeObserver;
let theme: MutationObserver;

function reset() {
  yaw = -0.38;
  pitch = 0.21;
  zoom = 1;
  schedule();
}

watch(() => props.lines, (lines) => {
  const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < lines.length; i++) {
    const axis = i % 3;
    min[axis] = Math.min(min[axis], lines[i]);
    max[axis] = Math.max(max[axis], lines[i]);
  }
  const center = min.map((v, i) => (v + max[i]) / 2);
  const span = Math.max(...max.map((v, i) => v - min[i])) || 1;
  points = Float32Array.from(lines, (v, i) => (v - center[i % 3]) / span);
  reset();
}, { immediate: true });

function schedule() {
  if (!frame) frame = requestAnimationFrame(draw);
}

function draw() {
  frame = 0;
  const el = canvas.value;
  const ctx = el?.getContext('2d');
  if (!el || !ctx || !el.clientWidth || !el.clientHeight) return;
  const dpr = Math.min(devicePixelRatio, 2);
  const w = el.clientWidth, h = el.clientHeight;
  el.width = Math.round(w * dpr);
  el.height = Math.round(h * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, el.width / 2, el.height / 2);
  const scale = Math.min(w, h) * 0.82 * zoom;
  const sy = Math.sin(yaw), cy = Math.cos(yaw), sp = Math.sin(pitch), cp = Math.cos(pitch);
  const near = new Path2D(), far = new Path2D(), joints = new Path2D();
  for (let i = 0; i < points.length; i += 6) {
    const x = points[i], y = points[i + 1], z = points[i + 2];
    const u = points[i + 3], v = points[i + 4], t = points[i + 5];
    const depth = z * cy - x * sy;
    const path = depth * cp + y * sp > 0 ? near : far;
    const ax = (x * cy + z * sy) * scale, ay = (depth * sp - y * cp) * scale;
    const bx = (u * cy + t * sy) * scale, by = ((t * cy - u * sy) * sp - v * cp) * scale;
    path.moveTo(ax, ay);
    path.lineTo(bx, by);
    if (points.length <= 1200) {
      joints.moveTo(ax + 2, ay);
      joints.arc(ax, ay, 2, 0, 2 * Math.PI);
      joints.moveTo(bx + 2, by);
      joints.arc(bx, by, 2, 0, 2 * Math.PI);
    }
  }
  ctx.strokeStyle = getComputedStyle(el).color;
  ctx.lineWidth = points.length > 6000 ? 0.8 : 1.25;
  ctx.globalAlpha = 0.38;
  ctx.stroke(far);
  ctx.globalAlpha = 0.94;
  ctx.stroke(near);
  ctx.fillStyle = ctx.strokeStyle;
  ctx.fill(joints);
}

function rotate(dx: number, dy: number) {
  yaw += dx * 0.012;
  pitch = Math.max(-Math.PI / 2, Math.min(Math.PI / 2, pitch + dy * 0.012));
  schedule();
}

function magnify(factor: number) {
  zoom = Math.min(8, Math.max(0.25, zoom * factor));
  schedule();
}

onMounted(() => {
  resize = new ResizeObserver(schedule);
  resize.observe(canvas.value!);
  theme = new MutationObserver(schedule);
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
});
onUnmounted(() => {
  resize.disconnect();
  theme.disconnect();
  cancelAnimationFrame(frame);
});
</script>

<template>
  <div class="mesh">
    <canvas ref="canvas" tabindex="0" aria-label="模型线框，方向键旋转，加减键缩放"
      @pointerdown="canvas?.setPointerCapture($event.pointerId)"
      @pointermove="canvas?.hasPointerCapture($event.pointerId) && rotate($event.movementX, $event.movementY)"
      @wheel.prevent="magnify(Math.exp(-$event.deltaY * 0.0015))" @dblclick="reset"
      @keydown.left.prevent="rotate(-12, 0)" @keydown.right.prevent="rotate(12, 0)"
      @keydown.up.prevent="rotate(0, -12)" @keydown.down.prevent="rotate(0, 12)"
      @keydown.+.prevent="magnify(1.15)" @keydown.-.prevent="magnify(1 / 1.15)" />
    <div class="mesh-tools">
      拖动旋转 · 滚轮缩放
      <button type="button" @click="reset">重置视角</button>
    </div>
  </div>
</template>

<style scoped>
.mesh {
  width: 100%;
  border-radius: 10px;
  background: radial-gradient(circle, var(--accent-soft), transparent 74%), var(--surface-soft);
}
.mesh canvas {
  display: block;
  width: 100%;
  height: clamp(190px, 33vh, 460px);
  color: var(--accent);
  touch-action: none;
  cursor: grab;
}
.mesh canvas:active { cursor: grabbing; }
.mesh-tools {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  color: var(--muted);
  font-size: 12px;
}
.mesh-tools button {
  color: var(--text);
  background: var(--surface);
  border: 1px solid var(--control-border);
  border-radius: 6px;
  font: inherit;
  padding: 4px 8px;
  cursor: pointer;
}
.mesh-tools button:hover { border-color: var(--accent); }
</style>
