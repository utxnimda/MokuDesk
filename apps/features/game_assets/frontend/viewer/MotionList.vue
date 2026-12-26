<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { AudioLines, FolderOpen, LoaderCircle, Play, RefreshCw, RotateCcw, Search, X } from '@lucide/vue';
import type { Choice } from './motions';

const props = defineProps<{
  choices: Choice[]; selected: string; pending: string; listing: boolean;
  disabled: boolean; playing: boolean; problem: string; advisory: string[];
}>();
const emit = defineEmits<{ select: [id: string]; pick: []; refresh: [] }>();
const query = ref(''), format = ref(''), limit = ref(80);
const list = ref<HTMLElement>();
const counts = computed(() => {
  const formats = new Map<string, number>(), names = new Map<string, number>();
  for (const c of props.choices) {
    formats.set(c.format, (formats.get(c.format) ?? 0) + 1);
    const key = c.name + '/' + c.format;
    names.set(key, (names.get(key) ?? 0) + 1);
  }
  return { formats, names };
});
const rows = computed(() => {
  const term = query.value.trim().toLocaleLowerCase();
  return props.choices.filter(c => (!format.value || c.format === format.value) &&
    (!term || [c.name, c.asset?.path, c.reason].some(s => s?.toLocaleLowerCase().includes(term))));
});
const selectedRow = computed(() => props.choices.find(c => c.id === props.selected));
const loadingRow = computed(() => props.choices.find(c => c.id === props.pending));
function resetFilter() {
  format.value = query.value = '';
}
// Keep the playing row in view when clearing a search or opening an action directly.
watch([query, format, () => props.selected, () => props.listing], async ([term, kind], [oldTerm, oldKind]) => {
  const index = rows.value.findIndex(c => c.id === props.selected);
  const filtered = term !== oldTerm || kind !== oldKind;
  limit.value = Math.max(filtered ? 80 : limit.value, index + 40);
  await nextTick();
  const el = list.value;
  if (!el) return;
  const row = el.children[index] as HTMLElement | undefined;
  if (!row) {
    if (filtered) el.scrollTop = 0;
    return;
  }
  const y = row.offsetTop - el.scrollTop;
  if (y < 0 || y + row.offsetHeight > el.clientHeight) {
    el.scrollTop = row.offsetTop - (el.clientHeight - row.offsetHeight) / 2;
  }
});
watch(() => props.listing, active => {
  if (!active && !counts.value.formats.has(format.value)) format.value = '';
});
function more() {
  const el = list.value;
  if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) limit.value += 80;
}
</script>

<template>
  <section class="motions" aria-label="关联动作">
    <div class="heading">
      <strong>动作 <span>{{ choices.length }}</span></strong>
      <button class="icon" :disabled="disabled || listing || !!pending" title="刷新动作列表" @click="emit('refresh')">
        <RefreshCw :class="{ spin: listing }" />
      </button>
      <button class="pose" :disabled="disabled || !(selected || pending || problem)" @click="emit('select', '')">
        <RotateCcw />初始姿态
      </button>
      <button class="md-btn" :disabled="disabled" @click="emit('pick')"><FolderOpen />选动作</button>
    </div>
    <template v-if="choices.length || query || format">
      <label class="filter">
        <Search /><input v-model="query" maxlength="120" aria-label="搜索动作" placeholder="搜索动作名或路径">
        <span v-if="query || format">{{ rows.length }} / {{ choices.length }}</span>
        <button v-if="query" class="icon" title="清空搜索" @click="query = ''"><X /></button>
      </label>
      <div v-if="counts.formats.size > 1 || format" class="formats" role="group" aria-label="动作格式">
        <button :aria-pressed="!format" @click="format = ''">全部</button>
        <button v-for="[key, n] in counts.formats" :key="key" :aria-pressed="format === key"
          @click="format = key">{{ key }} <span>{{ n }}</span></button>
      </div>
      <div ref="list" class="rows md-scroll" aria-label="动作列表" @scroll.passive="more">
        <button v-for="c in rows.slice(0, limit)" :key="c.id" class="motion" :disabled="disabled"
          :aria-pressed="selected === c.id" :aria-busy="pending === c.id" :title="[c.asset?.path || c.name, c.reason].join(' · ')"
          @click="emit('select', c.id)">
          <LoaderCircle v-if="pending === c.id" class="spin" />
          <AudioLines v-else-if="selected === c.id && playing" />
          <Play v-else />
          <span class="clip">{{ c.name }}</span>
          <small v-if="counts.names.get(c.name + '/' + c.format)! > 1" class="clip">
            {{ c.asset?.path.split('/').at(-2) || c.reason }}
          </small>
          <span class="kind">{{ c.format }}</span>
        </button>
        <button v-if="limit < rows.length" class="more" @click="limit += 80">显示更多动作</button>
        <p v-else-if="!rows.length && !listing">没有匹配的动作 <button @click="resetFilter">清除筛选</button></p>
      </div>
    </template>
    <p v-else-if="!listing && !advisory.length">未发现配套动作，可通过「选动作」指定文件。</p>
    <div v-if="pending || selectedRow || listing" class="status" role="status">
      <span v-if="pending">正在绑定</span><span v-else-if="selectedRow">{{ playing ? '播放中' : '已选' }}</span>
      <b v-if="loadingRow || selectedRow" class="clip" :title="(loadingRow || selectedRow)?.asset?.path">
        {{ (loadingRow || selectedRow)?.name }} · {{ (loadingRow || selectedRow)?.format }}
      </b>
      <span v-if="listing">正在查找…</span>
    </div>
    <div v-if="problem" role="alert">{{ problem }}</div>
    <small v-for="text in advisory" :key="text" class="note">{{ text }}</small>
  </section>
