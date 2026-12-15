<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { errorMessage, host as desktopHost, type HostAdapter, type Settings } from '../core/host';
import CompanionSurface from './CompanionSurface.vue';
import { findCompanion, mergeCompanionCatalog, type CompanionCatalog, type CompanionModel } from './contracts';
import { buildCompanionHitMask } from './hit-mask';
import { useSmartSurface } from './smart-controller';
import type { SmartPet } from './smart';

const props = defineProps<{ catalog: CompanionCatalog; adapter?: HostAdapter }>();
const host = props.adapter ?? desktopHost;
const rootRef = ref<HTMLElement | null>(null);
const customModels = ref<CompanionModel[]>([]);
const mergedCatalog = computed(() => mergeCompanionCatalog(props.catalog, customModels.value));
const settings = ref<Settings | null>(null);
const failure = ref('');
const feedbackFailure = ref('');
const smartResync = ref(0);
const smart = useSmartSurface<SmartPet>(host, 'pet', e => { feedbackFailure.value=errorMessage(e); }, smartResync);
const loading = ref(true);
const visible = ref(false);
const dragging = ref(false);
const model = computed(() => settings.value ? findCompanion(mergedCatalog.value, settings.value.personalization.pet.modelId) : undefined);
const pet = computed(() => settings.value?.personalization.pet);
const disposers: Array<() => void> = [];
let disposed = false;
let request = 0;
let visibilityRevision = 0;
let readyModel: string | null = null;
let pendingReadyModel: string | null = null;
let connecting = false;
let drag: { x: number; y: number; requested: boolean } | null = null;
let hitMaskTimer: ReturnType<typeof setTimeout> | null = null;
let domObserver: MutationObserver | null = null;
const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');

function applyTheme() {
  if (!settings.value) return;
  document.documentElement.dataset.theme = settings.value.theme === 'system' ? (systemTheme.matches ? 'dark' : 'light') : settings.value.theme;
  document.documentElement.dataset.uiStyle = settings.value.uiStyle;
}

function scheduleHitMaskSync(delayMs = 40) {
  if (disposed || !host.available || !host.setCompanionHitMask) return;
  if (hitMaskTimer) clearTimeout(hitMaskTimer);
  hitMaskTimer = setTimeout(() => {
    hitMaskTimer = null;
    if (disposed || !host.available || !host.setCompanionHitMask) return;
    if (!visible.value || loading.value || failure.value || !rootRef.value) {
      void host.setCompanionHitMask(null).catch(() => {});
      return;
    }
    const mask = buildCompanionHitMask(rootRef.value);
    void host.setCompanionHitMask(mask).catch(() => {});
  }, delayMs);
}

function acceptSettings(value: Settings) {
  settings.value = value;
  applyTheme();
  scheduleHitMaskSync(60);
}
async function refresh() {
  const revision = ++request;
  try {
    const value = await host.getSettings();
    if (!disposed && revision === request) {
      settings.value = value; failure.value = ''; applyTheme();
      scheduleHitMaskSync(80);
    }
  }
  catch (error) { if (!disposed && revision === request) { failure.value = errorMessage(error); scheduleHitMaskSync(0); } }
  finally { if (!disposed && revision === request) loading.value = false; }
}
async function dismiss() { try { await host.hideCompanion(); visible.value = false; } catch (error) { failure.value = errorMessage(error); } }
function startDrag(event: PointerEvent) { drag = { x: event.clientX, y: event.clientY, requested: false }; }
async function moveDrag(event: PointerEvent) {
  if (!drag || drag.requested || Math.hypot(event.clientX - drag.x, event.clientY - drag.y) <= 5) return;
  drag.requested = true; dragging.value = true;
  try { await host.startCompanionDrag(); }
  catch (error) { if (!disposed) failure.value = '无法移动宠物：' + errorMessage(error); }
  finally { dragging.value = false; drag = null; scheduleHitMaskSync(120); }
}
function endDrag() { drag = null; dragging.value = false; }
async function reportAssetReady(modelId: string) {
  scheduleHitMaskSync(30);
  if (disposed || model.value?.id !== modelId || readyModel === modelId || pendingReadyModel === modelId) return;
  pendingReadyModel = modelId;
  await nextTick();
  if (disposed || model.value?.id !== modelId) { pendingReadyModel = null; return; }
  try {
    await host.companionReady(modelId);
    if (!disposed && model.value?.id === modelId) readyModel = modelId;
  } catch (error) { if (!disposed && model.value?.id === modelId) failure.value = '宠物就绪通知失败：' + errorMessage(error); }
  finally { if (pendingReadyModel === modelId) pendingReadyModel = null; }
}
watch(() => model.value?.id, () => { readyModel = null; scheduleHitMaskSync(80); });
watch(() => [pet.value?.size, pet.value?.actionMode, pet.value?.animated, visible.value, failure.value], () => { scheduleHitMaskSync(80); });

