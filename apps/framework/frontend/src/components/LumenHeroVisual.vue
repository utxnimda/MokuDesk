<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import type { CompanionAction, CompanionModel } from '../companions/contracts';

const props = defineProps<{ companion?: CompanionModel; preferredAction?: CompanionAction }>();

const reducedMotion = ref(false);
const availableActions = computed<CompanionAction[]>(() => {
  const c = props.companion;
  if (!c) return [];
  const order: CompanionAction[] = [];
  if (c.assets.thinking) order.push('thinking');
  if (c.assets.wave) order.push('wave');
  if (c.assets.walk) order.push('walk');
  if (c.assets.sleep) order.push('sleep');
  order.push('idle');
  return order;
});

function preferredIndex(): number {
  if (!props.preferredAction) return 0;
  const idx = availableActions.value.indexOf(props.preferredAction);
  return idx >= 0 ? idx : 0;
}

const activeIndex = ref(preferredIndex());

watch(() => [props.companion?.id, props.preferredAction] as const, () => {
  activeIndex.value = preferredIndex();
});

let mediaQuery: MediaQueryList | null = null;
const updateMotion = () => {
  reducedMotion.value = mediaQuery?.matches ?? false;
};

onMounted(() => {
  if (typeof window !== 'undefined' && window.matchMedia) {
    mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    updateMotion();
    mediaQuery.addEventListener?.('change', updateMotion);
  }
});
onUnmounted(() => {
  mediaQuery?.removeEventListener?.('change', updateMotion);
});

const activeAction = computed<CompanionAction>(() =>
  availableActions.value[activeIndex.value % Math.max(1, availableActions.value.length)] ?? 'idle',
);

const isVideo = computed(() => {
  if (reducedMotion.value || !props.companion) return false;
  const action = activeAction.value;
  if (action === 'idle' || action === 'sleep') return false;
  return props.companion.actionMediaTypes?.[action] === 'video';
});

const mediaSrc = computed(() => {
  const c = props.companion;
  if (!c) return '';
  if (reducedMotion.value) return c.assets.still;
  return c.assets[activeAction.value] || c.assets.idle;
});

const actionBadge = computed(() => {
  if (reducedMotion.value) return '静态';
  const action = activeAction.value;
  const custom = props.companion?.actionLabels?.[action];
  if (custom) return custom;
  return ({ thinking: 'AI 工作', wave: '挥手', idle: 'LIVE', walk: '走动', sleep: '休息' } as const)[action];
});

function cycleAction() {
  if (reducedMotion.value || availableActions.value.length <= 1) return;
  activeIndex.value = (activeIndex.value + 1) % availableActions.value.length;
}
function onVideoEnded() {
  activeIndex.value = preferredIndex();
}
</script>

