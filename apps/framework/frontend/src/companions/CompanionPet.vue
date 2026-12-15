<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch } from 'vue';
import { Compass, Hand, MoreHorizontal, Pause, Play, MessageCircle } from '@lucide/vue';
import PetBubble from './PetBubble.vue';
import type { SmartPet, SmartAction } from './smart';
import { companionActionDuration, companionActionMedia, companionExtraActions, companionFrame, companionOpacity, companionPrimaryAction, companionSelectedAction, companionSize, type CompanionAction, type CompanionMenuRequest, type CompanionModel, type CompanionTransientAction } from './contracts';
import { createCompanionPlayback, type CompanionPlaybackFrame } from './playback';

const props = withDefaults(defineProps<{
  model: CompanionModel;
  smart?: SmartPet | null;
  size: number;
  opacity?: number;
  animated: boolean;
  actionMode?: CompanionAction;
  active?: boolean;
  reducedMotion?: boolean;
  dragging?: boolean;
}>(), { opacity: 100, actionMode: 'idle', active: true, reducedMotion: false, dragging: false });
const emit = defineEmits<{
  smartAction: [action: SmartAction];
  dragStart: [event: PointerEvent];
  dragMove: [event: PointerEvent];
  dragEnd: [event: PointerEvent];
  dismiss: [];
  assetReady: [modelId: string];
  animatedChange: [animated: boolean];
  menu: [request: CompanionMenuRequest];
}>();

const systemReducedMotion = ref(false);
const pageHidden = ref(false);
const bubble = ref('');
const canAnimate = computed(() => props.active && !props.reducedMotion && !systemReducedMotion.value && !pageHidden.value);
const allowAnimation = computed(() => props.animated && canAnimate.value);
const extraActions = computed(() => companionExtraActions(props.model));
const primaryAction = computed(() => companionPrimaryAction(props.model));
const selectedAction = computed(() => companionSelectedAction(props.model,
  props.actionMode==='idle' && props.smart?.thinking ? 'thinking' : props.actionMode));
const labels = { still: '静静陪伴', sleep: '休息中', walk: '活动一下', wave: '挥手', thinking: '托腮思考', eat: '吃饭', idle: '陪伴中' };
function actionLabel(action: CompanionAction | 'still'): string {
  if (action === 'still') return labels.still;
  return props.model.actionLabels?.[action] ?? labels[action];
}
const video = ref<HTMLVideoElement | null>(null);
const avatar = ref<HTMLButtonElement | null>(null);
const speech = ref<InstanceType<typeof PetBubble> | null>(null);
const interactions = computed(() => extraActions.value
  .filter((action): action is CompanionTransientAction => action !== 'sleep')
  .map(action => ({ action, label: props.model.actionLabels?.[action] ?? (action === 'thinking' ? '思考' : labels[action]) })));
const frame = shallowRef<CompanionPlaybackFrame>({ generation: 0, modelId: props.model.id, ...companionFrame(props.model, 'idle', allowAnimation.value), media: 'image', phase: 'loading' });
function releaseVideo() { const current = video.value; if (current) { current.pause(); current.removeAttribute('src'); current.load(); } }
const playback = createCompanionPlayback((value) => {
  if (value.generation !== frame.value.generation) releaseVideo();
  frame.value = value;
}, showSelectedMode);
const source = computed(() => frame.value.source);
const detailId = useId();
const status = computed(() => frame.value.phase === 'failed' ? '资源加载失败' : frame.value.phase !== 'playing' && frame.value.action !== 'idle' && frame.value.action !== 'still' ? '正在准备动作' : actionLabel(frame.value.action));
const interactionHint = computed(() => props.smart ? '点击聊天，拖动可移动' :
  primaryAction.value && allowAnimation.value ? `点击${actionLabel(primaryAction.value)}，可拖动` : '可拖动');
const dimensions = computed(() => {
  const op = companionOpacity(props.opacity);
  const ratio = op / 100;
  // Compensate mild vibrance & contrast loss when rendering semi-transparently over complex wallpapers/windows
  const deficit = 1 - ratio;
  const saturate = (1 + deficit * 0.24).toFixed(3);
  const contrast = (1 + deficit * 0.08).toFixed(3);
  return {
    '--pet-size': companionSize(props.size) + 'px',
    '--pet-width': Math.max(props.smart ? 436 : 296, companionSize(props.size) + 80) + 'px',
    '--pet-opacity': String(ratio),
    '--pet-saturate': saturate,
    '--pet-contrast': contrast,
  };
});
const greetings = ['我在这里，慢慢来。', '今天也给自己留一点空间。', '一起把小事做好。'];
let greetingIndex = 0;
let bubbleTimer: ReturnType<typeof setTimeout> | undefined;
let preference: MediaQueryList | undefined;
let pointer: { id: number; x: number; y: number; moved: boolean } | null = null;
let suppressClickUntil = 0;
let oneShotGeneration: number | undefined;
watch(()=>props.smart?.wave,(id)=>{
  if(id && props.actionMode==='idle' && props.active){
    playAction('wave');
    oneShotGeneration=undefined;
  }
},{flush:'post'});

