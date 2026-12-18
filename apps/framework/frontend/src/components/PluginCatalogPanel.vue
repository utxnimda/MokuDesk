<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  AlertTriangle,
  Check,
  Download,
  ExternalLink,
  Globe,
  Link2,
  LoaderCircle,
  Package,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  X,
} from '@lucide/vue';
import { errorMessage, type HostAdapter, type Settings } from '../core/host';
import { useDownloadCancellation } from '../core/download-cancel';
import {
  CATALOG_CATEGORY_LABELS,
  formatBytes,
  formatCatalogTimestamp,
  type CatalogCheckReport,
  type CatalogModuleView,
  type CatalogVersionView,
  type DownloadProgressEvent,
  type PackageCatalog,
  type ProbeSourceResult,
  type SourceCatalogView,
} from '../core/packages';
import LumenSelect, { type LumenSelectOption } from './LumenSelect.vue';

const props = defineProps<{
  host: HostAdapter;
  report: CatalogCheckReport | null;
  checking: boolean;
  remoteEnabled: boolean;
  downloads: Record<string, DownloadProgressEvent>;
}>();

const emit = defineEmits<{
  refresh: [force: boolean];
  settingsChanged: [settings: Settings];
  catalogChanged: [catalog: PackageCatalog];
  downloaded: [moduleId: string];
  openUpdateSettings: [];
}>();

const activeSourceId = ref<string>('official');
const searchQuery = ref('');
const selectedCategory = ref<string>('all');
const chosenVersions = ref<Record<string, string>>({});
const sourceOverrideAllowed = ref<Record<string, boolean>>({});
const activeDownloadIds = ref<Record<string, string>>({});
const { cancelStatus, cancelPending, requestCancel, finishDownload } = useDownloadCancellation();

const showAddSource = ref(false);
const newSourceUrl = ref('');
const newSourceName = ref('');
const probing = ref(false);
const probeResult = ref<ProbeSourceResult | null>(null);
const sourceActionBusy = ref(false);
const panelError = ref('');
const panelNotice = ref('');

const sources = computed<SourceCatalogView[]>(() => props.report?.sources ?? []);

watch(
  sources,
  (list) => {
    if (!list.length) return;
    if (!list.some((s) => s.id === activeSourceId.value)) {
      activeSourceId.value = list[0].id;
    }
  },
  { immediate: true },
);

const activeSource = computed<SourceCatalogView | null>(
  () => sources.value.find((s) => s.id === activeSourceId.value) ?? sources.value[0] ?? null,
);

const categories = computed(() => {
  const set = new Set<string>();
  for (const mod of activeSource.value?.modules ?? []) {
    if (mod.category) set.add(mod.category);
  }
  return ['all', ...set];
});

watch(activeSourceId, () => {
  selectedCategory.value = 'all';
  panelError.value = '';
});

const filteredModules = computed<CatalogModuleView[]>(() => {
  const list = activeSource.value?.modules ?? [];
  const q = searchQuery.value.trim().toLowerCase();
  return list.filter((mod) => {
    if (selectedCategory.value !== 'all' && mod.category !== selectedCategory.value) {
      return false;
    }
    if (!q) return true;
    const hay = [mod.id, mod.label, mod.summary ?? '', mod.author ?? ''].join(' ').toLowerCase();
    return hay.includes(q);
  });
});

function moduleKey(mod: CatalogModuleView): string {
  return `${mod.sourceId}::${mod.id}`;
}

function selectedVersionFor(mod: CatalogModuleView): CatalogVersionView | null {
  const key = moduleKey(mod);
  const picked = chosenVersions.value[key] ?? mod.recommendedVersion ?? mod.versions[0]?.version;
  return mod.versions.find((v) => v.version === picked) ?? mod.versions[0] ?? null;
}

function setVersionFor(mod: CatalogModuleView, version: string) {
  chosenVersions.value = { ...chosenVersions.value, [moduleKey(mod)]: version };
}

