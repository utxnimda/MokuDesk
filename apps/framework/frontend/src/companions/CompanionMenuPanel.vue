<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { AppWindow, EyeOff, Monitor, Pause, Pin, Play, X } from '@lucide/vue';
import type { PetSettings } from '../core/personalization';
import { companionOpacity, type CompanionModel } from './contracts';
import { companionMenu, PET_OPACITY_MAX, PET_OPACITY_MIN, type CompanionMenuChoice, type CompanionMenuEntry } from './menu';

const props = withDefaults(defineProps<{
  model: CompanionModel;
  settings: PetSettings;
  canAnimate: boolean;
  desktopAvailable?: boolean;
  busy?: boolean;
  error?: string;
}>(), { desktopAvailable: true, busy: false, error: '' });
const emit = defineEmits<{ select: [choice: CompanionMenuChoice]; close: [] }>();
type MenuItem = Extract<CompanionMenuEntry, { kind: 'item' }>;
const element = ref<HTMLElement | null>(null);
const flatten = (entries: CompanionMenuEntry[]): MenuItem[] => entries.flatMap((entry) =>
  entry.kind === 'item' ? [entry] : entry.kind === 'group' ? flatten(entry.items) : []);
const entries = computed(() => flatten(companionMenu(props.model, props.settings, props.canAnimate)));
const animation = computed(() => entries.value.find((entry) => entry.id === 'toggle-animation'));
const positions = computed(() => entries.value.filter((entry) => entry.id.startsWith('mode:')));
const actions = computed(() => entries.value.filter((entry) => entry.id.startsWith('action:')));
const sizes = computed(() => entries.value.filter((entry) => entry.id.startsWith('size:')));
const top = computed(() => entries.value.find((entry) => entry.id === 'toggle-top'));
const footer = computed(() => entries.value.filter((entry) => entry.id === 'hide' || entry.id === 'open-app'));
const status = computed(() => props.busy ? '正在更新…' : !props.canAnimate ? '静态陪伴' : props.settings.animated ? '正在陪伴' : '动画已暂停');

const draggingOpacity = ref(false);
const draftOpacity = ref(companionOpacity(props.settings.opacity));
watch(() => props.settings.opacity, (value) => {
  if (!draggingOpacity.value) draftOpacity.value = companionOpacity(value);
});
const opacityPercent = computed(() =>
  ((draftOpacity.value - PET_OPACITY_MIN) / (PET_OPACITY_MAX - PET_OPACITY_MIN)) * 100,
);
let opacityTimer: ReturnType<typeof setTimeout> | undefined;
let lastEmittedOpacity = companionOpacity(props.settings.opacity);
let disposed = false;

function emitOpacity(value: number, force = false) {
  const next = companionOpacity(value);
  if (!force && next === lastEmittedOpacity) return;
  lastEmittedOpacity = next;
  emit('select', `opacity:${next}`);
}
function onOpacityInput(event: Event) {
  if (props.busy) return;
  draggingOpacity.value = true;
  const next = companionOpacity(Number((event.target as HTMLInputElement).value));
  draftOpacity.value = next;
  if (opacityTimer) return;
  opacityTimer = setTimeout(() => {
    opacityTimer = undefined;
    if (!disposed) emitOpacity(draftOpacity.value);
  }, 55);
}
function onOpacityCommit(event: Event) {
  draggingOpacity.value = false;
  if (opacityTimer) { clearTimeout(opacityTimer); opacityTimer = undefined; }
  if (props.busy) return;
  const next = companionOpacity(Number((event.target as HTMLInputElement).value));
  draftOpacity.value = next;
  emitOpacity(next, next !== props.settings.opacity);
}

