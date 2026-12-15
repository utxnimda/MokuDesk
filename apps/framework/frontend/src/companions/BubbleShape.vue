<script setup lang="ts">
import { useId } from 'vue';
import type { BubbleStyle } from './smart';
import type { BubbleSide } from './bubble-position';

defineProps<{ shape: Exclude<BubbleStyle, 'auto'>; side?: BubbleSide }>();
const wash = useId();
// The first 146 units wrap the text. The rest are reserved for the tail.
const paths = {
  dialogue: 'M 46 3 Q 150 -1 252 3 C 288 5 298 16 298 46 C 299 102 293 137 254 143 C 232 146 212 144 192 144 Q 184 159 150 168 Q 164 156 161 145 C 102 147 64 146 38 144 C 8 141 2 126 2 92 C 2 34 8 6 46 3 Z',
  cloud: 'M 60 12 C 78 -2 120 -2 146 9 C 170 -3 216 -1 238 12 C 266 6 290 19 288 43 C 304 55 303 93 288 106 C 290 130 264 143 236 137 C 216 148 176 148 153 139 C 127 149 86 148 64 137 C 36 144 10 129 13 106 C -3 93 -3 56 13 43 C 10 19 34 6 60 12 Z',
  round: 'M 64 3 Q 150 -1 236 3 C 316 7 316 140 236 143 Q 186 146 154 145 Q 147 155 150 167 Q 130 158 124 145 L 64 143 C -16 140 -16 7 64 3 Z',
};
// The opposite side is a reflection of the outline only. Text and controls
// keep their reading direction. The cloud's trail is separate from its body.
const sidePaths = {
  dialogue: 'M 46 3 Q 150 -1 252 3 C 288 5 298 16 298 46 C 299 100 293 132 246 138 Q 243 153 258 168 Q 226 161 213 142 C 122 147 66 146 38 144 C 8 141 2 126 2 92 C 2 34 8 6 46 3 Z',
  round: 'M 64 3 Q 150 -1 236 3 C 312 7 318 122 244 140 Q 248 155 258 167 Q 235 163 216 143 Q 150 147 64 143 C -16 140 -16 7 64 3 Z',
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