function versionOptionsFor(mod: CatalogModuleView): LumenSelectOption[] {
  return mod.versions.map((ver) => ({
    value: ver.version,
    label: `v${ver.version}${ver.channel === 'beta' ? ' (Beta)' : ''}${ver.installed ? ' · 已安装' : ''}${!ver.compatible ? ' · 不兼容' : ''}`,
  }));
}

function progressFor(mod: CatalogModuleView): DownloadProgressEvent | null {
  const dlId = activeDownloadIds.value[moduleKey(mod)];
  if (!dlId) return null;
  return props.downloads[dlId] ?? null;
}

function progressPercent(ev: DownloadProgressEvent | null): number {
  if (!ev || !ev.totalBytes || ev.totalBytes <= 0) return 0;
  return Math.min(100, Math.round((ev.downloadedBytes / ev.totalBytes) * 100));
}

function phaseText(ev: DownloadProgressEvent): string {
  if (cancelStatus[ev.downloadId]) return cancelStatus[ev.downloadId];
  if (ev.phase === 'verifying') return '正在校验 SHA-256 与包完整性…';
  if (ev.phase === 'installing') return '正在安全解包并登记版本…';
  const pct = progressPercent(ev);
  return `下载中 ${pct}%（${formatBytes(ev.downloadedBytes)} / ${formatBytes(ev.totalBytes ?? ev.downloadedBytes)}）`;
}

function statusBadge(mod: CatalogModuleView): { label: string; tone: string } {
  switch (mod.status) {
    case 'update_available':
      return { label: `可更新 v${mod.recommendedVersion}`, tone: 'update' };
    case 'installed':
      return { label: `已安装 v${mod.selectedVersion ?? mod.installedVersion}`, tone: 'installed' };
    case 'source_conflict':
      return { label: '来源不同', tone: 'warn' };
    case 'incompatible':
      return { label: '暂不兼容', tone: 'muted' };
    default:
      return { label: '可安装', tone: 'available' };
  }
}

function sourceUpdateCount(source: SourceCatalogView): number {
  return source.modules.filter((m) => m.status === 'update_available').length;
}

async function openExternal(url: string | null | undefined) {
  if (!url || !props.host.openCatalogExternal) return;
  try {
    await props.host.openCatalogExternal(url);
  } catch (error) {
    panelError.value = errorMessage(error);
  }
}

async function probeNewSource() {
  if (!props.host.probeCatalogSource || probing.value) return;
  const raw = newSourceUrl.value.trim();
  if (!raw) {
    panelError.value = '请先输入静态 catalog.json 链接或 GitHub 仓库地址。';
    return;
  }
  probing.value = true;
  panelError.value = '';
  panelNotice.value = '';
  probeResult.value = null;
  try {
    const res = await props.host.probeCatalogSource(raw);
    probeResult.value = res;
    if (!newSourceName.value.trim()) {
      newSourceName.value = res.suggestedName;
    }
  } catch (error) {
    panelError.value = `探测插件源失败：${errorMessage(error)}`;
  } finally {
    probing.value = false;
  }
}

async function submitNewSource() {
  if (!props.host.addCatalogSource || sourceActionBusy.value) return;
  const raw = newSourceUrl.value.trim();
  if (!raw) {
    panelError.value = '请输入有效的插件源链接。';
    return;
  }
  sourceActionBusy.value = true;
  panelError.value = '';
  panelNotice.value = '';
  try {
    const saved = await props.host.addCatalogSource(raw, newSourceName.value.trim() || null);
    emit('settingsChanged', saved);
    const added = saved.packageUpdates.sources?.at(-1);
    if (added) activeSourceId.value = added.id;
    newSourceUrl.value = '';
    newSourceName.value = '';
    probeResult.value = null;
    showAddSource.value = false;
    panelNotice.value = '已添加个人插件源。可点击刷新获取最新目录。';
    emit('refresh', false);
  } catch (error) {
    panelError.value = errorMessage(error);
  } finally {
    sourceActionBusy.value = false;
  }
}

