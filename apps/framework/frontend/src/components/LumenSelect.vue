<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { Check, ChevronDown } from '@lucide/vue';

export interface LumenSelectOption {
  value: string | number;
  label: string;
  hint?: string;
  disabled?: boolean;
}

const props = withDefaults(defineProps<{
  modelValue?: string | number | null;
  options: LumenSelectOption[];
  placeholder?: string;
  disabled?: boolean;
  ariaLabel?: string;
  size?: 'sm' | 'md';
  compact?: boolean;
  align?: 'left' | 'right';
}>(), {
  modelValue: '',
  placeholder: '请选择',
  disabled: false,
  ariaLabel: undefined,
  size: 'md',
  compact: false,
  align: 'left',
});

const emit = defineEmits<{
  'update:modelValue': [value: string];
  change: [value: string];
}>();

const open = ref(false);
const activeIndex = ref(-1);
const triggerRef = ref<HTMLButtonElement | null>(null);
const menuRef = ref<HTMLElement | null>(null);
const menuStyle = ref<Record<string, string>>({});
const placement = ref<'bottom' | 'top'>('bottom');

const currentStringValue = computed(() =>
  props.modelValue === null || props.modelValue === undefined ? '' : String(props.modelValue),
);

const selectedOption = computed(() =>
  props.options.find((opt) => String(opt.value) === currentStringValue.value) ?? null,
);

const displayLabel = computed(() => selectedOption.value?.label ?? props.placeholder);

function reposition() {
  if (typeof window === 'undefined') return;
  const trigger = triggerRef.value;
  if (!trigger) return;
  const rect = trigger.getBoundingClientRect();
  const viewportW = window.innerWidth;
  const viewportH = window.innerHeight;
  const estimatedHeight = Math.min(260, props.options.length * 36 + 14);
  const spaceBelow = viewportH - rect.bottom - 8;
  const spaceAbove = rect.top - 8;
  const openUpward = spaceBelow < estimatedHeight && spaceAbove > spaceBelow;
  placement.value = openUpward ? 'top' : 'bottom';

  const minWidth = Math.max(rect.width, props.compact ? 148 : 132);
  const maxWidth = Math.min(340, viewportW - 16);
  const width = Math.min(minWidth, maxWidth);
  let left = props.align === 'right' ? rect.right - width : rect.left;
  left = Math.max(8, Math.min(left, viewportW - width - 8));

  const style: Record<string, string> = {
    position: 'fixed',
    left: `${Math.round(left)}px`,
    minWidth: `${Math.round(width)}px`,
    maxWidth: `${Math.round(maxWidth)}px`,
    zIndex: '9999',
  };
  if (openUpward) {
    style.bottom = `${Math.round(viewportH - rect.top + 6)}px`;
    style.maxHeight = `${Math.max(120, Math.min(280, Math.floor(spaceAbove - 8)))}px`;
  } else {
    style.top = `${Math.round(rect.bottom + 6)}px`;
    style.maxHeight = `${Math.max(120, Math.min(280, Math.floor(spaceBelow - 8)))}px`;
  }
  menuStyle.value = style;
}

function openMenu() {
  if (props.disabled || !props.options.length) return;
  open.value = true;
  const idx = props.options.findIndex((o) => String(o.value) === currentStringValue.value && !o.disabled);
  activeIndex.value = idx >= 0 ? idx : props.options.findIndex((o) => !o.disabled);
  void nextTick(() => {
    reposition();
    menuRef.value?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: 'nearest' });
  });
}

function closeMenu(returnFocus = false) {
  if (!open.value) return;
  open.value = false;
  if (returnFocus) triggerRef.value?.focus({ preventScroll: true });
}

function toggleMenu() {
  if (open.value) closeMenu(false);
  else openMenu();
}

function choose(opt: LumenSelectOption) {
  if (opt.disabled) return;
  const next = String(opt.value);
  emit('update:modelValue', next);
  emit('change', next);
  closeMenu(true);
}

function onNativeChange(event: Event) {
  const value = (event.target as HTMLSelectElement).value;
  emit('update:modelValue', value);
  emit('change', value);
}

function moveActive(delta: 1 | -1) {
  const len = props.options.length;
  if (!len) return;
  let idx = activeIndex.value;
  for (let step = 0; step < len; step++) {
    idx = (idx + delta + len) % len;
    if (!props.options[idx]?.disabled) {
      activeIndex.value = idx;
      void nextTick(() => {
        menuRef.value?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: 'nearest' });
      });
      return;
    }
  }
}

