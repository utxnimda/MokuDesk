<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import { ArrowUp, Check, ChevronLeft, ChevronRight, Database, FolderOpen, FolderPlus, HardDrive,
  Layers, LayoutGrid, List, Plus, RefreshCw, Search, Settings2, ShieldCheck, Star, X } from '@lucide/vue';
import { errorMessage, startDisplayPolling, type LimitedHost } from '../../../framework/module-sdk/src/index';
import { absolute, allIcon, categories, categoryKeys, date, leaf, number, parent,
  type Category, type Entry, type Mode, type Page, type Root, type Scan } from './assets';
import Entries from './Entries.vue';
import Inspector from './Inspector.vue';
import './style.css';

const { host } = defineProps<{ host: LimitedHost }>();
const roots = ref<Root[]>([]);
const current = ref<string>();
const root = computed(() => roots.value.find(item => item.id === current.value));
const folder = ref('');
const segments = computed(() => folder.value ? folder.value.split('/') : []);
const mode = ref<Mode>('live');
const category = ref<Category | ''>('');
const search = ref('');
const needle = ref('');
const offset = ref(0);
const page = shallowRef<Page>();
const selected = ref<Entry>();
const grid = ref(true);
const expanded = ref(false);
const loading = ref(true);
const processing = ref(false);
const error = ref('');
const scanError = ref('');
const scan = ref<Scan>();
const running = computed(() => scan.value?.phase === 'running' || scan.value?.phase === 'cancelling');
const counts = computed(() => page.value?.counts ?? {});
const total = computed(() => Object.values(counts.value).reduce((sum, count) => sum + (count ?? 0), 0));
const dialog = ref<HTMLDialogElement>();
const pathInput = ref<HTMLInputElement>();
const newPath = ref('');
const removing = ref<Root>();
const locationPath = computed(() => newPath.value.trim().replace(/^"(.*)"$/, '$1'));
const canSaveLocation = computed(() => !processing.value && (!!removing.value || !!locationPath.value.trim()));
const dialogError = ref('');
const breadcrumbs = ref<HTMLElement>();
const revision = ref(0);
let statusRequest = 0;
let stopPolling: (() => void) | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;

function reset() {
  search.value = needle.value = '';
  category.value = '';
  offset.value = 0;
  selected.value = undefined;
  expanded.value = false;
}

function browse(path: string, view: Mode = 'live') {
  reset();
  folder.value = path;
  mode.value = view;
}

async function chooseRoot(item: Root, path = '') {
  browse(path);
  current.value = item.id;
  scan.value = undefined;
  scanError.value = '';
  await refreshScan();
}

async function loadRoots() {
  loading.value = true;
  error.value = '';
  try {
    roots.value = await host.callWorker<Root[]>('gameassets.roots');
    if (roots.value.length) await chooseRoot(roots.value[0]);
    else loading.value = false;
  } catch (cause) {
    loading.value = false;
    error.value = errorMessage(cause);
  }
}

async function refreshScan(action: 'start' | 'cancel' | 'status' = 'status') {
  const key = current.value;
  if (!key) return;
  const id = ++statusRequest;
  try {
    const state = await host.callWorker<Scan>('gameassets.index.' + action, { root: key });
    if (id !== statusRequest || key !== current.value) return;
    scanError.value = '';
    const updated = running.value && state.phase === 'done';
    scan.value = state;
    if (updated && mode.value === 'index') void reload();
  } catch (cause) {
    if (id === statusRequest) scanError.value = errorMessage(cause);
  }
}

async function reload() {
  const id = ++revision.value;
  selected.value = page.value = undefined;
  expanded.value = false;
  error.value = '';
  loading.value = !!root.value;
  if (!root.value) return;
  try {
    const result = await host.callWorker<Page>('gameassets.list', {
      root: current.value, mode: mode.value, folder: folder.value, category: category.value,
      search: needle.value, offset: offset.value,
    });
    if (id !== revision.value) return;
    if (offset.value && offset.value >= result.total) offset.value = 0;
    else page.value = result;
    await nextTick();
    if (breadcrumbs.value) breadcrumbs.value.scrollLeft = breadcrumbs.value.scrollWidth;
  } catch (cause) {
    if (id === revision.value) error.value = errorMessage(cause);
  } finally {
    if (id === revision.value) loading.value = false;
  }
}