async function refreshCustom() {
  if (!host.available || !host.listCustomCompanions) return;
  try {
    const list = await host.listCustomCompanions();
    if (!disposed) customModels.value = Array.isArray(list) ? list : [];
  } catch { /* Preserve builtin catalog when custom read fails */ }
}
async function connect() {
  if (connecting || disposed) return;
  if (!host.available) { loading.value = false; failure.value = '独立桌面宠物需要在 MokuDesk 桌面应用中打开。'; return; }
  connecting = true; loading.value = true; failure.value = '';
  disposers.splice(0).forEach((dispose) => dispose());
  try {
    const changed = await host.subscribeSettingsChanged(() => { void refresh(); });
    if (disposed) { changed(); return; } disposers.push(changed);
    if (host.subscribeCompanionsChanged) {
      const compChanged = await host.subscribeCompanionsChanged(() => { void refreshCustom(); });
      if (disposed) { compChanged(); return; } disposers.push(compChanged);
    }
    const visibilityChanged = await host.subscribeCompanionVisibilityChanged((value) => {
      visibilityRevision++; visible.value = value;
      if (value) smartResync.value++;
      else endDrag();
      scheduleHitMaskSync(80);
    });
    if (disposed) { visibilityChanged(); return; } disposers.push(visibilityChanged);
    const revision = visibilityRevision;
    const state = await host.getCompanionState();
    if (!disposed && revision === visibilityRevision) visible.value = state.visible;
    await refreshCustom();
    await refresh();
  } catch (error) { if (!disposed) { failure.value = errorMessage(error); loading.value = false; } }
  finally { connecting = false; }
}
function onWindowResize() { scheduleHitMaskSync(60); }

onMounted(() => {
  document.documentElement.dataset.surface = 'companion';
  systemTheme.addEventListener('change', applyTheme);
  window.addEventListener('resize', onWindowResize);
  if (rootRef.value && typeof MutationObserver !== 'undefined') {
    domObserver = new MutationObserver(() => { scheduleHitMaskSync(18); });
    domObserver.observe(rootRef.value, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['src', 'data-action', 'data-playback-phase', 'data-mode', 'data-shape', 'data-side', 'data-layout', 'data-expanded', 'data-frosted'] });
  }
  void connect();
});
onUnmounted(() => {
  disposed = true; request++; endDrag();
  if (hitMaskTimer) clearTimeout(hitMaskTimer);
  domObserver?.disconnect(); domObserver = null;
  window.removeEventListener('resize', onWindowResize);
  systemTheme.removeEventListener('change', applyTheme);
  disposers.forEach((dispose) => dispose());
});
</script>

<template>
  <main v-if="mergedCatalog.models.length" ref="rootRef" class="desktop-companion" aria-label="MokuDesk 桌面宠物">
    <div v-if="failure" class="desktop-companion-message" role="alert"><strong>宠物暂时不可用</strong><p>{{ failure }}</p><div><button :disabled="loading" @click="connect">重试连接</button><button v-if="host.available" @click="dismiss">暂时收起</button></div></div>
    <div v-else-if="loading" class="desktop-companion-message" role="status">正在打开宠物…</div>
    <CompanionSurface v-else-if="model && pet && pet.enabled && pet.mode === 'desktop'" :host="host" :model="model" :settings="pet" :active="visible" :dragging="dragging" :smart="smart" @saved="acceptSettings" @drag-start="startDrag" @drag-move="moveDrag" @drag-end="endDrag" @dismiss="dismiss" @asset-ready="reportAssetReady" @smart-sync="smartResync++" />
    <div v-if="feedbackFailure" class="desktop-companion-message" role="alert">{{feedbackFailure}}</div>
  </main>
</template>