function onTriggerKeydown(event: KeyboardEvent) {
  if (props.disabled) return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    if (!open.value) openMenu();
    else moveActive(event.key === 'ArrowDown' ? 1 : -1);
  } else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    if (!open.value) openMenu();
    else if (activeIndex.value >= 0 && props.options[activeIndex.value]) {
      choose(props.options[activeIndex.value]);
    }
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault();
    event.stopPropagation();
    closeMenu(true);
  } else if (event.key === 'Tab' && open.value) {
    closeMenu(false);
  }
}

function onPointerDownOutside(event: PointerEvent) {
  if (!open.value) return;
  const target = event.target as Node | null;
  if (!target) return;
  if (triggerRef.value?.contains(target) || menuRef.value?.contains(target)) return;
  closeMenu(false);
}

function onViewportChange(event: Event) {
  if (!open.value) return;
  if (event.type === 'scroll' && menuRef.value && event.target instanceof Node && menuRef.value.contains(event.target)) {
    return;
  }
  reposition();
}

function onWindowKeydown(event: KeyboardEvent) {
  if (!open.value) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closeMenu(true);
  }
}

function onWindowBlurOrHide() {
  if (open.value) closeMenu(false);
}

watch(
  () => props.disabled,
  (isDisabled) => {
    if (isDisabled) closeMenu(false);
  },
);

onMounted(() => {
  if (typeof window === 'undefined') return;
  window.addEventListener('pointerdown', onPointerDownOutside, true);
  window.addEventListener('keydown', onWindowKeydown, true);
  window.addEventListener('blur', onWindowBlurOrHide);
  document.addEventListener('visibilitychange', onWindowBlurOrHide);
  window.addEventListener('resize', onViewportChange);
  window.addEventListener('scroll', onViewportChange, true);
});

onBeforeUnmount(() => {
  if (typeof window === 'undefined') return;
  window.removeEventListener('pointerdown', onPointerDownOutside, true);
  window.removeEventListener('keydown', onWindowKeydown, true);
  window.removeEventListener('blur', onWindowBlurOrHide);
  document.removeEventListener('visibilitychange', onWindowBlurOrHide);
  window.removeEventListener('resize', onViewportChange);
  window.removeEventListener('scroll', onViewportChange, true);
});
</script>

<template>
  <span class="lumen-select" :class="[`size-${size}`, { 'is-open': open, 'is-compact': compact, 'is-disabled': disabled }]">
    <button
      ref="triggerRef"
      type="button"
      class="lumen-select-trigger"
      role="combobox"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-label="ariaLabel"
      :disabled="disabled"
      @click="toggleMenu"
      @keydown="onTriggerKeydown"
    >
      <span class="lumen-select-label" :class="{ 'is-placeholder': !selectedOption }">{{ displayLabel }}</span>
      <ChevronDown class="lumen-select-chevron" :size="size === 'sm' ? 13 : 14" aria-hidden="true" />
    </button>

    <!-- Inert semantic mirror for form/SSR compatibility; never intercepts pointer events -->
    <select
      class="lumen-select-ssr"
      tabindex="-1"
      aria-hidden="true"
      :value="currentStringValue"
      :disabled="disabled"
      @input="onNativeChange"
      @change="onNativeChange"
    >
      <option v-if="placeholder && !selectedOption" value="" disabled>{{ placeholder }}</option>
      <option v-for="opt in options" :key="String(opt.value)" :value="String(opt.value)" :disabled="opt.disabled">
        {{ opt.label }}
      </option>
    </select>

    <Teleport to="body">
      <div
        v-if="open"
        ref="menuRef"
        class="lumen-select-popover"
        :data-placement="placement"
        role="listbox"
        :aria-label="ariaLabel"
        :style="menuStyle"
        @pointerdown.stop
      >
        <button
          v-for="(opt, idx) in options"
          :key="String(opt.value)"
          type="button"
          role="option"
          class="lumen-select-option"
          :class="{
            'is-selected': String(opt.value) === currentStringValue,
            'is-active': idx === activeIndex,
            'is-disabled': opt.disabled,
          }"
          :data-active="idx === activeIndex ? 'true' : undefined"
          :aria-selected="String(opt.value) === currentStringValue"
          :disabled="opt.disabled"
          @mouseenter="activeIndex = idx"
          @click="choose(opt)"
        >
          <span class="lumen-select-option-text">
            <span class="lumen-select-option-label">{{ opt.label }}</span>
            <small v-if="opt.hint" class="lumen-select-option-hint">{{ opt.hint }}</small>
          </span>
          <Check v-if="String(opt.value) === currentStringValue" :size="13" class="lumen-select-check" aria-hidden="true" />
        </button>
      </div>
    </Teleport>
  </span>
</template>

