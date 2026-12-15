<script setup lang="ts">
import { computed, useId } from 'vue';
import type { BubbleStyle } from './smart';
import type { BubbleSide } from './bubble-position';

const props = withDefaults(defineProps<{
  shape: Exclude<BubbleStyle, 'auto'>;
  side?: BubbleSide;
  opacity?: number;
  frosted?: boolean;
}>(), {
  opacity: 100,
  frosted: false,
});

const wash = useId();
const sheen = useId();
const clip = useId();
const frost = useId();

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

const activePath = computed(() => (props.side && props.side !== 'center' ? sidePaths[props.shape] : paths[props.shape]));
const transform = computed(() => (props.side === 'right' ? 'translate(300 0) scale(-1 1)' : undefined));
const fillAlpha = computed(() => {
  const clamped = Math.max(35, Math.min(100, Math.round(props.opacity ?? 100))) / 100;
  // When frosted glass is enabled, preserve a slightly airier glass translucency floor while keeping legibility
  return props.frosted ? Number((clamped * 0.88).toFixed(3)) : Number(clamped.toFixed(3));
});
const strokeAlpha = computed(() => {
  const clamped = Math.max(35, Math.min(100, Math.round(props.opacity ?? 100))) / 100;
  return Number(Math.min(1, clamped * 0.72 + (props.frosted ? 0.34 : 0.24)).toFixed(3));
});
</script>

<template>
  <svg viewBox="0 0 300 170" preserveAspectRatio="none" aria-hidden="true" focusable="false" :data-frosted="frosted ? 'true' : 'false'">
    <defs>
      <linearGradient :id="wash" x2=".25" y2="1">
        <stop stop-color="var(--tint)" />
        <stop offset=".68" stop-color="var(--paper)" />
        <stop offset="1" stop-color="var(--shade)" />
      </linearGradient>
      <linearGradient v-if="frosted" :id="sheen" x1="0" y1="0" x2=".3" y2="1">
        <stop offset="0" stop-color="#ffffff" stop-opacity=".34" />
        <stop offset=".38" stop-color="#ffffff" stop-opacity=".08" />
        <stop offset=".85" stop-color="#ffffff" stop-opacity="0" />
        <stop offset="1" stop-color="#ffffff" stop-opacity=".14" />
      </linearGradient>
      <filter v-if="frosted" :id="frost" x="0" y="0" width="100%" height="100%">
        <feTurbulence type="fractalNoise" baseFrequency="0.95" numOctaves="2" stitchTiles="stitch" result="grain" />
        <feColorMatrix type="saturate" values="0" in="grain" result="mono" />
        <feComponentTransfer in="mono" result="soft">
          <feFuncA type="linear" slope="0.065" />
        </feComponentTransfer>
      </filter>
      <clipPath v-if="frosted" :id="clip">
        <path :d="activePath" :transform="transform" />
      </clipPath>
    </defs>

    <!-- Primary bubble fill with independent opacity (never fades foreground text) -->
    <g :fill="'url(#' + wash + ')'" :fill-opacity="fillAlpha" :stroke="'var(--edge)'" :stroke-opacity="strokeAlpha"
      :stroke-width="frosted ? 1.25 : 1" stroke-linejoin="round" :transform="transform">
      <path data-bubble-outline :d="activePath" vector-effect="non-scaling-stroke" />
      <template v-if="shape === 'cloud'">
        <ellipse :cx="side && side !== 'center' ? 224 : 175" cy="151" rx="7.5" ry="6" vector-effect="non-scaling-stroke" />
        <circle :cx="side && side !== 'center' ? 243 : 162" cy="161" r="4.5" vector-effect="non-scaling-stroke" />
        <circle :cx="side && side !== 'center' ? 258 : 150" cy="167" r="2" vector-effect="non-scaling-stroke" />
      </template>
    </g>

    <!-- Frosted glass optical overlays: crystalline micro-grain + top specular rim + inner frost bevel -->
    <g v-if="frosted" :clip-path="'url(#' + clip + ')'">
      <rect x="0" y="0" width="300" height="170" :fill="'url(#' + sheen + ')'" />
      <rect x="0" y="0" width="300" height="170" :filter="'url(#' + frost + ')'" />
    </g>
    <path v-if="frosted" :d="activePath" :transform="transform" fill="none"
      stroke="var(--frost-rim)" stroke-width="1" stroke-opacity="0.52" vector-effect="non-scaling-stroke" />
  </svg>
</template>

<style scoped>
svg {
  --paper: color-mix(in srgb, var(--bg) 78%, var(--surface));
  --tint: color-mix(in srgb, var(--accent) 9%, var(--paper));
  --shade: color-mix(in srgb, var(--accent) 4%, var(--paper));
  --edge: color-mix(in srgb, var(--accent) 44%, var(--control-border));
  --frost-rim: rgba(255, 255, 255, 0.72);
  overflow: visible;
  pointer-events: none;
}
svg[data-frosted="true"] {
  --paper: color-mix(in srgb, var(--surface) 82%, var(--bg));
  --tint: color-mix(in srgb, var(--accent) 14%, var(--paper));
  --shade: color-mix(in srgb, var(--accent) 7%, var(--paper));
  --edge: color-mix(in srgb, var(--accent) 52%, var(--control-border));
}
</style>