function filter(value: Category | '') {
  category.value = value;
  offset.value = 0;
}

function applySearch() {
  clearTimeout(timer);
  needle.value = search.value.trim();
  offset.value = 0;
}

async function choose(row: Entry) {
  if (row.junction) {
    const id = revision.value;
    try {
      const to = await host.callWorker<{ root: string; folder: string }>(
        'gameassets.destination', { root: current.value, path: row.path },
      );
      if (id !== revision.value) return;
      const target = roots.value.find(item => item.id === to.root);
      if (!target) throw new Error('资源位置已变化，请刷新后重试。');
      await chooseRoot(target, to.folder);
    } catch (cause) {
      if (id === revision.value) error.value = errorMessage(cause);
    }
  } else if (row.category === 'folder') browse(row.path);
  else selected.value = row;
}

async function star(row: Entry) {
  const item = root.value;
  if (!item || processing.value) return;
  processing.value = true;
  try {
    item.stars = await host.callWorker<string[]>('gameassets.star', {
      root: item.id, path: row.path, enabled: !item.stars.includes(row.path),
    });
    if (mode.value === 'stars' && item.id === current.value) void reload();
  } catch (cause) { error.value = errorMessage(cause); }
  finally { processing.value = false; }
}

function manage(remove?: Root) {
  newPath.value = dialogError.value = '';
  removing.value = remove;
  dialog.value?.showModal();
  void nextTick(() => pathInput.value?.focus());
}

// The hostApi 1 iframe blocks native form submissions, including the submit event.
function addOnEnter(event: KeyboardEvent) {
  if (event.isComposing || event.repeat) return;
  event.preventDefault();
  void saveLocation();
}

async function saveLocation() {
  if (!canSaveLocation.value) return;
  processing.value = true;
  dialogError.value = '';
  try {
    if (removing.value) {
      roots.value = await host.callWorker<Root[]>('gameassets.remove', { root: removing.value.id });
      current.value = undefined;
      if (roots.value.length) await chooseRoot(roots.value[0]);
    } else {
      const item = await host.callWorker<Root>('gameassets.add', { path: locationPath.value });
      roots.value.push(item);
      await chooseRoot(item);
    }
    dialog.value?.close();
  } catch (cause) { dialogError.value = errorMessage(cause); }
  finally { processing.value = false; }
}

function escape(event: KeyboardEvent) {
  if (event.key !== 'Escape' || dialog.value?.open) return;
  if (expanded.value) expanded.value = false;
  else selected.value = undefined;
}

watch(search, () => {
  clearTimeout(timer);
  if (search.value.trim() !== needle.value) timer = setTimeout(applySearch, mode.value === 'index' ? 500 : 200);
});
watch([current, folder, mode, category, needle, offset], reload);
onMounted(() => {
  void loadRoots();
  stopPolling = startDisplayPolling(host.visibility, 1000, async isCurrent => {
    if (isCurrent() && running.value && !scanError.value) await refreshScan();
  });
  document.addEventListener('keydown', escape);
});
onBeforeUnmount(() => {
  ++revision.value;
  ++statusRequest;
  clearTimeout(timer);
  stopPolling?.();
  document.removeEventListener('keydown', escape);
});
</script>