<style>
.lumen-select {
  position: relative;
  display: inline-flex;
  align-items: center;
  min-width: 0;
  max-width: 100%;
}
.lumen-select-ssr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: 0;
  padding: 0;
  border: 0;
  opacity: 0;
  visibility: hidden;
  pointer-events: none;
  overflow: hidden;
  clip-path: inset(50%);
}
.lumen-select-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 6px 10px;
  border-radius: 9px;
  border: 1px solid var(--lumen-input-border, var(--control-border));
  background: var(--lumen-input-bg, var(--surface));
  color: var(--text);
  font: inherit;
  font-size: 12px;
  line-height: 1.45;
  text-align: left;
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease, box-shadow .16s ease, color .15s ease;
}
.lumen-select.size-sm .lumen-select-trigger {
  padding: 4px 8px;
  border-radius: 8px;
  font-size: 11.5px;
  gap: 6px;
}
.lumen-select.is-compact .lumen-select-trigger {
  padding: 4px 8px;
  border-radius: 8px;
  background: var(--surface-soft);
  border-color: var(--border);
  font-size: 12px;
  gap: 5px;
}
.lumen-select-trigger:hover:not(:disabled) {
  border-color: var(--accent);
  background: color-mix(in srgb, var(--accent-soft) 45%, var(--lumen-input-bg, var(--surface)));
}
.lumen-select.is-open .lumen-select-trigger,
.lumen-select-trigger:focus-visible {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.lumen-select-trigger:disabled {
  opacity: 0.5;
  cursor: default;
}
.lumen-select-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lumen-select-label.is-placeholder {
  color: var(--muted);
}
.lumen-select-chevron {
  flex: none;
  color: var(--muted);
  transition: transform .16s ease, color .15s ease;
}
.lumen-select.is-open .lumen-select-chevron {
  transform: rotate(180deg);
  color: var(--accent);
}

.lumen-select-popover {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 5px;
  overflow-y: auto;
  overscroll-behavior: contain;
  border-radius: 12px;
  border: 1px solid color-mix(in srgb, var(--accent) 32%, var(--border));
  background: color-mix(in srgb, var(--surface) 95%, var(--bg));
  backdrop-filter: blur(22px) saturate(180%);
  -webkit-backdrop-filter: blur(22px) saturate(180%);
  box-shadow:
    var(--shadow),
    0 12px 32px rgba(0, 0, 0, 0.22),
    inset 0 1px 0 color-mix(in srgb, var(--text) 10%, transparent);
  color: var(--text);
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--accent) 36%, transparent) transparent;
  animation: lumen-select-in .12s cubic-bezier(0.2, 0.8, 0.2, 1);
}
:root[data-theme="dark"] .lumen-select-popover {
  background: rgba(18, 23, 35, 0.96);
  border-color: rgba(148, 163, 184, 0.26);
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.56), inset 0 1px 0 rgba(255, 255, 255, 0.08);
}
:root[data-theme="dusk"] .lumen-select-popover {
  background: rgba(34, 43, 64, 0.96);
  border-color: rgba(147, 197, 253, 0.28);
  box-shadow: 0 16px 40px rgba(8, 13, 25, 0.48), inset 0 1px 0 rgba(226, 238, 255, 0.12);
}
.lumen-select-popover::-webkit-scrollbar { width: 5px; }
.lumen-select-popover::-webkit-scrollbar-track { background: transparent; }
.lumen-select-popover::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--accent) 38%, transparent);
}

.lumen-select-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 7px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  font: inherit;
  font-size: 12px;
  line-height: 1.45;
  text-align: left;
  cursor: pointer;
  transition: background-color .12s ease, border-color .12s ease, color .12s ease;
}
.lumen-select-option:hover:not(:disabled),
.lumen-select-option.is-active:not(:disabled) {
  background: var(--accent-soft);
  color: var(--text);
}
.lumen-select-option.is-selected {
  background: color-mix(in srgb, var(--accent-soft) 90%, transparent);
  border-color: color-mix(in srgb, var(--accent) 30%, transparent);
  color: var(--accent);
  font-weight: 600;
}
.lumen-select-option.is-disabled {
  opacity: 0.45;
  cursor: default;
}
.lumen-select-option-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.lumen-select-option-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lumen-select-option-hint {
  font-size: 10.5px;
  color: var(--muted);
  font-weight: 400;
}
.lumen-select-check {
  flex: none;
  color: var(--accent);
}

@keyframes lumen-select-in {
  from { opacity: 0; transform: translateY(-3px) scale(0.99); }
  to { opacity: 1; transform: translateY(0) scale(1); }
}
@media (prefers-reduced-motion: reduce) {
  .lumen-select-popover,
  .lumen-select-trigger,
  .lumen-select-chevron { animation: none; transition: none; }
}
</style>
