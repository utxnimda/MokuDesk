<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import type { Appearance } from '../../../module-sdk/src/index';
import { companionOpacity, type CompanionAction, type CompanionModel } from '../companions/contracts';
import { stageVisualPreset, type StageVisual } from '../core/stage-visuals';
import StageDynamicGraphic from './StageDynamicGraphic.vue';

const props = withDefaults(defineProps<{
  companion?: CompanionModel;
  preferredAction?: CompanionAction;
  opacity?: number;
  stageVisual?: StageVisual;
  palette?: Appearance;
}>(), {
  opacity: 100,
  stageVisual: 'orbit',
  palette: 'ocean',
});

const reducedMotion = ref(false);
const miniCorner = ref<'top-left' | 'top-right'>('top-left');
const stageOpacity = computed(() => companionOpacity(props.opacity ?? 100) / 100);
const visualMeta = computed(() => stageVisualPreset(props.stageVisual));

const availableActions = computed<CompanionAction[]>(() => {
  const c = props.companion;
  if (!c) return [];
  const order: CompanionAction[] = [];
  if (c.assets.thinking) order.push('thinking');
  if (c.assets.eat) order.push('eat');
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
  return ({ thinking: '用电脑', eat: '吃饭', wave: '挥手', idle: 'LIVE', walk: '走动', sleep: '休息' } as const)[action];
});

/**
 * Sample actual character alpha pixels on a tiny 32x32 offscreen canvas to pick
 * whichever upper corner (top-left vs top-right) has LESS occlusion with the pet.
 */
function detectUnobstructedCorner(event: Event) {
  if (typeof document === 'undefined') return;
  const el = event.currentTarget as HTMLImageElement | HTMLVideoElement | null;
  if (!el) return;
  const natW = el instanceof HTMLVideoElement ? el.videoWidth : el.naturalWidth;
  const natH = el instanceof HTMLVideoElement ? el.videoHeight : el.naturalHeight;
  if (!natW || !natH) return;
  try {
    const size = 32;
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (!ctx) return;
    ctx.clearRect(0, 0, size, size);
    ctx.drawImage(el, 0, 0, size, size);
    const data = ctx.getImageData(0, 0, size, size).data;
    let leftMass = 0;
    let rightMass = 0;
    // Compare upper-left [0..13, 0..16] vs upper-right [18..31, 0..16], weighted stronger near outer corners
    for (let y = 0; y < 17; y++) {
      const yWeight = 1 + (17 - y) / 17;
      for (let x = 0; x < 14; x++) {
        const a = data[(y * size + x) * 4 + 3];
        if (a >= 24) leftMass += (a / 255) * yWeight * (1 + (14 - x) / 14);
      }
      for (let x = 18; x < 32; x++) {
        const a = data[(y * size + x) * 4 + 3];
        if (a >= 24) rightMass += (a / 255) * yWeight * (1 + (x - 17) / 14);
      }
    }
    miniCorner.value = leftMass <= rightMass ? 'top-left' : 'top-right';
  } catch {
    miniCorner.value = 'top-left';
  }
}

function cycleAction() {
  if (reducedMotion.value || availableActions.value.length <= 1) return;
  activeIndex.value = (activeIndex.value + 1) % availableActions.value.length;
}
function onVideoEnded() {
  activeIndex.value = preferredIndex();
}
</script>

<template>
  <div class="lumen-hero-visual" :class="{ 'has-companion': Boolean(companion), 'is-solo-graphic': !companion }">
    <div class="lumen-viewport-frame">
      <svg class="lumen-viewport-svg" viewBox="0 0 460 270" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <defs>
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
        </defs>

        <!-- Perspective UE5 coordinate plane -->
        <g class="lumen-svg-grid" stroke-width="0.9">
          <path d="M22 238 L126 174 M112 238 L178 174 M222 238 L234 174 M332 238 L292 174 M438 238 L352 174" />
          <path d="M54 220 H412 M84 202 H384 M112 186 H358 M132 174 H340" />
        </g>

        <!-- Centered holographic pedestal beneath companion -->
        <g v-if="companion" opacity="0.82">
          <circle cx="230" cy="140" r="118" fill="url(#lumenCompanionAura)" />
          <ellipse cx="230" cy="224" rx="102" ry="20" fill="url(#lumenCompanionAura)" />
          <ellipse cx="230" cy="224" rx="94" ry="16" stroke="url(#lumenRingGrad)" stroke-opacity="0.68" stroke-width="1.25" stroke-dasharray="10 5 2 5" />
        </g>

        <!-- Precision corner calibration brackets -->
        <g class="lumen-svg-brackets" stroke-width="1.35">
          <path d="M16 28 V14 H30 M430 14 H444 V28 M16 242 V256 H30 M430 256 H444 V242" />
        </g>
      </svg>

      <!-- When companion is OFF: dynamic graphic owns the full hero viewport -->
      <div v-if="!companion" class="lumen-hero-graphic-stage" :data-visual="stageVisual">
        <StageDynamicGraphic :visual="stageVisual" :palette="palette" mode="hero" />
      </div>

      <!-- When companion is ON: miniature dynamic graphic docks in the unobstructed upper corner -->
      <div
        v-else
        class="lumen-mini-graphic"
        :class="`is-${miniCorner}`"
        :data-corner="miniCorner"
        :data-visual="stageVisual"
        aria-hidden="true"
      >
        <StageDynamicGraphic :visual="stageVisual" :palette="palette" mode="mini" />
      </div>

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
          crossorigin="anonymous"
          class="lumen-companion-media is-video"
          :style="{ opacity: stageOpacity }"
          autoplay
          muted
          playsinline
          @loadeddata="detectUnobstructedCorner"
          @ended="onVideoEnded"
          @error="onVideoEnded"
        ></video>
        <img
          v-else
          :src="mediaSrc"
          crossorigin="anonymous"
          :alt="companion.label"
          class="lumen-companion-media"
          :style="{ opacity: stageOpacity }"
          draggable="false"
          @load="detectUnobstructedCorner"
        />
      </button>
    </div>

    <div class="lumen-hud-tags" aria-hidden="true">
      <span v-if="companion" class="lumen-hud-pill is-companion"><i></i>{{ companion.label }} · {{ actionBadge }}</span>
      <span class="lumen-hud-pill"><i></i>{{ visualMeta.code }}</span>
    </div>
  </div>
</template>
