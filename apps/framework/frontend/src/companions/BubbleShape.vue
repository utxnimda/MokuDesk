<script setup lang="ts">
import { useId } from 'vue';
import type { BubbleStyle } from './smart';
import type { BubbleSide } from './bubble-position';

defineProps<{ shape: Exclude<BubbleStyle, 'auto'>; side?: BubbleSide }>();
const wash = useId();
// The first 146 units wrap the text. The rest are reserved for the tail.
const paths = {
  dialogue: 'M 149 2 C 234 0 297 8 298 69 C 299 119 270 139 192 144 Q 184 159 150 168 Q 164 156 161 145 C 51 148 1 137 2 78 C 3 19 45 5 149 2 Z',
  cloud: 'M 66 16 C 82 -1 122 -2 144 10 C 166 -3 213 0 228 16 C 258 8 286 23 284 45 C 304 56 302 92 285 103 C 287 128 256 141 230 133 C 214 147 175 147 154 137 C 129 149 88 147 72 133 C 42 142 10 125 15 104 C -2 92 -3 59 15 45 C 11 23 42 9 66 16 Z',
  round: 'M 77 3 Q 150 -1 223 3 C 324 8 323 139 223 143 Q 183 146 154 145 Q 147 155 150 167 Q 130 158 124 145 L 77 143 C -23 139 -24 8 77 3 Z',
};
// The opposite side is a reflection of the outline only. Text and controls
// keep their reading direction. The cloud's trail is separate from its body.
const sidePaths = {
  dialogue: 'M 149 2 C 234 0 297 8 298 69 Q 299 118 244 135 Q 243 152 258 168 Q 226 161 213 141 C 78 155 1 142 2 78 C 3 19 45 5 149 2 Z',
  round: 'M 77 3 Q 150 -1 223 3 C 317 8 323 122 242 140 Q 248 155 258 167 Q 235 163 216 143 Q 150 147 77 143 C -23 139 -24 8 77 3 Z',
  cloud: paths.cloud,
};
</script>

<template>
  <svg viewBox="0 0 300 170" preserveAspectRatio="none" aria-hidden="true" focusable="false">
    <defs>
      <linearGradient :id="wash" x2=".25" y2="1">
        <stop stop-color="var(--tint)" />
        <stop offset=".7" stop-color="var(--paper)" />
        <stop offset="1" stop-color="var(--shade)" />
      </linearGradient>
    </defs>
    <g :fill="'url(#' + wash + ')'" stroke="var(--edge)" stroke-linejoin="round"
      :transform="side === 'right' ? 'translate(300 0) scale(-1 1)' : undefined">
      <path :d="side && side !== 'center' ? sidePaths[shape] : paths[shape]" vector-effect="non-scaling-stroke" />
      <template v-if="shape === 'cloud'">
        <ellipse :cx="side && side !== 'center' ? 224 : 175" cy="151" rx="7.5" ry="6" vector-effect="non-scaling-stroke" />
        <circle :cx="side && side !== 'center' ? 243 : 162" cy="161" r="4.5" vector-effect="non-scaling-stroke" />
        <circle :cx="side && side !== 'center' ? 258 : 150" cy="167" r="2" vector-effect="non-scaling-stroke" />
      </template>
    </g>
  </svg>
</template>

<style scoped>
svg {
  --paper: color-mix(in srgb, var(--bg) 78%, var(--surface));
  --tint: color-mix(in srgb, var(--accent) 9%, var(--paper));
  --shade: color-mix(in srgb, var(--accent) 4%, var(--paper));
  --edge: color-mix(in srgb, var(--accent) 44%, var(--control-border));
  overflow: visible;
  pointer-events: none;
}
</style>