<template>
  <main class="library">
    <header class="toolbar">
      <div class="brand"><span><Layers /></span><h1>游戏资源库</h1></div>
      <label v-if="root" class="search md-input">
        <Search />
        <input v-model="search" maxlength="160" type="search" aria-label="搜索资源"
          :placeholder="mode === 'index' ? '搜索此目录及子目录中的文件名' : mode === 'stars' ? '搜索收藏路径' : '搜索当前目录，支持扩展名'"
          @keydown.enter="applySearch">
      </label>
      <button class="md-btn md-btn-primary add-root" @click="manage()"><FolderPlus />添加目录</button>
    </header>

    <div v-if="root" class="workspace">
      <nav class="sidebar md-card md-scroll" aria-label="资源库导航">
        <div class="section-title"><b>资源位置</b><button class="icon" title="添加资源位置" @click="manage()"><Plus /></button></div>
        <div v-for="item in roots" :key="item.id" class="location" :class="{ active: item.id === root.id }">
          <button class="nav-row" :title="item.path" @click="chooseRoot(item)">
            <HardDrive /><span class="clip">{{ item.name }}</span>
          </button>
          <button v-if="item.id === root.id" class="icon" title="移除资源位置" @click="manage(item)"><Settings2 /></button>
        </div>
        <button class="nav-row" :class="{ active: mode === 'stars' }" @click="browse('', mode === 'stars' ? 'live' : 'stars')">
          <Star /><span>此位置的收藏</span><small>{{ number(root.stars.length) }}</small>
        </button>
        <hr>
        <div class="section-title"><b>分类筛选</b></div>
        <button class="nav-row" :class="{ active: !category }" @click="filter('')">
          <component :is="allIcon" /><span>全部类型</span><small>{{ number(total) }}</small>
        </button>
        <template v-for="key in categoryKeys" :key="key">
          <button v-if="counts[key] || category === key" class="nav-row" :class="{ active: category === key }" @click="filter(key)">
            <component :is="categories[key][1]" /><span>{{ categories[key][0] }}</span><small>{{ number(counts[key] ?? 0) }}</small>
          </button>
        </template>
        <section class="scan">
          <div class="section-title"><Database /><b>位置索引</b></div>
          <p v-if="scanError" role="alert">{{ scanError }}</p>
          <template v-else-if="scan">
            <p v-if="running" role="status">{{ scan.phase === 'cancelling' ? '正在取消' : '正在扫描' }} · {{ number(scan.count) }} 个文件</p>
            <p v-else-if="!scan.indexedAt">建好索引后，可按类型查看所有子目录中的文件。</p>
            <p v-else>{{ number(scan.indexedCount) }} 个文件<br>{{ date(scan.indexedAt) }}</p>
            <p v-if="scan.skipped">跳过 {{ number(scan.skipped) }} 项</p>
            <p v-if="scan.message && scan.message !== '索引已更新。'" :role="scan.phase === 'failed' ? 'alert' : 'status'">{{ scan.message }}</p>
          </template>
          <button v-if="scanError" class="md-btn" @click="refreshScan()">重试</button>
          <button v-else-if="running" class="md-btn" :disabled="scan?.phase === 'cancelling'" @click="refreshScan('cancel')">取消扫描</button>
          <button v-else class="md-btn" :disabled="!scan" :title="'扫描整个位置 ' + root.path" @click="refreshScan('start')">
            {{ scan?.indexedAt ? '更新索引' : '建立索引' }}
          </button>
        </section>
      </nav>

      <section class="browser md-card">
        <div class="trail">
          <button class="icon" title="上一级" :disabled="!folder && mode === 'live'" @click="browse(parent(folder))"><ArrowUp /></button>
          <div ref="breadcrumbs" class="crumbs md-scroll">
            <button @click="browse('')">{{ root.name }}</button>
            <template v-for="(segment, i) in segments" :key="i">
              <ChevronRight /><button @click="browse(segments.slice(0, i + 1).join('/'))">{{ segment }}</button>
            </template>
            <template v-if="mode === 'stars'"><ChevronRight /><b>收藏</b></template>
          </div>
          <button class="icon" title="刷新目录" :disabled="loading" @click="reload"><RefreshCw /></button>
        </div>
        <div class="bar">
          <div class="switch">
            <button :class="{ active: mode === 'live' }" @click="browse(folder)">当前目录</button>
            <button :class="{ active: mode === 'index' }" :disabled="!scan?.indexedAt"
              :title="scan?.indexedAt ? '按索引浏览当前目录及子目录' : '请先在左侧建立位置索引'" @click="browse(folder, 'index')">含子目录</button>
          </div>
          <span class="summary">{{ loading ? '读取中…' : number(page?.total ?? 0) + ' 项' }}</span>
          <div class="switch">
            <button title="网格视图" :class="{ active: grid }" @click="grid = true"><LayoutGrid /></button>
            <button title="列表视图" :class="{ active: !grid }" @click="grid = false"><List /></button>
          </div>
        </div>
        <div v-if="error" role="alert" class="problem">{{ error }}<button class="icon" title="关闭提示" @click="error = ''"><X /></button></div>
        <Entries v-if="page?.entries.length" :key="revision + String(grid)" :host :root :rows="page.entries" :mode :grid
          :selected="selected?.path" @choose="choose" @star="star" />
        <div v-else-if="!loading && !error" class="placeholder">
          <FolderOpen />
          <h2>{{ needle || category ? '没有匹配的资源' : mode === 'stars' ? '这里还没有收藏' : '没有可显示的资源' }}</h2>
          <button v-if="needle || category" class="md-btn" @click="reset">清除搜索与筛选</button>
          <p v-else-if="mode === 'stars'">点击文件或目录上的星标，便可从这里直接访问。</p>
          <p v-else-if="mode === 'index'">新增的文件需要更新索引后才会出现。</p>
          <p v-else-if="page?.skipped">已跳过快捷方式、缓存、链接或无法读取的条目。请从实际目录浏览。</p>
        </div>
        <div v-if="page?.shortcuts?.length" class="shortcuts md-scroll">
          <b>快速进入 {{ leaf(page.entries[0].path) }} 下的目录</b>
          <div>
            <button v-for="path in page.shortcuts" :key="path" :title="path" @click="browse(path)">
              <FolderOpen /><span class="clip">{{ leaf(path) }}</span><ChevronRight />
            </button>
          </div>
        </div>
        <footer>
          <span class="clip" :title="absolute(root, folder)">{{ absolute(root, folder) }}</span>
          <span v-if="page?.skipped" title="快捷方式、链接、缓存和不可访问的项">跳过 {{ number(page.skipped) }} 项</span>
          <div v-if="page && page.total > page.limit" class="pager">
            <button class="icon" title="上一页" :disabled="!offset" @click="offset -= page.limit"><ChevronLeft /></button>
            {{ 1 + offset / page.limit }} / {{ Math.ceil(page.total / page.limit) }}
            <button class="icon" title="下一页" :disabled="offset + page.limit >= page.total" @click="offset += page.limit"><ChevronRight /></button>
          </div>
          <span v-else class="readonly"><ShieldCheck />只读</span>
        </footer>
      </section>
      <Inspector v-if="selected" :key="selected.path" :host :root :row="selected" :expanded
        @close="selected = undefined; expanded = false" @star="star(selected)" @expand="expanded = !expanded"
        @locate="browse(parent(selected.path))" />
    </div>
    <div v-else class="md-card placeholder">
      <Layers />
      <h2>{{ loading ? '读取资源位置…' : '从本地游戏目录开始' }}</h2>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="!loading">添加工程、共享素材或归档文件夹，即可浏览原件。索引和收藏只保存在插件内。</p>
      <button v-if="error" class="md-btn" @click="loadRoots">重新读取</button>
      <button v-else-if="!loading" class="md-btn md-btn-primary" @click="manage()"><Plus />添加第一个目录</button>
    </div>

    <dialog ref="dialog" class="md-card" aria-labelledby="dialog-title" @cancel="processing && $event.preventDefault()">
      <h2 id="dialog-title">{{ removing ? '移除资源位置' : '添加本地目录' }}</h2>
      <template v-if="removing">
        <p>{{ removing.path }}</p>
        <p>将移除此位置的索引和 {{ removing.stars.length }} 项收藏，保留磁盘上的全部原件。</p>
      </template>
      <template v-else>
        <label for="path">文件夹绝对路径</label>
        <input id="path" ref="pathInput" v-model="newPath" required class="md-input" maxlength="1024"
          placeholder="粘贴资源管理器中的目录路径" :readonly="processing" @keydown.enter="addOnEnter">
        <p>添加后可立即浏览。大工程可单独添加素材子目录，缩小索引范围。</p>
      </template>
      <p v-if="dialogError" role="alert">{{ dialogError }}</p>
      <div class="dialog-actions">
        <button type="button" class="md-btn" :disabled="processing" @click="dialog?.close()">取消</button>
        <button type="button" class="md-btn" :class="removing ? 'md-btn-danger' : 'md-btn-primary'"
          :disabled="!canSaveLocation" @click="saveLocation">
          <Check />{{ processing ? '处理中…' : removing ? '确认移除' : '添加并浏览' }}
        </button>
      </div>
    </dialog>
  </main>
</template>
