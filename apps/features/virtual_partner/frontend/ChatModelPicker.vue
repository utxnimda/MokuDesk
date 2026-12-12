<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch, type CSSProperties } from 'vue';
import { Check, ChevronDown, Cpu, Plus, RefreshCw, Search } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import type { Connection } from './types';

const props = defineProps<{ host: LimitedHost; connection: Connection; disabled: boolean }>();
const emit = defineEmits<{ change: [connection: Connection] }>();
const id = useId();
const trigger = ref<HTMLButtonElement>();
const panel = ref<HTMLElement>();
const search = ref<HTMLInputElement>();
const list = ref<HTMLElement>();
const open = ref(false);
const loading = ref(false);
const saving = ref(false);
const error = ref('');
const query = ref('');
const active = ref(0);
const placement = ref<CSSProperties>({});
let mounted = true;

const models = computed(() => [...new Set([props.connection.model, ...(props.connection.sharedModels ?? [])].filter(Boolean))]);
const matches = computed(() => models.value.filter(m => m.toLowerCase().includes(query.value.trim().toLowerCase())));
const custom = computed(() => {
  const name = query.value.trim();
  return name && !models.value.includes(name) ? name : '';
});
const options = computed(() => custom.value ? [...matches.value, custom.value] : matches.value);

async function refresh() {
  if (loading.value || saving.value) return;
  loading.value = true;
  error.value = '';
  try {
    const result = await props.host.callWorker<{ connection: Connection }>('partner.connection.shared.models', {});
    if (mounted) emit('change', result.connection);
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    loading.value = false;
  }
}

function place() {
  if (!open.value || !trigger.value?.getBoundingClientRect) return;
  const rect = trigger.value.getBoundingClientRect();
  const width = Math.min(352, window.innerWidth - 16);
  const above = rect.top - 14;
  const below = window.innerHeight - rect.bottom - 14;
  const up = above >= below;
  placement.value = {
    width: width + 'px', maxHeight: Math.min(344, Math.max(0, up ? above : below)) + 'px',
    left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)) + 'px',
    ...(up ? { bottom: window.innerHeight - rect.top + 6 + 'px' } : { top: rect.bottom + 6 + 'px' }),
  };
}

function revealActive() {
  void nextTick(() => list.value?.children[active.value]?.scrollIntoView?.({ block: 'nearest' }));
}
async function show() {
  if (open.value || props.disabled || saving.value) return;
  query.value = '';
  open.value = true;
  active.value = Math.max(0, models.value.indexOf(props.connection.model));
  place();
  await nextTick();
  panel.value?.showPopover?.();
  search.value?.focus();
  revealActive();
}
function close(restoreFocus = false) {
  open.value = false;
  if (restoreFocus) void nextTick(() => trigger.value?.focus());
}
async function choose(name: string) {
  if (!name || props.disabled || loading.value || saving.value) return;
  if (name === props.connection.model) return close(true);
  saving.value = true;
  error.value = '';
  try {
    const result = await props.host.callWorker<Connection>('partner.connection.shared.model', { model: name });
    if (mounted) {
      emit('change', result);
      if (open.value) close(true);
    }
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    saving.value = false;
  }
}
function keydown(event: KeyboardEvent) {
  if (event.isComposing) return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const step = event.key === 'ArrowDown' ? 1 : -1;
    active.value = Math.max(0, Math.min(options.value.length - 1, active.value + step));
    revealActive();
  } else if (event.key === 'Enter') {
    event.preventDefault();
    void choose(options.value[active.value]);
  } else if (event.key === 'Escape') {
    event.preventDefault();
    close(true);
  }
}
function outside(event: Event) {
  const path = event.composedPath();
  if (open.value && !path.includes(panel.value!) && !path.includes(trigger.value!)) close();
}
watch(query, () => { active.value = 0; revealActive(); }, { flush: 'sync' });
watch(() => props.disabled, disabled => { if (disabled) close(); });
onMounted(() => {
  if (!props.connection.sharedModels?.length) void refresh();
  document.addEventListener('pointerdown', outside, true);
  document.addEventListener('focusin', outside);
  if (typeof window !== 'undefined') window.addEventListener('resize', place);
});
onBeforeUnmount(() => {
  mounted = false;
  document.removeEventListener('pointerdown', outside, true);
  document.removeEventListener('focusin', outside);
  if (typeof window !== 'undefined') window.removeEventListener('resize', place);
});
</script>

<template>
  <div class="vp-inline-model">
    <button ref="trigger" type="button" class="vp-model-trigger" aria-label="选择通用 AI 模型"
      aria-haspopup="dialog" :aria-expanded="open" :aria-controls="open ? id + '-picker' : undefined"
      :title="connection.model || '选择通用 AI 模型'" :disabled="disabled || saving"
      @click="open ? close(true) : show()" @keydown.down.prevent="show">
      <Cpu :size="14" aria-hidden="true" /><span>{{ connection.model || '选择模型' }}</span>
      <ChevronDown :size="13" aria-hidden="true" />
    </button>
    <button type="button" class="vp-icon-btn" aria-label="拉取模型列表" title="刷新可用模型"
      :disabled="loading || saving" @click="refresh"><RefreshCw :size="13" :class="{ 'vp-spin': loading }" /></button>
    <span v-if="error && !open" role="alert" class="vp-error-inline">{{ error }}</span>

    <div v-if="open" :id="id + '-picker'" ref="panel" class="vp-model-popover" popover="manual"
      role="dialog" aria-label="选择聊天模型" :style="placement">
      <div class="vp-model-heading"><strong>聊天模型</strong><span>{{ models.length }} 个模型</span></div>
      <div class="vp-model-search">
        <Search :size="15" aria-hidden="true" />
        <input ref="search" v-model="query" type="text" role="combobox" aria-label="搜索或输入模型 ID"
          placeholder="搜索或输入模型 ID" autocomplete="off" spellcheck="false" aria-autocomplete="list"
          :aria-expanded="true" :aria-controls="id + '-options'"
          :aria-activedescendant="options[active] ? id + '-item-' + active : undefined" @keydown="keydown" />
      </div>
      <div v-if="error" role="alert" class="vp-model-note">{{ error }}</div>
      <div v-if="loading" role="status" class="vp-model-note">正在读取可用模型…</div>
      <div v-else-if="!options.length" class="vp-model-note">列表为空，可输入模型 ID。</div>
      <div :id="id + '-options'" ref="list" role="listbox" aria-label="可用模型" class="vp-model-list" :aria-busy="loading || saving">
        <button v-for="(name, i) in options" :id="id + '-item-' + i" :key="name" type="button"
          role="option" tabindex="-1" class="vp-model-option" :class="{ active: i === active }"
          :aria-selected="name === connection.model" :disabled="loading || saving"
          @mousedown.prevent @click="choose(name)">
          <span><template v-if="name === custom">使用自定义 ID · </template>{{ name }}</span>
          <Check v-if="name === connection.model" :size="14" aria-label="当前模型" />
          <Plus v-else-if="name === custom" :size="14" aria-hidden="true" />
        </button>
      </div>
    </div>
  </div>
</template>