</template>

<style scoped>
.motions { display: grid; grid-template-columns: minmax(0, 1fr); gap: 7px; }
.heading, .formats, .filter, .motion, .pose, .status { display: flex; align-items: center; gap: 6px; }
.heading { flex-wrap: wrap; gap: 4px; }
.heading strong { font-size: 13px; }
.heading strong span { color: var(--accent); margin-left: 3px; font-variant-numeric: tabular-nums; }
.pose { margin-left: auto; padding: 4px; gap: 4px; }
.pose svg, .filter svg, .heading svg { width: 14px; height: 14px; }
.md-btn { padding: 3px 8px; min-height: 28px; gap: 4px; }
.filter { padding: 0 8px; background: var(--surface-soft); border: 1px solid var(--control-border); border-radius: 8px; }
.filter:focus-within { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }
.filter input { outline: none; border: none; background: none; color: var(--text); flex: 1; height: 30px; min-width: 0; }
.filter input::placeholder, .filter, p, small, .status { color: var(--muted); }
.filter .icon { width: 18px; }
.formats { flex-wrap: wrap; gap: 3px; }
.formats button { padding: 3px 8px; border-radius: 7px; font-size: 11.5px; font-weight: 550; }
.formats span { margin-left: 2px; font-variant-numeric: tabular-nums; }
.formats button[aria-pressed=true] { color: var(--on-accent); background: var(--accent-gradient); box-shadow: 0 2px 8px var(--accent-glow); }
.rows { position: relative; max-height: clamp(128px, 21vh, 260px); padding: 3px; overflow: auto; overscroll-behavior: contain;
  background: var(--surface-soft); border-radius: 10px; border: 1px solid var(--border); }
.motion { width: 100%; min-height: 32px; padding: 4px 8px; border-radius: 7px; text-align: left; gap: 9px; }
.motion svg { width: 13px; height: 13px; color: var(--muted); }
.motion span.clip { flex: 1; font-weight: 550; }
.motion small { max-width: 30%; font-size: 11px; }
.kind { font-size: 10.5px; color: var(--muted); padding: 0 6px; border-radius: 5px; border: 1px solid var(--border); background: var(--surface); }
.motion:hover, .motion[aria-pressed=true] { background: var(--accent-soft); color: var(--text); }
.motion[aria-pressed=true] { box-shadow: inset 3px 0 var(--accent); }
.motion[aria-pressed=true] svg, .motion[aria-pressed=true] .kind, .more, p button { color: var(--accent); }
.status, .note { font-size: 11.5px; overflow-wrap: anywhere; }
.status > span { flex: none; }
.status b { color: var(--text); font-weight: 550; }
p, .more { margin: 0; line-height: 1.65; padding: 7px; }
.spin { animation: spin 1.4s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
</style>