function disabled(entry: MenuItem) {
  return props.busy || entry.enabled === false
    || (!props.desktopAvailable && ['mode:desktop', 'toggle-top', 'open-app'].includes(entry.id));
}
function select(entry: MenuItem) { if (!disabled(entry)) emit('select', entry.id); }
function tabIndex(entry: MenuItem, group: MenuItem[]) {
  const enabled = group.filter((item) => !disabled(item));
  return (enabled.find((item) => item.checked) ?? enabled[0])?.id === entry.id ? 0 : -1;
}
function focusable() {
  return [...element.value?.querySelectorAll<HTMLElement>('button:not(:disabled):not([tabindex="-1"]), input[type="range"]:not(:disabled)') ?? []];
}
function key(event: KeyboardEvent) {
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); emit('close'); return; }
  if (event.target instanceof HTMLInputElement && event.target.type === 'range') {
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  }
  const target = event.target instanceof Element ? event.target.closest('button') : null;
  const group = target?.closest('[role="radiogroup"]');
  if (group && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) {
    event.preventDefault(); event.stopPropagation();
    const options = [...group.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')];
    if (!options.length) return;
    const index = options.indexOf(target as HTMLButtonElement);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? options.length - 1
      : (index + (['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 1) + options.length) % options.length;
    options[next].focus(); options[next].click();
    return;
  }
  if (!['Tab', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
  event.preventDefault(); event.stopPropagation();
  const options = focusable();
  if (!options.length) { element.value?.focus(); return; }
  const index = options.indexOf(document.activeElement as HTMLElement);
  const backwards = event.key === 'ArrowUp' || (event.key === 'Tab' && event.shiftKey);
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? options.length - 1
    : index < 0 ? (backwards ? options.length - 1 : 0) : (index + (backwards ? -1 : 1) + options.length) % options.length;
  options[next].focus();
}
onMounted(async () => {
  await nextTick();
  if (disposed) return;
  element.value?.focus();
});
onUnmounted(() => {
  disposed = true;
  if (opacityTimer) { clearTimeout(opacityTimer); opacityTimer = undefined; }
});
</script>

<template>
  <div ref="element" class="pet-menu-panel" role="dialog" :aria-label="`${model.label}的宠物菜单`" aria-modal="true" :aria-busy="busy" tabindex="-1" @keydown="key" @pointerdown.stop @click.stop @contextmenu.prevent.stop>
    <div class="pet-menu-card">
      <header class="pet-menu-header">
        <div class="pet-menu-avatar"><img :src="model.assets.still" alt="" draggable="false" /></div>
        <div class="pet-menu-identity"><strong>{{ model.label }}</strong><span aria-live="polite"><i :class="{ 'is-playing': settings.animated && canAnimate }" aria-hidden="true" />{{ status }}</span></div>
        <button type="button" class="pet-menu-close" aria-label="关闭宠物菜单" @click="emit('close')"><X :size="16" aria-hidden="true" /></button>
      </header>
      <div class="pet-menu-content">
        <slot />
        <button v-if="animation" type="button" class="pet-menu-play" :data-choice="animation.id" :disabled="disabled(animation)" @click="select(animation)">
          <Pause v-if="settings.animated" :size="16" aria-hidden="true" /><Play v-else :size="16" aria-hidden="true" />{{ animation.label }}
        </button>
        <section class="pet-menu-section">
          <h3>显示位置</h3>
          <div class="pet-menu-segment" role="radiogroup" aria-label="显示位置">
            <button v-for="entry in positions" :key="entry.id" type="button" role="radio" :data-choice="entry.id" :aria-checked="entry.checked" :tabindex="tabIndex(entry, positions)" :disabled="disabled(entry)" :title="entry.id === 'mode:desktop' && !desktopAvailable ? '桌面版中可用' : undefined" @click="select(entry)">
              <Monitor v-if="entry.id === 'mode:desktop'" :size="14" aria-hidden="true" /><AppWindow v-else :size="14" aria-hidden="true" />{{ entry.label }}
            </button>
          </div>
        </section>
        <section class="pet-menu-section">
          <h3>动作模式</h3>
          <div class="pet-menu-chips" role="radiogroup" aria-label="动作模式">
            <button v-for="entry in actions" :key="entry.id" type="button" role="radio" :data-choice="entry.id" :aria-checked="entry.checked" :tabindex="tabIndex(entry, actions)" :disabled="disabled(entry)" @click="select(entry)">{{ entry.label }}</button>
          </div>
        </section>
        <section class="pet-menu-section">
          <h3>形象大小<span>px</span></h3>
          <div class="pet-menu-sizes" role="radiogroup" aria-label="形象大小">
            <button v-for="entry in sizes" :key="entry.id" type="button" role="radio" :data-choice="entry.id" :aria-label="entry.label" :aria-checked="entry.checked" :tabindex="tabIndex(entry, sizes)" :disabled="disabled(entry)" @click="select(entry)">{{ entry.id.slice(5) }}</button>
          </div>
        </section>
        <section class="pet-menu-section">
          <h3>透明度<span class="pet-menu-opacity-val">{{ draftOpacity }}%</span></h3>
          <div class="pet-menu-slider-wrap">
            <span class="pet-menu-slider-bound" aria-hidden="true">{{ PET_OPACITY_MIN }}%</span>
            <input
              type="range"
              class="pet-menu-slider"
              data-choice="opacity"
              aria-label="透明度"
              :min="PET_OPACITY_MIN"
              :max="PET_OPACITY_MAX"
              step="1"
              :value="draftOpacity"
              :disabled="busy"
              :style="{ '--slider-pct': opacityPercent + '%' }"
              @input="onOpacityInput"
              @change="onOpacityCommit"
            />
            <span class="pet-menu-slider-bound" aria-hidden="true">{{ PET_OPACITY_MAX }}%</span>
          </div>
        </section>
        <button v-if="top && settings.mode === 'desktop'" type="button" class="pet-menu-top" role="switch" :data-choice="top.id" :aria-checked="top.checked" :disabled="disabled(top)" @click="select(top)">
          <span><Pin :size="14" aria-hidden="true" />{{ top.label }}</span><i class="pet-menu-switch" aria-hidden="true"><i /></i>
        </button>
        <p v-if="error" class="pet-menu-error" role="alert">{{ error }}</p>
      </div>
      <footer class="pet-menu-footer">
        <button v-for="entry in footer" :key="entry.id" type="button" :data-choice="entry.id" :disabled="disabled(entry)" @click="select(entry)">
          <EyeOff v-if="entry.id === 'hide'" :size="14" aria-hidden="true" /><AppWindow v-else :size="14" aria-hidden="true" />{{ entry.label }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.pet-menu-panel {
  --pet-card: var(--surface, rgba(255, 255, 255, 0.90));
  --pet-ink: var(--text, #0f172a);
  --pet-muted: var(--muted, #334155);
  --pet-line: var(--border, rgba(14, 165, 233, 0.24));
  --pet-soft: var(--surface-soft, rgba(244, 249, 255, 0.86));
  --pet-mint: var(--accent-soft, rgba(14, 165, 233, 0.14));
  --pet-mint-line: color-mix(in srgb, var(--accent, #0284c7) 42%, var(--border, rgba(14, 165, 233, 0.24)));
  --pet-accent: var(--accent, #0284c7);
  --pet-accent-gradient: var(--accent-gradient, linear-gradient(110deg, #0284c7 0%, #4f46e5 52%, #0ea5e9 100%));
  --pet-accent-glow: var(--accent-glow, rgba(14, 165, 233, 0.28));
  --pet-on-accent: var(--on-accent, #ffffff);
  --pet-strong: color-mix(in srgb, var(--accent, #0284c7) 22%, var(--surface, #ffffff));
  --pet-avatar: linear-gradient(145deg, var(--accent-soft, rgba(14, 165, 233, 0.14)), var(--surface-soft, rgba(244, 249, 255, 0.9)));
  --pet-shadow: var(--shadow, 0 12px 32px rgba(15, 45, 92, 0.14));
  --pet-bevel: inset 0 1px 0 rgba(255, 255, 255, 0.72);
  --pet-error-bg: var(--error-bg, rgba(255, 228, 230, 0.94));
  --pet-error-ink: var(--error-text, #9f1239);
  display: flex; flex-direction: column; min-height: 0; width: 320px; max-width: 100%; max-height: 100%; padding: 8px;
  color: var(--pet-ink); font: 12px/1.4 system-ui, sans-serif; pointer-events: auto; outline: none;
}
.pet-menu-panel, .pet-menu-panel * { box-sizing: border-box; }
.pet-menu-card {
  display: flex; flex: 0 1 auto; flex-direction: column; min-height: 0; max-height: min(524px, calc(100dvh - 16px));
  overflow: hidden; border: 1px solid var(--pet-line); border-radius: 16px;
  background: linear-gradient(180deg, var(--pet-card), var(--pet-card)), var(--bg, #f1f6fc);
  backdrop-filter: blur(22px) saturate(165%);
  box-shadow: var(--pet-shadow), var(--pet-bevel);
}
.pet-menu-panel button { box-sizing: border-box; display: inline-flex; align-items: center; justify-content: center; gap: 6px; margin: 0; border: 1px solid transparent; border-radius: 9px; color: inherit; font: inherit; line-height: 1.4; cursor: pointer; transition: background-color .14s, border-color .14s, box-shadow .16s, filter .14s; }
.pet-menu-panel button:disabled { opacity: .42; cursor: default; }
.pet-menu-panel button:focus-visible { outline: 2px solid var(--pet-accent); outline-offset: 1px; }
.pet-menu-panel button:not(:disabled):hover { background: var(--pet-mint); border-color: var(--pet-mint-line); }
.pet-menu-header { display: flex; flex: 0 0 auto; align-items: center; gap: 10px; padding: 14px 14px 6px; }
.pet-menu-avatar { flex: 0 0 42px; width: 42px; height: 42px; overflow: hidden; border: 1px solid var(--pet-mint-line); border-radius: 12px; background: var(--pet-avatar); }
.pet-menu-avatar img { display: block; width: 100%; height: 100%; object-fit: contain; }
.pet-menu-identity { display: flex; flex: 1; flex-direction: column; min-width: 0; gap: 3px; }
.pet-menu-identity strong { overflow: hidden; color: var(--pet-ink); font-size: 14px; font-weight: 650; text-overflow: ellipsis; white-space: nowrap; }
.pet-menu-identity > span { display: flex; align-items: center; gap: 5px; color: var(--pet-muted); font-size: 10px; }
.pet-menu-identity i { width: 6px; height: 6px; border-radius: 50%; background: var(--pet-muted); }
.pet-menu-identity i.is-playing { background: var(--pet-accent); box-shadow: 0 0 8px var(--pet-accent-glow); }
.pet-menu-panel .pet-menu-close { flex: 0 0 27px; width: 27px; height: 27px; padding: 0; border-radius: 50%; background: var(--pet-soft); color: var(--pet-muted); border-color: var(--pet-line); }
.pet-menu-content { min-height: 0; overflow: auto; overscroll-behavior: contain; padding: 8px 14px 12px; scrollbar-width: thin; scrollbar-color: var(--pet-mint-line) transparent; }
.pet-menu-panel .pet-menu-play {
  width: 100%; min-height: 36px; background: var(--pet-accent-gradient); border-color: rgba(255, 255, 255, 0.32);
  color: var(--pet-on-accent); font-weight: 600; box-shadow: 0 6px 16px var(--pet-accent-glow);
}
.pet-menu-panel .pet-menu-play:not(:disabled):hover { background: var(--pet-accent-gradient); border-color: rgba(255, 255, 255, 0.55); filter: brightness(1.06); }
.pet-menu-section { margin-top: 12px; }
.pet-menu-section h3 { display: flex; align-items: center; gap: 5px; margin: 0 0 6px; color: var(--pet-muted); font: 550 11px/1.4 system-ui, sans-serif; }
.pet-menu-section h3 span { margin-left: auto; font-size: 10px; font-variant-numeric: tabular-nums; }
.pet-menu-opacity-val { color: var(--pet-accent); font-weight: 650; }
.pet-menu-slider-wrap { display: flex; align-items: center; gap: 8px; padding: 5px 10px; border-radius: 10px; background: var(--pet-soft); border: 1px solid var(--pet-line); }
.pet-menu-slider-bound { flex: 0 0 auto; font-size: 10px; color: var(--pet-muted); font-variant-numeric: tabular-nums; user-select: none; }
.pet-menu-slider {
  -webkit-appearance: none; appearance: none; flex: 1; min-width: 0; height: 6px; margin: 6px 0; border-radius: 999px; cursor: pointer; outline: none;
  background: linear-gradient(90deg, var(--pet-accent) 0%, var(--pet-accent) var(--slider-pct, 100%), var(--pet-line) var(--slider-pct, 100%), var(--pet-line) 100%);
}
.pet-menu-slider:disabled { opacity: .45; cursor: default; }
.pet-menu-slider:focus-visible { outline: 2px solid var(--pet-accent); outline-offset: 4px; }
.pet-menu-slider::-webkit-slider-thumb {
  -webkit-appearance: none; appearance: none; width: 16px; height: 16px; border-radius: 50%;
  background: #ffffff; border: 2.5px solid var(--pet-accent); box-shadow: 0 2px 8px var(--pet-accent-glow);
  transition: transform .12s ease, box-shadow .12s ease;
}
.pet-menu-slider:not(:disabled)::-webkit-slider-thumb:hover { transform: scale(1.12); box-shadow: 0 0 0 4px var(--pet-mint), 0 2px 10px var(--pet-accent-glow); }
.pet-menu-slider:not(:disabled):active::-webkit-slider-thumb { transform: scale(1.06); }
.pet-menu-slider::-moz-range-thumb {
  width: 16px; height: 16px; border-radius: 50%;
  background: #ffffff; border: 2.5px solid var(--pet-accent); box-shadow: 0 2px 8px var(--pet-accent-glow);
}
.pet-menu-segment { display: flex; gap: 3px; padding: 3px; border-radius: 10px; background: var(--pet-soft); border: 1px solid var(--pet-line); }
.pet-menu-segment button { flex: 1; min-width: 0; min-height: 29px; padding: 4px 2px; background: transparent; font-size: 11px; }
.pet-menu-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.pet-menu-chips button { min-height: 28px; padding: 4px 10px; background: var(--pet-soft); border-color: var(--pet-line); font-size: 11px; }
.pet-menu-sizes { display: flex; gap: 5px; }
.pet-menu-sizes button { flex: 1; min-width: 0; height: 29px; padding: 3px 0; background: var(--pet-soft); border-color: var(--pet-line); font-size: 11px; font-variant-numeric: tabular-nums; }
.pet-menu-panel [role="radio"][aria-checked="true"] { background: var(--pet-mint); border-color: var(--pet-mint-line); color: var(--pet-accent); font-weight: 620; }
.pet-menu-panel .pet-menu-top { display: flex; justify-content: space-between; width: 100%; min-height: 35px; margin-top: 12px; padding: 4px 2px; background: transparent; border-radius: 8px; font-size: 11px; }
.pet-menu-top > span { display: inline-flex; align-items: center; gap: 6px; }
.pet-menu-switch { display: block; box-sizing: border-box; width: 30px; height: 18px; padding: 2px; border: 1px solid var(--pet-line); border-radius: 10px; background: var(--pet-soft); }
.pet-menu-switch > i { display: block; width: 12px; height: 12px; border-radius: 50%; background: var(--pet-muted); transition: transform .15s ease, background-color .15s ease; }
.pet-menu-top[aria-checked="true"] .pet-menu-switch { background: var(--pet-accent); border-color: var(--pet-accent); }
.pet-menu-top[aria-checked="true"] .pet-menu-switch > i { transform: translateX(12px); background: var(--pet-on-accent); }
.pet-menu-error { margin: 10px 0 0; padding: 8px; border-radius: 8px; background: var(--pet-error-bg); color: var(--pet-error-ink); font-size: 11px; overflow-wrap: anywhere; }
.pet-menu-footer { display: flex; flex: 0 0 auto; gap: 6px; padding: 8px 10px; border-top: 1px solid var(--pet-line); }
.pet-menu-footer button { flex: 1; min-width: 0; min-height: 30px; padding: 3px 6px; background: var(--pet-soft); border-color: var(--pet-line); color: var(--pet-muted); font-size: 11px; white-space: nowrap; }
:root[data-theme="dark"] .pet-menu-panel {
  --pet-card: rgba(16, 20, 29, 0.96);
  --pet-ink: #f1f5f9;
  --pet-muted: #a6b3c6;
  --pet-line: rgba(255, 255, 255, 0.13);
  --pet-soft: rgba(24, 30, 43, 0.94);
  --pet-mint: rgba(56, 189, 248, 0.16);
  --pet-mint-line: rgba(56, 189, 248, 0.44);
  --pet-accent: #38bdf8;
  --pet-strong: rgba(56, 189, 248, 0.24);
  --pet-avatar: linear-gradient(145deg, rgba(14, 165, 233, 0.22), rgba(99, 102, 241, 0.22));
  --pet-shadow: 0 14px 36px rgba(0, 0, 0, 0.52);
  --pet-bevel: inset 0 1px 0 rgba(255, 255, 255, 0.10);
  --pet-error-bg: rgba(244, 63, 94, 0.22);
  --pet-error-ink: #fecdd3;
}
:root[data-theme="dark"] .pet-menu-card { background: linear-gradient(180deg, var(--pet-card), var(--pet-card)), #0b0e14; }
:root[data-theme="dusk"] .pet-menu-panel {
  --pet-card: rgba(38, 47, 68, 0.96);
  --pet-ink: #f3f6fc;
  --pet-muted: #bcc9de;
  --pet-line: rgba(191, 214, 248, 0.18);
  --pet-soft: rgba(48, 59, 84, 0.94);
  --pet-mint: rgba(96, 165, 250, 0.18);
  --pet-mint-line: rgba(147, 197, 253, 0.48);
  --pet-accent: #60a5fa;
  --pet-strong: rgba(96, 165, 250, 0.26);
  --pet-avatar: linear-gradient(145deg, rgba(59, 130, 246, 0.24), rgba(129, 140, 248, 0.24));
  --pet-shadow: 0 14px 36px rgba(9, 14, 26, 0.42);
  --pet-bevel: inset 0 1px 0 rgba(226, 238, 255, 0.14);
  --pet-error-bg: rgba(244, 63, 94, 0.24);
  --pet-error-ink: #fecdd3;
}
:root[data-theme="dusk"] .pet-menu-card { background: linear-gradient(180deg, var(--pet-card), var(--pet-card)), #1e2536; }
@media (prefers-reduced-motion: reduce) { .pet-menu-panel button, .pet-menu-switch > i, .pet-menu-slider::-webkit-slider-thumb { transition: none; } }
</style>