<template>
  <div class="lumen-hero-visual" :class="{ 'has-companion': Boolean(companion), 'is-solo-prism': !companion }">
    <svg class="lumen-viewport-svg" viewBox="0 0 460 270" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <defs>
        <radialGradient id="lumenCoreGlow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.46" />
          <stop offset="48%" stop-color="#818cf8" stop-opacity="0.20" />
          <stop offset="100%" stop-color="#0ea5e9" stop-opacity="0" />
        </radialGradient>
        <radialGradient id="lumenCompanionAura" cx="50%" cy="52%" r="50%">
          <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.34" />
          <stop offset="55%" stop-color="#a78bfa" stop-opacity="0.16" />
          <stop offset="100%" stop-color="#38bdf8" stop-opacity="0" />
        </radialGradient>
        <linearGradient id="lumenRingGrad" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#0284c7" stop-opacity="0.95" />
          <stop offset="52%" stop-color="#6366f1" stop-opacity="0.82" />
          <stop offset="100%" stop-color="#f59e0b" stop-opacity="0.92" />
        </linearGradient>
        <linearGradient id="lumenPrismGrad" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#ffffff" stop-opacity="0.92" />
          <stop offset="46%" stop-color="#38bdf8" stop-opacity="0.56" />
          <stop offset="100%" stop-color="#6366f1" stop-opacity="0.72" />
        </linearGradient>
      </defs>

      <!-- Perspective UE5 coordinate plane -->
      <g class="lumen-svg-grid" stroke-width="0.9">
        <path d="M22 238 L126 174 M112 238 L178 174 M222 238 L234 174 M332 238 L292 174 M438 238 L352 174" />
        <path d="M54 220 H412 M84 202 H384 M112 186 H358 M132 174 H340" />
      </g>

      <!-- Holographic pedestal ellipse beneath companion (hidden when stage switch is off) -->
      <g v-if="companion" opacity="0.78">
        <circle cx="322" cy="144" r="110" fill="url(#lumenCompanionAura)" />
        <ellipse cx="322" cy="224" rx="88" ry="18" fill="url(#lumenCompanionAura)" />
        <ellipse cx="322" cy="224" rx="82" ry="15" stroke="url(#lumenRingGrad)" stroke-opacity="0.65" stroke-width="1.2" stroke-dasharray="10 5 2 5" />
      </g>

      <!-- Dynamic 3D crystal prism (automatically centers nicely when stage companion is disabled) -->
      <g :transform="companion ? undefined : 'translate(92, 0)'">
        <circle cx="138" cy="126" r="100" fill="url(#lumenCoreGlow)" />
        <g class="lumen-orbit-outer">
          <ellipse cx="138" cy="126" rx="108" ry="42" transform="rotate(-16 138 126)" stroke="url(#lumenRingGrad)" stroke-width="1.5" stroke-dasharray="14 6 3 6" />
          <circle cx="242" cy="96" r="3.6" fill="#0ea5e9" />
          <circle cx="34" cy="156" r="3" fill="#f59e0b" />
        </g>
        <g class="lumen-orbit-inner">
          <ellipse cx="138" cy="126" rx="74" ry="30" transform="rotate(22 138 126)" class="lumen-svg-inner-ring" stroke-width="1.2" />
          <circle cx="206" cy="154" r="3" fill="#6366f1" />
        </g>
        <g class="lumen-prism">
          <polygon points="138,68 180,104 164,162 112,162 96,104" fill="url(#lumenPrismGrad)" fill-opacity="0.36" class="lumen-svg-prism-stroke" stroke-width="1.45" />
          <polygon points="138,68 180,104 138,125 96,104" fill="#ffffff" fill-opacity="0.38" class="lumen-svg-facet-stroke" stroke-width="1.05" />
          <line x1="138" y1="68" x2="138" y2="162" class="lumen-svg-facet-stroke" stroke-width="1.05" />
          <circle cx="138" cy="120" r="11.5" fill="#0ea5e9" fill-opacity="0.28" stroke="#0284c7" stroke-width="1.3" />
          <circle cx="138" cy="120" r="4" fill="#ffffff" />
        </g>
      </g>

      <!-- Precision corner calibration brackets -->
      <g class="lumen-svg-brackets" stroke-width="1.35">
        <path d="M16 28 V14 H30 M430 14 H444 V28 M16 242 V256 H30 M430 256 H444 V242" />
      </g>
    </svg>

    <button
      v-if="companion"
      type="button"
      class="lumen-companion-stage"
      :title="availableActions.length > 1 ? `${companion.label} · 点击切换动作` : companion.label"
      :aria-label="availableActions.length > 1 ? `切换${companion.label}展示动作` : companion.label"
      @click="cycleAction"
    >
      <video
        v-if="isVideo"
        :src="mediaSrc"
        class="lumen-companion-media is-video"
        autoplay
        muted
        playsinline
        @ended="onVideoEnded"
        @error="onVideoEnded"
      ></video>
      <img
        v-else
        :src="mediaSrc"
        :alt="companion.label"
        class="lumen-companion-media"
        draggable="false"
      />
    </button>

    <div class="lumen-hud-tags" aria-hidden="true">
      <span v-if="companion" class="lumen-hud-pill is-companion"><i></i>{{ companion.label }} · {{ actionBadge }}</span>
      <span class="lumen-hud-pill"><i></i>LUMEN GI · WEBGL2</span>
    </div>
  </div>
</template>