function clearBubble() { clearTimeout(bubbleTimer); bubbleTimer = undefined; bubble.value = ''; }
function say(text: string) {
  clearTimeout(bubbleTimer);
  bubble.value = text;
  if (props.active && !pageHidden.value) bubbleTimer = setTimeout(() => { bubble.value = ''; }, 3200);
}
function showSelectedMode() {
  oneShotGeneration = undefined;
  clearBubble();
  playback.select(props.model, selectedAction.value, allowAnimation.value);
}
function playAction(action: CompanionTransientAction) {
  const durationMs = companionActionDuration(props.model, action);
  if (!allowAnimation.value || !extraActions.value.includes(action) || durationMs === undefined) return;
  clearBubble();
  playback.play({ modelId: props.model.id, action, source: props.model.assets[action]!, idle: props.model.assets.idle,
    media: companionActionMedia(props.model, action), durationMs });
  oneShotGeneration = playback.current?.generation;
}
function togglePause() { if (canAnimate.value) emit('animatedChange', !props.animated); }
function requestMenu(point?: { x: number; y: number }, anchor: HTMLElement | null = avatar.value) {
  const rect = anchor?.getBoundingClientRect();
  emit('menu', { x: point?.x ?? rect?.left ?? 0, y: point?.y ?? rect?.bottom ?? 0, canAnimate: canAnimate.value });
}
function onContextMenu(event: MouseEvent) { requestMenu(event.clientX || event.clientY ? { x: event.clientX, y: event.clientY } : undefined); }
function onMenuButton(event: MouseEvent) { requestMenu(undefined, event.currentTarget as HTMLElement); }
function onMenuKey(event: KeyboardEvent) {
  if (event.key !== 'ContextMenu' && !(event.key === 'F10' && event.shiftKey)) return;
  event.preventDefault(); event.stopPropagation(); requestMenu();
}
function onAvatarClick(event: MouseEvent) {
  if (event.button !== 0 || props.dragging || (event.detail > 0 && performance.now() < suppressClickUntil)) return;
  if (primaryAction.value) playAction(primaryAction.value);
  if (props.smart) speech.value?.open('chat');
}
function eventIdentity(event: Event) {
  const target = event.currentTarget as HTMLImageElement | HTMLVideoElement;
  return { target, generation: Number(target.dataset.playback), source: target.dataset.source ?? '' };
}
async function onMediaLoaded(event: Event) {
  const current = eventIdentity(event);
  if (!playback.loaded(current.generation, current.source)) return;
  if (frame.value.media === 'video') {
    try {
      const element = current.target as HTMLVideoElement;
      element.currentTime = 0;
      await element.play();
      if (!playback.started(current.generation, current.source)) return;
    } catch {
      playback.failed(current.generation, current.source, '动作视频无法播放，请重新点击动作或切换角色。');
      return;
    }
  }
  emit('assetReady', frame.value.modelId);
  if (oneShotGeneration === current.generation) {
    if (frame.value.action === 'wave') say(greetings[greetingIndex++ % greetings.length]);
    else if (frame.value.action === 'walk') say('活动一下，马上回来。');
  }
}
function onMediaError(event: Event) { const current = eventIdentity(event); playback.failed(current.generation, current.source); }
function onVideoEnded(event: Event) { const current = eventIdentity(event); playback.ended(current.generation, current.source); }
function onPointerDown(event: PointerEvent) {
  if (event.button !== 0) return;
  pointer = { id: event.pointerId, x: event.clientX, y: event.clientY, moved: false };
  (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  emit('dragStart', event);
}
function onPointerMove(event: PointerEvent) {
  if (!pointer || pointer.id !== event.pointerId) return;
  if (Math.hypot(event.clientX - pointer.x, event.clientY - pointer.y) > 5) pointer.moved = true;
  emit('dragMove', event);
}
function onPointerEnd(event: PointerEvent) {
  if (!pointer || pointer.id !== event.pointerId) return;
  if (pointer.moved) suppressClickUntil = performance.now() + 350;
  pointer = null;
  const target = event.currentTarget as HTMLElement;
  if (target.hasPointerCapture(event.pointerId)) target.releasePointerCapture(event.pointerId);
  emit('dragEnd', event);
}
function updateVisibility() { pageHidden.value = document.hidden; }
function updateMotion() { systemReducedMotion.value = preference?.matches ?? false; }
watch(() => props.model, () => { playback.cancel(); showSelectedMode(); }, { deep: true, flush: 'sync' });
watch([allowAnimation, selectedAction], showSelectedMode, { immediate: true, flush: 'sync' });
onMounted(() => {
  preference = window.matchMedia('(prefers-reduced-motion: reduce)');
  updateMotion(); updateVisibility();
  preference.addEventListener('change', updateMotion);
  document.addEventListener('visibilitychange', updateVisibility);
});
onBeforeUnmount(() => { playback.dispose(); releaseVideo(); clearBubble(); pointer = null; preference?.removeEventListener('change', updateMotion); document.removeEventListener('visibilitychange', updateVisibility); });
</script>

<template>
  <div class="companion-pet" :class="{ 'is-dragging': dragging, 'is-resting': selectedAction === 'sleep' }" :style="dimensions" :data-action="frame.action" :data-playback-phase="frame.phase" @contextmenu.prevent.stop="onContextMenu" @keydown="onMenuKey">
    <svg v-if="model.enhanceLines" width="0" height="0" style="position:absolute" aria-hidden="true">
      <defs>
        <filter :id="detailId" color-interpolation-filters="sRGB" x="0%" y="0%" width="100%" height="100%">
          <!-- Keep the source alpha and fade the detail pass on translucent strands. -->
          <feConvolveMatrix order="3" kernelMatrix="0 -0.065 0 -0.065 1.26 -0.065 0 -0.065 0" preserveAlpha="true" />
          <feComposite operator="atop" in2="SourceGraphic" />
        </filter>
      </defs>
    </svg>
    <PetBubble v-if="smart" :key="model.id" ref="speech" :smart="smart" :active="active" :greeting="bubble" :dragging="dragging"
      :actions="interactions" :can-play="allowAnimation" @play="playAction" @smart-action="emit('smartAction', $event)"
      @dismiss="avatar?.focus({ preventScroll: true })" />
    <div v-else-if="bubble" class="companion-bubble" role="status">{{ bubble }}</div>
    <button ref="avatar" class="companion-avatar" :aria-label="model.label + '，' + status + '；' + interactionHint" :title="model.label + ' · ' + interactionHint" @pointerdown="onPointerDown" @pointermove="onPointerMove" @pointerup="onPointerEnd" @pointercancel="onPointerEnd" @click="onAvatarClick">
      <span v-if="frame.phase === 'failed'" class="companion-image-error" role="alert">{{ frame.error }}</span>
      <video v-else-if="frame.media === 'video'" :key="frame.generation" ref="video" :src="source" crossorigin="anonymous" :aria-label="model.label + ' · ' + labels[frame.action]" :data-playback="frame.generation" :data-source="source" muted playsinline preload="auto" @loadeddata="onMediaLoaded" @ended="onVideoEnded" @error="onMediaError" />
      <img v-else :key="frame.generation" :src="source" :style="model.enhanceLines ? { filter: `url(#${detailId})` } : undefined"
        crossorigin="anonymous" :alt="model.label" :data-playback="frame.generation" :data-source="source" draggable="false" decoding="async" @load="onMediaLoaded" @error="onMediaError" />
    </button>
    <div class="companion-toolbar" role="group" :aria-label="model.label + '的互动'">
      <template v-if="smart">
        <button class="shortcut" aria-label="聊一聊" title="聊一聊" :aria-pressed="speech?.mode === 'chat'" @click="speech?.open('chat')"><MessageCircle :size="14" />聊天</button>
        <button v-if="interactions.length" class="shortcut" aria-label="互动" title="互动" :aria-pressed="speech?.mode === 'interact'" @click="speech?.open('interact')"><Hand :size="14" />互动</button>
        <button class="shortcut" aria-label="外出见闻" title="外出见闻" :aria-pressed="speech?.mode === 'feed'" @click="speech?.open('feed')"><Compass :size="14" />见闻</button>
        <span class="companion-control-separator" aria-hidden="true"></span>
      </template>
      <button :aria-label="animated ? '暂停宠物动画' : '继续宠物动画'" :title="animated ? '暂停动画' : '播放动画'" :aria-pressed="!animated" :disabled="!canAnimate" @click="togglePause"><Pause v-if="animated" :size="14" /><Play v-else :size="14" /></button>
      <button aria-label="宠物菜单" title="更多" @click="onMenuButton"><MoreHorizontal :size="14" /></button>
    </div>
  </div>
</template>

<style scoped>
.companion-toolbar button.shortcut {
  display: flex; gap: 4px; padding: 0 8px; font-size: 12px; font-weight: 500;
  width: max-content; border-radius: 16px; white-space: nowrap;
}
.companion-toolbar button.shortcut svg { color: var(--accent); }
.companion-avatar video { width: var(--pet-size); height: var(--pet-size); min-width: 0; min-height: 0; display: block; object-fit: contain; object-position: center bottom; pointer-events: none; }
</style>
