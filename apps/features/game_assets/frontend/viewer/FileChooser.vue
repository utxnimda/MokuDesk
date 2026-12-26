<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import { ArrowUp, ChevronLeft, ChevronRight, FolderOpen, Search, X } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../../framework/module-sdk/src/index';
import { absolute, bytes, categories, leaf, parent, type Entry, type Page, type Root, type Scan } from '../assets';
import type { Asset } from './source';

const props = defineProps<{ host: LimitedHost; from: Asset; kind: 'model' | 'motion' | 'texture' }>();
const emit = defineEmits<{ pick: [asset: Asset]; close: [] }>();
const formats = {
  model: { name: '模型', accepts: /\.(fbx|obj|psk|uasset)$/i, types: ['model', 'animation', 'prefab'] },
  motion: { name: '动作', accepts: /\.(anim|fbx|psa)$/i, types: ['animation', 'model'] },
  texture: { name: '主贴图', accepts: /\.(png|jpe?g|bmp|tga|dds|psd|gif|webp|tiff?)$/i, types: ['image', 'art'] },
} as const;
const format = formats[props.kind];
const dialog = ref<HTMLDialogElement>();
const searchInput = ref<HTMLInputElement>();
const roots = shallowRef<Root[]>([]);
const root = ref(props.from.root);
const current = computed(() => roots.value.find(item => item.id === root.value));
const folder = ref(parent(props.from.path));
const indexed = ref(false);
const indexError = ref('');
const recursive = ref(false);
const category = ref('');
const search = ref('');
const query = ref('');
const offset = ref(0);
const page = shallowRef<Page>();
const rows = computed(() => page.value?.entries.filter(item =>
  item.category === 'folder' || format.accepts.test(item.path)) ?? []);
const busy = ref(true);
const problem = ref('');
let revision = 0;
let timer: ReturnType<typeof setTimeout>;

function browse(path: string, id = root.value) {
  root.value = id;
  folder.value = path;
  recursive.value = false;
  category.value = search.value = query.value = '';
  offset.value = 0;
}

async function reload() {
  const id = ++revision;
  busy.value = true;
  page.value = undefined;
  problem.value = '';
  try {
    if (!roots.value.length) roots.value = await props.host.callWorker<Root[]>('gameassets.roots');
    if (id !== revision) return;
    if (!current.value) throw new Error('资源位置已移除，请选择其他目录。');
    const data = await props.host.callWorker<Page>('gameassets.list', {
      root: root.value, folder: folder.value, mode: recursive.value ? 'index' : 'live',
      search: query.value, category: category.value, offset: offset.value,
    });
    if (id !== revision) return;
    if (offset.value && offset.value >= data.total) offset.value = 0;
    else page.value = data;
  } catch (error) {
    if (id === revision) problem.value = errorMessage(error);
  } finally {
    if (id === revision) busy.value = false;
  }
}

async function choose(entry: Entry) {
  const asset = { root: root.value, path: entry.path };
  if (entry.junction) {
    const id = ++revision;
    busy.value = true;
    try {
      const to = await props.host.callWorker<{ root: string; folder: string }>('gameassets.destination', asset);
      if (id === revision) browse(to.folder, to.root);
    } catch (error) {
      if (id === revision) problem.value = errorMessage(error);
    } finally {
      if (id === revision) busy.value = false;
    }
  } else if (entry.category === 'folder') browse(entry.path);
  else emit('pick', asset);
}

function applySearch() {
  clearTimeout(timer);
  query.value = search.value.trim();
  offset.value = 0;
}

watch(search, () => {
  clearTimeout(timer);
  if (search.value.trim() !== query.value) timer = setTimeout(applySearch, recursive.value ? 450 : 200);
});
watch(root, async (key, _, cleanup) => {
  indexed.value = false;
  indexError.value = '';
  let active = true;
  cleanup(() => { active = false; });
  try {
    const status = await props.host.callWorker<Scan>('gameassets.index.status', { root: key });
    if (!active) return;
    indexed.value = !!status.indexedAt;
    if (status.phase === 'failed') indexError.value = status.message;
  } catch (error) {
    if (active) indexError.value = errorMessage(error);
  }
}, { immediate: true });
watch([root, folder, recursive, category, query, offset], reload);
onMounted(() => {
  dialog.value?.showModal();
  searchInput.value?.focus();
  void reload();
});
onBeforeUnmount(() => {
  ++revision;
  clearTimeout(timer);
  dialog.value?.close();
});
</script>