async function togglePersonalSource(source: SourceCatalogView) {
  if (!props.host.toggleCatalogSource || sourceActionBusy.value || source.isOfficial) return;
  sourceActionBusy.value = true;
  panelError.value = '';
  try {
    const saved = await props.host.toggleCatalogSource(source.id, !source.enabled);
    emit('settingsChanged', saved);
    emit('refresh', false);
  } catch (error) {
    panelError.value = errorMessage(error);
  } finally {
    sourceActionBusy.value = false;
  }
}

async function removePersonalSource(source: SourceCatalogView) {
  if (!props.host.removeCatalogSource || sourceActionBusy.value || source.isOfficial) return;
  sourceActionBusy.value = true;
  panelError.value = '';
  panelNotice.value = '';
  try {
    const saved = await props.host.removeCatalogSource(source.id);
    emit('settingsChanged', saved);
    activeSourceId.value = 'official';
    panelNotice.value = `已移除个人插件源「${source.name}」。本地已安装的插件版本仍完整保留。`;
    emit('refresh', false);
  } catch (error) {
    panelError.value = errorMessage(error);
  } finally {
    sourceActionBusy.value = false;
  }
}

async function startDownload(mod: CatalogModuleView) {
  const ver = selectedVersionFor(mod);
  if (!ver || !props.host.downloadCatalogModule) return;
  const key = moduleKey(mod);
  if (activeDownloadIds.value[key]) return;

  const allowOverride = Boolean(sourceOverrideAllowed.value[key]);
  if (mod.sourceConflict && !allowOverride) {
    panelError.value = '该插件来自不同来源；如确需安装，请先勾选下方来源确认框。';
    return;
  }

  const downloadId = `mod-${mod.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  activeDownloadIds.value = { ...activeDownloadIds.value, [key]: downloadId };
  panelError.value = '';
  panelNotice.value = '';

  try {
    const res = await props.host.downloadCatalogModule({
      downloadId,
      sourceId: mod.sourceId,
      moduleId: mod.id,
      version: ver.version,
      allowSourceOverride: allowOverride,
    });
    emit('catalogChanged', res.catalog);
    if (res.receipt.status === 'duplicate') {
      panelNotice.value = `${mod.label} v${ver.version} 已存在于本机，无需重复安装。`;
    } else {
      panelNotice.value = `已下载并完成 SHA-256 核验安装：${mod.label} v${ver.version}。`;
      emit('downloaded', mod.id);
    }
    emit('refresh', false);
  } catch (error) {
    const reason = errorMessage(error);
    if (reason === '下载已取消。') panelNotice.value = mod.label + ' ' + reason;
    else panelError.value = `下载或安装 ${mod.label} v${ver.version} 失败：${reason}`;
  } finally {
    finishDownload(downloadId);
    const next = { ...activeDownloadIds.value };
    delete next[key];
    activeDownloadIds.value = next;
  }
}

async function cancelDownload(mod: CatalogModuleView) {
  const dlId = activeDownloadIds.value[moduleKey(mod)];
  if (!dlId || !props.host.cancelCatalogDownload) return;
  await requestCancel(dlId, props.host.cancelCatalogDownload);
}
</script>

<template>
  <div class="catalog-panel">
    <div v-if="!remoteEnabled" class="alert update-inline-banner" role="status">
      <div>
        <strong>在线插件库检查已关闭（纯离线模式）</strong>
        <span>当前不会自动联网检查官方或个人插件源。你可以在设置中随时重新开启。</span>
      </div>
      <button type="button" class="button button-secondary button-small" @click="emit('openUpdateSettings')">
        前往设置开启
      </button>
    </div>

    <div class="catalog-toolbar panel">
      <div class="catalog-source-tabs" role="tablist" aria-label="插件库来源">
        <button
          v-for="src in sources"
          :key="src.id"
          type="button"
          role="tab"
          class="catalog-source-tab"
          :class="{ active: activeSource?.id === src.id, 'is-disabled': !src.enabled }"
          :aria-selected="activeSource?.id === src.id"
          @click="activeSourceId = src.id"
        >
          <ShieldCheck v-if="src.isOfficial" :size="14" />
          <Link2 v-else :size="14" />
          <span>{{ src.name }}</span>
          <span v-if="sourceUpdateCount(src) > 0" class="catalog-tab-badge">
            {{ sourceUpdateCount(src) }}
          </span>
          <span v-else-if="src.lastError" class="catalog-tab-dot is-error" title="最近一次拉取失败"></span>
        </button>
      </div>

      <div class="button-row">
        <button
          type="button"
          class="button button-secondary button-small"
          :disabled="!host.available"
          @click="showAddSource = !showAddSource; panelError = ''"
        >
          <Plus :size="14" />
          {{ showAddSource ? '收起添加' : '添加个人源' }}
        </button>
        <button
          type="button"
          class="button button-primary button-small"
          :disabled="!host.available || checking || !remoteEnabled"
          @click="emit('refresh', true)"
        >
          <LoaderCircle v-if="checking" :size="14" class="spinning" />
          <RefreshCw v-else :size="14" />
          {{ checking ? '检查中…' : '刷新插件库' }}
        </button>
      </div>
    </div>

    <!-- Add Personal Source Drawer -->
    <section v-if="showAddSource" class="panel add-source-card" aria-label="添加个人插件源">
      <div class="panel-heading">
        <div class="panel-title"><Link2 :size="16" /><h3>添加个人插件源</h3></div>
        <button type="button" class="button button-quiet button-small" @click="showAddSource = false">
          <X :size="14" />关闭
        </button>
      </div>
      <p class="panel-description">
        支持粘贴 <strong>静态 <code>catalog.json</code> 链接</strong>（如个人/团队 GitHub Pages）或直接粘贴
        <strong>GitHub 仓库地址</strong>（如 <code>https://github.com/user/repo</code> / <code>github:user/repo</code>），自动解析 Release 中的 <code>.ndpkg</code> 插件。
      </p>
      <div class="add-source-grid">
        <label class="field-group">
          <span>插件源链接（仅支持 https://，本机调试允许 127.0.0.1）</span>
          <input
            v-model="newSourceUrl"
            type="url"
            class="text-input"
            placeholder="https://example.github.io/plugins/catalog.json 或 github:owner/repo"
            :disabled="probing || sourceActionBusy"
          />
        </label>
        <label class="field-group">
          <span>显示名称（可选，探测后自动填充）</span>
          <input
            v-model="newSourceName"
            type="text"
            class="text-input"
            placeholder="例如：我的个人插件库"
            maxlength="80"
            :disabled="probing || sourceActionBusy"
          />
        </label>
      </div>

      <div v-if="probeResult" class="alert alert-success" role="status">
        <strong>探测成功 · {{ probeResult.kind === 'github-repo' ? 'GitHub 仓库源' : '静态 JSON 索引源' }}</strong>
        <span>标题「{{ probeResult.title }}」，发现 {{ probeResult.moduleCount }} 个插件模块。</span>
      </div>

      <p class="inline-note">
        <AlertTriangle :size="13" class="inline-icon" />
        个人插件源由第三方提供，请只添加你信任的链接。安装时宿主仍会强制校验压缩包安全、<code>manifest.json</code> 身份与 SHA-256，且不会自动覆盖官方源已装模块。
      </p>

      <div class="button-row">
        <button
          type="button"
          class="button button-secondary button-small"
          :disabled="probing || sourceActionBusy || !newSourceUrl.trim()"
          @click="probeNewSource"
        >
          <LoaderCircle v-if="probing" :size="14" class="spinning" />
          <Globe v-else :size="14" />
          {{ probing ? '正在探测…' : '探测并校验链接' }}
        </button>
        <button
          type="button"
          class="button button-primary button-small"
          :disabled="probing || sourceActionBusy || !newSourceUrl.trim()"
          @click="submitNewSource"
        >
          <Plus :size="14" />
          {{ sourceActionBusy ? '保存中…' : '添加该个人源' }}
        </button>
      </div>
    </section>

    <div v-if="panelError" class="alert alert-error" role="alert">
      <strong>插件库提示</strong>
      <span>{{ panelError }}</span>
    </div>
    <div v-if="panelNotice" class="alert alert-success" role="status">{{ panelNotice }}</div>

    <!-- Active Source Info Bar -->
    <section v-if="activeSource" class="panel source-meta-bar">
      <div class="source-meta-main">
        <div class="source-meta-title">
          <strong>{{ activeSource.title || activeSource.name }}</strong>
          <span class="subtle-badge">{{ activeSource.isOfficial ? '官方源' : activeSource.kind === 'github-repo' ? '个人 · GitHub 仓库' : '个人 · 静态索引' }}</span>
          <span class="inline-note">上次同步：{{ formatCatalogTimestamp(activeSource.fetchedAt) }}</span>
        </div>
        <p v-if="activeSource.description" class="inline-note">{{ activeSource.description }}</p>
        <code class="source-url-text">{{ activeSource.url }}</code>
      </div>
      <div v-if="!activeSource.isOfficial" class="button-row">
        <label class="source-enable-label">
          <input
            type="checkbox"
            class="switch"
            :checked="activeSource.enabled"
            :disabled="sourceActionBusy"
            @change="togglePersonalSource(activeSource)"
          />
          <span>{{ activeSource.enabled ? '参与自动检查' : '已暂停检查' }}</span>
        </label>
        <button
          type="button"
          class="button button-quiet button-small"
          :disabled="sourceActionBusy"
          @click="removePersonalSource(activeSource)"
        >
          <Trash2 :size="13" />移除源
        </button>
      </div>
    </section>

    <div v-if="activeSource?.lastError" class="alert alert-error" role="alert">
      <strong>该源最近一次刷新失败</strong>
      <span>{{ activeSource.lastError }}</span>
      <span v-if="activeSource.modules.length">以下展示的是上次成功拉取的本地缓存目录。</span>
    </div>

    <!-- Search & Category Filter -->
    <div v-if="activeSource?.modules.length" class="catalog-filter-row">
      <label class="catalog-search-box">
        <Search :size="14" />
        <input
          v-model="searchQuery"
          type="search"
          placeholder="搜索插件名称、ID、简介或作者…"
          aria-label="搜索插件库"
        />
      </label>
      <div class="category-chips" role="group" aria-label="插件分类筛选">
        <button
          v-for="cat in categories"
          :key="cat"
          type="button"
          class="category-chip"
          :class="{ active: selectedCategory === cat }"
          @click="selectedCategory = cat"
        >
          {{ cat === 'all' ? '全部' : (CATALOG_CATEGORY_LABELS[cat] ?? cat) }}
        </button>
      </div>
    </div>

    <!-- Empty / Loading State -->
    <div v-if="!activeSource || !filteredModules.length" class="panel package-empty">
      <Package :size="30" :stroke-width="1.4" />
      <h3>
        {{
          checking
            ? '正在拉取插件库索引…'
            : activeSource?.modules.length
              ? '没有匹配的插件'
              : '该插件源暂无可用插件'
        }}
      </h3>
      <p>
        {{
          !host.available
            ? '浏览器预览无法拉取远端插件索引，请在桌面应用中使用。'
            : activeSource?.modules.length
              ? '试试更换搜索关键词或切换分类。'
              : '可点击右上角「刷新插件库」，或确认该仓库已按规范发布含 .ndpkg 附件的 Release。'
        }}
      </p>
    </div>

    <!-- Module Cards -->
    <div v-else class="catalog-grid">
      <article v-for="mod in filteredModules" :key="moduleKey(mod)" class="panel catalog-module-card">
        <div class="catalog-card-head">
          <div class="package-card-icon"><Package :size="20" :stroke-width="1.5" /></div>
          <div class="catalog-card-title">
            <div class="catalog-card-title-row">
              <h3>{{ mod.label }}</h3>
              <span class="catalog-status-pill" :class="`tone-${statusBadge(mod).tone}`">
                {{ statusBadge(mod).label }}
              </span>
            </div>
            <div class="catalog-card-sub">
              <code>{{ mod.id }}</code>
              <span v-if="mod.author">· {{ mod.author }}</span>
              <span v-if="mod.category">· {{ CATALOG_CATEGORY_LABELS[mod.category] ?? mod.category }}</span>
            </div>
          </div>
        </div>

        <p class="catalog-summary">{{ mod.summary || '暂无简介' }}</p>

        <div v-if="mod.sourceConflict && mod.sourceConflictNote" class="catalog-conflict-box">
          <div class="catalog-conflict-text">
            <AlertTriangle :size="14" />
            <span>{{ mod.sourceConflictNote }}</span>
          </div>
          <label class="catalog-override-check">
            <input
              v-model="sourceOverrideAllowed[moduleKey(mod)]"
              type="checkbox"
            />
            <span>我已知晓来源不同，仍允许从此源下载安装</span>
          </label>
        </div>

        <template v-if="selectedVersionFor(mod)">
          <div class="catalog-version-bar">
            <div class="catalog-version-picker">
              <span>版本</span>
              <LumenSelect
                size="sm"
                :model-value="selectedVersionFor(mod)?.version ?? ''"
                :options="versionOptionsFor(mod)"
                :aria-label="`选择 ${mod.label} 的版本`"
                :disabled="Boolean(activeDownloadIds[moduleKey(mod)])"
                @update:model-value="setVersionFor(mod, $event)"
              />
            </div>
            <div class="catalog-version-meta">
              <span>{{ formatBytes(selectedVersionFor(mod)!.bytes) }}</span>
              <span>hostApi {{ selectedVersionFor(mod)!.hostApi }}</span>
              <span v-if="selectedVersionFor(mod)!.hasSha256" class="meta-verified">
                <ShieldCheck :size="12" />SHA-256
              </span>
              <span v-else class="meta-unverified" title="该个人源未附带发布清单哈希，仅安装时校验压缩包完整性">
                未提供清单哈希
              </span>
            </div>
          </div>

          <p v-if="!selectedVersionFor(mod)!.compatible" class="package-error">
            {{ selectedVersionFor(mod)!.incompatibleReason || '与当前宿主或本地数据格式不兼容。' }}
          </p>

          <details v-if="selectedVersionFor(mod)!.changelog" class="catalog-changelog">
            <summary>版本更新说明 · {{ formatCatalogTimestamp(selectedVersionFor(mod)!.publishedAt) }}</summary>
            <pre>{{ selectedVersionFor(mod)!.changelog }}</pre>
          </details>

          <!-- Download progress bar -->
          <div v-if="progressFor(mod)" class="catalog-progress-box" role="status">
            <div class="catalog-progress-track">
              <div
                class="catalog-progress-fill"
                :style="{ width: `${progressPercent(progressFor(mod))}%` }"
              ></div>
            </div>
            <div class="catalog-progress-row">
              <span>{{ phaseText(progressFor(mod)!) }}</span>
              <button
                v-if="progressFor(mod)?.phase === 'downloading' || progressFor(mod)?.phase === 'verifying'"
                :disabled="cancelPending.has(activeDownloadIds[moduleKey(mod)])"
                type="button"
                class="button button-quiet button-small"
                @click="cancelDownload(mod)"
              >
                取消
              </button>
            </div>
          </div>

          <div class="catalog-card-foot">
            <div class="catalog-links">
              <button
                v-if="mod.homepage"
                type="button"
                class="link-btn"
                @click="openExternal(mod.homepage)"
              >
                说明文档 <ExternalLink :size="11" />
              </button>
              <button
                v-if="selectedVersionFor(mod)!.releaseUrl"
                type="button"
                class="link-btn"
                @click="openExternal(selectedVersionFor(mod)!.releaseUrl)"
              >
                Release <ExternalLink :size="11" />
              </button>
            </div>

            <button
              v-if="selectedVersionFor(mod)!.installed"
              type="button"
              class="button button-quiet button-small"
              disabled
            >
              <Check :size="14" />已安装 v{{ selectedVersionFor(mod)!.version }}
            </button>
            <button
              v-else
              type="button"
              class="button button-primary button-small"
              :disabled="
                !host.available ||
                Boolean(activeDownloadIds[moduleKey(mod)]) ||
                !selectedVersionFor(mod)!.compatible ||
                (mod.sourceConflict && !sourceOverrideAllowed[moduleKey(mod)])
              "
              @click="startDownload(mod)"
            >
              <LoaderCircle v-if="activeDownloadIds[moduleKey(mod)]" :size="14" class="spinning" />
              <Download v-else :size="14" />
              {{
                activeDownloadIds[moduleKey(mod)]
                  ? '处理中…'
                  : mod.installedVersion
                    ? `下载更新 v${selectedVersionFor(mod)!.version}`
                    : `下载安装 v${selectedVersionFor(mod)!.version}`
              }}
            </button>
          </div>
        </template>
      </article>
    </div>
  </div>
</template>

<style scoped>
.catalog-panel { display: flex; flex-direction: column; gap: 14px; }
.catalog-toolbar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 12px; padding: 12px 16px;
}
.catalog-source-tabs { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.catalog-source-tab {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 7px 12px; border-radius: 999px;
  border: 1px solid var(--border); background: var(--surface-soft); color: var(--text);
  font-size: 12px; font-weight: 500; cursor: pointer; transition: all .15s ease;
}
.catalog-source-tab:hover { border-color: var(--accent); }
.catalog-source-tab.active {
  border-color: var(--accent); background: var(--accent-soft); color: var(--accent);
}
.catalog-source-tab.is-disabled { opacity: 0.65; }
.catalog-tab-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 999px;
  background: var(--accent); color: var(--on-accent, #fff); font-size: 10px; font-weight: 600;
}
.catalog-tab-dot.is-error {
  width: 7px; height: 7px; border-radius: 50%; background: var(--error-text);
}

.add-source-card { display: flex; flex-direction: column; gap: 12px; }
.add-source-grid { display: grid; grid-template-columns: minmax(260px, 2fr) minmax(180px, 1fr); gap: 12px; }
.field-group { display: flex; flex-direction: column; gap: 6px; font-size: 11.5px; color: var(--muted); }
.text-input {
  width: 100%; padding: 8px 11px; border-radius: 8px;
  border: 1px solid var(--border); background: var(--surface-soft); color: var(--text);
  font-size: 12.5px;
}
.text-input:focus { outline: 2px solid var(--focus, var(--accent)); outline-offset: 1px; }
.inline-icon { vertical-align: -2px; margin-right: 4px; }

.source-meta-bar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 12px; padding: 12px 16px;
}
.source-meta-main { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.source-meta-title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; }
.source-url-text { font-size: 10.5px; color: var(--muted); overflow-wrap: anywhere; }
.source-enable-label { display: inline-flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); cursor: pointer; }

.catalog-filter-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
.catalog-search-box {
  display: inline-flex; align-items: center; gap: 8px; flex: 1 1 240px; max-width: 380px;
  padding: 7px 12px; border-radius: 9px; border: 1px solid var(--border);
  background: var(--surface); color: var(--muted);
}
.catalog-search-box input {
  border: 0; background: transparent; color: var(--text); width: 100%; font-size: 12.5px; outline: none;
}
.category-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.category-chip {
  padding: 5px 10px; border-radius: 999px; border: 1px solid var(--border);
  background: var(--surface-soft); color: var(--muted); font-size: 11.5px; cursor: pointer;
}
.category-chip.active { border-color: var(--accent); background: var(--accent-soft); color: var(--accent); }

.catalog-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(360px, 100%), 1fr)); gap: 14px; }
.catalog-module-card { display: flex; flex-direction: column; gap: 12px; }
.catalog-card-head { display: flex; align-items: flex-start; gap: 12px; }
.catalog-card-title { flex: 1; min-width: 0; }
.catalog-card-title-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.catalog-card-title-row h3 { font-size: 15px; margin: 0; }
.catalog-card-sub { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 4px; font-size: 11px; color: var(--muted); }
.catalog-card-sub code { padding: 0; border: 0; background: none; font-size: 10.5px; color: var(--muted); }
.catalog-summary { margin: 0; font-size: 12.5px; line-height: 1.65; color: var(--muted); }

.catalog-status-pill {
  font-size: 10.5px; font-weight: 600; padding: 3px 8px; border-radius: 999px; white-space: nowrap;
}
.catalog-status-pill.tone-update { background: var(--accent-soft); color: var(--accent); border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent); }
.catalog-status-pill.tone-installed { background: var(--success-bg); color: var(--success-text); }
.catalog-status-pill.tone-available { background: var(--surface-soft); color: var(--text); border: 1px solid var(--border); }
.catalog-status-pill.tone-warn { background: var(--error-bg); color: var(--error-text); }
.catalog-status-pill.tone-muted { background: var(--surface-soft); color: var(--muted); }

.catalog-conflict-box {
  display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; border-radius: 8px;
  background: var(--error-bg); color: var(--error-text); font-size: 11.5px; line-height: 1.55;
}
.catalog-conflict-text { display: flex; align-items: flex-start; gap: 7px; }
.catalog-override-check { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; font-weight: 500; }

.catalog-version-bar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 8px; padding: 8px 10px; border-radius: 8px;
  border: 1px solid var(--border); background: var(--surface-soft);
}
.catalog-version-picker { display: inline-flex; align-items: center; gap: 7px; font-size: 11.5px; color: var(--muted); }
.catalog-version-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 11px; color: var(--muted); }
.meta-verified { display: inline-flex; align-items: center; gap: 3px; color: var(--success-text); }
.meta-unverified { color: var(--error-text); }

.catalog-changelog { font-size: 11.5px; color: var(--muted); }
.catalog-changelog summary { cursor: pointer; user-select: none; }
.catalog-changelog pre {
  margin: 8px 0 0; padding: 8px 10px; border-radius: 7px;
  background: var(--surface-soft); border: 1px solid var(--border);
  white-space: pre-wrap; word-break: break-word; font-family: inherit; font-size: 11.5px; line-height: 1.6;
  color: var(--text);
}

.catalog-progress-box { display: flex; flex-direction: column; gap: 6px; }
.catalog-progress-track { height: 6px; border-radius: 999px; background: var(--surface-soft); overflow: hidden; border: 1px solid var(--border); }
.catalog-progress-fill { height: 100%; background: var(--accent-gradient, var(--accent)); transition: width .15s ease; }
.catalog-progress-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 11px; color: var(--muted); }

.catalog-card-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  margin-top: auto; padding-top: 6px; border-top: 1px solid var(--border);
}
.catalog-links { display: flex; align-items: center; gap: 10px; }
.link-btn {
  display: inline-flex; align-items: center; gap: 4px; padding: 0; border: 0;
  background: transparent; color: var(--accent); font-size: 11.5px; cursor: pointer;
}
.link-btn:hover { text-decoration: underline; }

@media (max-width: 720px) {
  .add-source-grid { grid-template-columns: 1fr; }
}
</style>