<template>
  <dialog ref="dialog" class="picker md-card" :aria-label="'选择' + format.name"
    @keydown.esc.stop.prevent="emit('close')" @cancel.stop.prevent="emit('close')">
    <div class="section-title">
      <h2>选择{{ format.name }}</h2>
      <button class="icon" title="关闭" @click="emit('close')"><X /></button>
    </div>
    <div class="location-bar">
      <select class="md-input" aria-label="资源位置" :value="root"
        @change="browse('', ($event.target as HTMLSelectElement).value)">
        <option v-for="item in roots" :key="item.id" :value="item.id">{{ item.name }} · {{ item.path }}</option>
      </select>
      <button class="icon" title="回到根目录" :disabled="!folder" @click="browse('')"><FolderOpen /></button>
      <button class="icon" title="上一级" :disabled="!folder" @click="browse(parent(folder))"><ArrowUp /></button>
    </div>
    <div v-if="current" class="clip summary" :title="absolute(current, folder)">{{ folder || current.path }}</div>
    <div class="filters">
      <label class="md-input search"><Search /><input ref="searchInput" v-model="search" type="search"
        maxlength="160" placeholder="搜索文件名或扩展名" @keydown.enter.prevent="applySearch"></label>
      <select v-model="category" class="md-input" aria-label="筛选分类" @change="offset = 0">
        <option value="">{{ recursive ? '全部分类' : '目录与文件' }}</option>
        <option v-for="type in format.types" :key="type" :value="type">{{ categories[type][0] }}</option>
      </select>
      <label :title="indexed ? '使用已有索引搜索' : '请先在资源库建立索引'">
        <input v-model="recursive" type="checkbox" :disabled="!indexed"
          @change="offset = 0; category = recursive ? format.types[0] : ''">含子目录
      </label>
    </div>
    <div v-if="indexError" role="alert">{{ indexError }}</div>
    <div class="choices md-scroll" :aria-busy="busy">
      <p v-if="problem" role="alert">{{ problem }} <button @click="reload">重试</button></p>
      <p v-else-if="busy" role="status">读取中…</p>
      <p v-else-if="!rows.length">本页没有可选的{{ format.name }}，请更换目录、分类或搜索词。</p>
      <button v-for="entry in rows" v-else :key="entry.path" class="nav-row" :title="entry.path"
        @click="choose(entry)">
        <component :is="categories[entry.category][1]" />
        <span class="clip">{{ leaf(entry.path) }}<small v-if="recursive" class="clip">{{ parent(entry.path) }}</small></span>
        <ChevronRight v-if="entry.category === 'folder'" />
        <small v-else>{{ bytes(entry.size) }}</small>
      </button>
    </div>
    <footer>
      <span class="clip">本页可选 {{ rows.length }} 项</span>
      <div v-if="page && page.total > page.limit" class="pager">
        <button class="icon" title="上一页" :disabled="!offset" @click="offset -= page.limit"><ChevronLeft /></button>
        {{ Math.floor(offset / page.limit) + 1 }} / {{ Math.ceil(page.total / page.limit) }}
        <button class="icon" title="下一页" :disabled="offset + page.limit >= page.total" @click="offset += page.limit"><ChevronRight /></button>
      </div>
      <button class="md-btn" @click="emit('close')">取消</button>
    </footer>
  </dialog>
</template>

<style scoped>
dialog.picker {
  width: min(640px, 95vw);
  height: min(630px, 90vh);
  padding: 16px;
  background: var(--bg-ambient);
}
.picker[open] { display: flex; flex-direction: column; gap: 10px; }
h2 { flex: 1; margin: 0; font-size: 16px; }
.location-bar, .filters, label { display: flex; gap: 6px; align-items: center; white-space: nowrap; }
.picker .md-input { padding: 6px 9px; margin: 0; min-width: 0; width: auto; font: inherit; }
select { color: var(--text); background-color: var(--surface); }
.location-bar select { flex: 1; }
.filters { flex-wrap: wrap; }
.filters .search { flex: 1 1 140px; }
input[type=checkbox] { accent-color: var(--accent); }
.choices { min-height: 90px; flex: 1; overflow: auto; padding: 4px; background: var(--surface-soft); border: 1px solid var(--border); border-radius: 10px; }
.choices p { text-align: center; }
.choices p[role=alert] { color: var(--error-text); }
.nav-row svg { color: var(--accent); }
footer { padding: 0; border: 0; min-height: 30px; }
</style>
