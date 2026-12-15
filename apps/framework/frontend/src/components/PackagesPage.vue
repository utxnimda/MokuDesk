<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  Archive,
  ArrowUpCircle,
  Check,
  ChevronDown,
  Download,
  FolderSearch,
  Globe,
  Layers,
  LoaderCircle,
  Package,
  RefreshCw,
  Settings2,
} from '@lucide/vue';
import { errorMessage, type HostAdapter, type Settings } from '../core/host';
import {
  canOpenPackage,
  canSelectPackage,
  deriveSwitchCandidates,
  safeRepositoryLink,
  selectedPackage,
  type CatalogCheckReport,
  type DownloadProgressEvent,
  type InstalledModule,
  type PackageCatalog,
  type PackageUpdatesScan,
  type PackageVersion,
  type RemoteUpdateSummary,
} from '../core/packages';
import PluginCatalogPanel from './PluginCatalogPanel.vue';

const props = defineProps<{
  host: HostAdapter;
  catalog: PackageCatalog;
  loading: boolean;
  scanReport?: PackageUpdatesScan | null;
  scanning?: boolean;
  remoteReport?: CatalogCheckReport | null;
  checkingRemote?: boolean;
  remoteEnabled?: boolean;
  downloads?: Record<string, DownloadProgressEvent>;
  initialTab?: 'installed' | 'library';
}>();
const emit = defineEmits<{
  changed: [catalog: PackageCatalog];
  settingsChanged: [settings: Settings];
  refresh: [];
  open: [id: string];
  scanUpdates: [];
  checkRemoteUpdates: [force: boolean];
  openSwitchPrompt: [];
  openUpdateSettings: [];
  importedNew: [moduleIds: string[]];
}>();

const activeTab = ref<'installed' | 'library'>(props.initialTab ?? 'installed');
watch(
  () => props.initialTab,
  (val) => {
    if (val) activeTab.value = val;
  },
);

const pending = ref('');
const failure = ref('');
const success = ref('');
const imports = computed(() => [...props.catalog.imports].reverse());
const versionsOpen = ref<Record<string, boolean>>({});
const switchableCount = computed(() =>
  deriveSwitchCandidates(props.catalog).filter((item) => item.recommended).length,
);
const installableCount = computed(() =>
  (props.scanReport?.installCandidates ?? []).filter((item) => item.compatible).length,
);
const remoteUpdates = computed<RemoteUpdateSummary[]>(() =>
  (props.remoteReport?.availableUpdates ?? []).filter((u) => !u.dismissed),
);
const remoteUpdateByModule = computed(() => {
  const map = new Map<string, RemoteUpdateSummary>();
  for (const item of props.remoteReport?.availableUpdates ?? []) {
    if (!map.has(item.moduleId)) map.set(item.moduleId, item);
  }
  return map;
});

const statusLabel = (status: string) => ({ installed: '已安装', duplicate: '重复包，已保留', rejected: '校验未通过' }[status] ?? status);
const stateLabel = (state: string) => ({ loading: '正在加载', running: '运行中', disabled: '已停用', stopped: '未运行', unselected: '未选择版本', switching: '正在切换', busy: '处理中', failed: '启动失败' }[state] ?? state);
const originLabel = (ver: PackageVersion | undefined) => {
  if (!ver) return '';
  if (ver.source === 'bundled') return '随应用提供';
  if (ver.originSourceId === 'official') return '官方插件库';
  if (ver.originSourceId) return '个人插件源';
  return '本机导入';
};
const importDate = (milliseconds: number) => Number.isFinite(milliseconds) ? new Date(milliseconds).toLocaleString(undefined, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) : '时间未知';

async function perform(key: string, action: () => Promise<PackageCatalog>, message: string) {
  if (pending.value) return null;
  pending.value = key;
  failure.value = '';
  success.value = '';
  try {
    const catalog = await action();
    emit('changed', catalog);
    success.value = message;
    return catalog;
  } catch (error) {
    failure.value = errorMessage(error);
    return null;
  } finally {
    pending.value = '';
  }
}

async function importFile() {
  const previousImportIds = new Set(props.catalog.imports.map((item) => item.id));
  const next = await perform('import', () => props.host.importPackage(), '已读取功能包目录。导入结果和原文件保留位置见下方记录。');
  if (next) {
    const newlyInstalled = next.imports
      .filter((entry) => !previousImportIds.has(entry.id) && entry.status === 'installed' && entry.moduleId)
      .map((entry) => entry.moduleId as string);
    if (newlyInstalled.length) emit('importedNew', newlyInstalled);
  }
}

async function toggle(module: InstalledModule) {
  await perform(module.id, () => props.host.setPackageEnabled(module.id, !module.enabled), module.enabled ? `${module.label}已停用；文件和版本仍保留。` : `${module.label}已启用。`);
}

async function select(module: InstalledModule, version: PackageVersion) {
  if (!canSelectPackage(module, version)) return;
  await perform(module.id, () => props.host.selectPackage(module.id, version.version, version.digest), `${module.label}已选择 v${version.version}。其他功能保持原版本。`);
}

async function quickUpdateModule(update: RemoteUpdateSummary) {
  if (!props.host.downloadCatalogModule || pending.value) return;
  pending.value = `dl:${update.moduleId}`;
  failure.value = '';
  success.value = '';
  try {
    const downloadId = `quick-${update.moduleId}-${Date.now()}`;
    const res = await props.host.downloadCatalogModule({
      downloadId,
      sourceId: update.sourceId,
      moduleId: update.moduleId,
      version: update.latestVersion,
      allowSourceOverride: false,
    });
    emit('changed', res.catalog);
    success.value = `已下载并校验安装 ${update.label} v${update.latestVersion}。`;
    if (res.receipt.status === 'installed') {
      emit('importedNew', [update.moduleId]);
    }
    emit('checkRemoteUpdates', false);
  } catch (error) {
    failure.value = `下载更新失败：${errorMessage(error)}`;
  } finally {
    pending.value = '';
  }
}

async function dismissModuleUpdate(update: RemoteUpdateSummary) {
  if (!props.host.dismissCatalogUpdate || pending.value) return;
  try {
    const saved = await props.host.dismissCatalogUpdate('module', update.latestVersion, update.moduleId);
    emit('settingsChanged', saved);
    emit('checkRemoteUpdates', false);
  } catch (error) {
    failure.value = errorMessage(error);
  }
}

function openLibraryTab() {
  activeTab.value = 'library';
  if (!props.remoteReport && props.host.available && props.remoteEnabled !== false) {
    emit('checkRemoteUpdates', false);
  }
}
</script>

<template>
  <div class="page-stack packages-page">
    <div class="page-intro packages-intro">
      <div>
        <p class="eyebrow">MODULE LIBRARY</p>
        <h2>功能管理</h2>
        <p>每个功能独立启用、选择版本；可从官方插件库、个人链接源或本地 .ndpkg 安装与更新。</p>
      </div>
      <div class="button-row">
        <button
          class="button button-quiet"
          :disabled="!host.available || Boolean(pending)"
          @click="emit('openUpdateSettings')"
        >
          <Settings2 :size="15" />
          更新设置
        </button>
        <button
          class="button button-secondary"
          :disabled="!host.available || Boolean(pending) || loading || scanning"
          @click="emit('scanUpdates')"
        >
          <LoaderCircle v-if="scanning" :size="16" class="spinning" />
          <FolderSearch v-else :size="16" />
          {{ scanning ? '正在扫描…' : '扫描本地更新' }}
        </button>
        <button
          class="button button-primary"
          :disabled="!host.available || Boolean(pending) || loading"
          @click="importFile"
        >
          <LoaderCircle v-if="pending === 'import'" :size="16" class="spinning" />
          <Download v-else :size="16" />
          导入 .ndpkg
        </button>
      </div>
    </div>

    <!-- Main Sub-tabs: Installed vs Plugin Catalog -->
    <div class="packages-subtabs" role="tablist" aria-label="功能管理视图">
      <button
        type="button"
        role="tab"
        class="packages-subtab"
        :class="{ active: activeTab === 'installed' }"
        :aria-selected="activeTab === 'installed'"
        @click="activeTab = 'installed'"
      >
        <Package :size="15" />
        <span>已安装功能</span>
        <span class="subtab-count">{{ catalog.modules.length }}</span>
      </button>
      <button
        type="button"
        role="tab"
        class="packages-subtab"
        :class="{ active: activeTab === 'library' }"
        :aria-selected="activeTab === 'library'"
        @click="openLibraryTab"
      >
        <Globe :size="15" />
        <span>插件库（官方 / 个人源）</span>
        <span v-if="remoteUpdates.length > 0" class="subtab-badge">{{ remoteUpdates.length }} 个更新</span>
      </button>
    </div>

    <!-- Tab 2: Remote Plugin Catalog -->
    <PluginCatalogPanel
      v-if="activeTab === 'library'"
      :host="host"
      :report="remoteReport ?? null"
      :checking="Boolean(checkingRemote)"
      :remote-enabled="remoteEnabled !== false"
      :downloads="downloads ?? {}"
      @refresh="emit('checkRemoteUpdates', $event)"
      @settings-changed="emit('settingsChanged', $event)"
      @catalog-changed="emit('changed', $event)"
      @downloaded="emit('importedNew', [$event])"
      @open-update-settings="emit('openUpdateSettings')"
    />

    <!-- Tab 1: Installed Modules -->
    <template v-else>
      <div v-if="installableCount > 0 || switchableCount > 0 || remoteUpdates.length > 0" class="alert update-inline-banner" role="status">
        <div>
          <strong>发现可用更新</strong>
          <span>
            <template v-if="remoteUpdates.length > 0">插件库有 {{ remoteUpdates.length }} 个新版本可下载</template>
            <template v-if="remoteUpdates.length > 0 && (installableCount > 0 || switchableCount > 0)">；</template>
            <template v-if="installableCount > 0">本地目录有 {{ installableCount }} 个待安装包体</template>
            <template v-if="installableCount > 0 && switchableCount > 0">，</template>
            <template v-if="switchableCount > 0">{{ switchableCount }} 个已安装应用可切换到新版本</template>。
          </span>
        </div>
        <div class="button-row">
          <button v-if="remoteUpdates.length > 0" class="button button-primary button-small" @click="openLibraryTab">
            前往插件库查看 ({{ remoteUpdates.length }})
          </button>
          <button v-if="installableCount > 0" class="button button-primary button-small" :disabled="scanning" @click="emit('scanUpdates')">
            查看并安装 ({{ installableCount }})
          </button>
          <button v-if="switchableCount > 0" class="button button-secondary button-small" @click="emit('openSwitchPrompt')">
            切换到新版本 ({{ switchableCount }})
          </button>
        </div>
      </div>

      <div v-if="failure" class="alert alert-error" role="alert"><strong>操作未完成</strong><span>{{ failure }}</span><span>当前选择以宿主返回的状态为准。可刷新后重试。</span></div>
      <div v-if="success" class="alert alert-success" role="status">{{ success }}</div>
      <div class="section-heading">
        <div><p class="eyebrow">INSTALLED</p><h3>已安装功能 <span class="count-label">{{ catalog.modules.length }}</span></h3></div>
        <div class="button-row">
          <button
            v-if="remoteEnabled !== false"
            class="button button-quiet button-small"
            :disabled="!host.available || Boolean(checkingRemote) || Boolean(pending)"
            @click="emit('checkRemoteUpdates', true)"
          >
            <LoaderCircle v-if="checkingRemote" :size="14" class="spinning" />
            <Globe v-else :size="14" />
            {{ checkingRemote ? '检查云端版本…' : '检查插件库更新' }}
          </button>
          <button class="button button-quiet button-small" :disabled="!host.available || loading || Boolean(pending)" @click="$emit('refresh')">
            <RefreshCw :size="14" />刷新
          </button>
        </div>
      </div>

      <div v-if="!catalog.modules.length" class="panel package-empty">
        <Package :size="30" :stroke-width="1.4" />
        <h3>{{ loading ? '正在读取功能目录…' : '还没有可显示的功能包' }}</h3>
        <p>{{ host.available ? '可前往上方「插件库」一键浏览安装官方/个人源插件，或选择本地 .ndpkg 文件导入。' : '浏览器预览无法读取或导入本机功能包。请在桌面应用中使用。' }}</p>
        <button v-if="host.available" type="button" class="button button-primary button-small" @click="openLibraryTab">
          <Globe :size="14" />浏览插件库
        </button>
      </div>

      <article v-for="module in catalog.modules" :key="module.id" class="panel package-card">
        <div class="package-card-head">
          <div class="package-card-icon"><Package :size="22" :stroke-width="1.5" /></div>
          <div class="package-card-title"><h3>{{ module.label }}</h3><code>{{ module.id }}</code></div>
          <label class="package-enable">
            <span>{{ module.enabled ? '已启用' : '已停用' }}</span>
            <input type="checkbox" class="switch" :aria-label="`启用${module.label}`" :checked="module.enabled" :disabled="!host.available || Boolean(pending) || (!module.enabled && !selectedPackage(module)?.compatible)" @change="toggle(module)" />
          </label>
        </div>

        <div class="package-current">
          <span>当前选择</span>
          <strong>{{ module.selectedVersion ? `v${module.selectedVersion}` : '尚未选择版本' }}</strong>
          <span v-if="selectedPackage(module)" class="outline-tag">{{ originLabel(selectedPackage(module)) }}</span>
          <span class="package-state">{{ stateLabel(module.state) }}</span>
        </div>

        <!-- Inline remote update bar for this module -->
        <div v-if="remoteUpdateByModule.get(module.id)" class="module-remote-update-bar">
          <div class="module-remote-update-info">
            <ArrowUpCircle :size="15" />
            <span>
              <strong>发现新版本 v{{ remoteUpdateByModule.get(module.id)!.latestVersion }}</strong>
              <small>（来源：{{ remoteUpdateByModule.get(module.id)!.sourceName }}）</small>
            </span>
          </div>
          <div class="button-row">
            <button
              type="button"
              class="button button-primary button-small"
              :disabled="!host.available || Boolean(pending)"
              @click="quickUpdateModule(remoteUpdateByModule.get(module.id)!)"
            >
              <LoaderCircle v-if="pending === `dl:${module.id}`" :size="13" class="spinning" />
              <Download v-else :size="13" />
              {{ pending === `dl:${module.id}` ? '下载校验中…' : '下载并安装' }}
            </button>
            <button
              v-if="!remoteUpdateByModule.get(module.id)!.dismissed"
              type="button"
              class="button button-quiet button-small"
              :disabled="Boolean(pending)"
              @click="dismissModuleUpdate(remoteUpdateByModule.get(module.id)!)"
            >
              忽略此版
            </button>
          </div>
        </div>

        <p v-if="module.error" class="package-error" role="status">{{ module.error }}</p>
        <div v-if="module.lastError" class="alert alert-error" role="status"><strong>最近一次加载失败</strong><span>{{ module.lastError }}</span><span>这是保留的失败记录；当前生效版本以上方「当前选择」为准。</span></div>
        <div class="package-card-actions">
          <button class="button button-secondary button-small" @click="versionsOpen[module.id] = !versionsOpen[module.id]">
            <Layers :size="14" />{{ module.versions.length }} 个版本<ChevronDown :size="13" :class="{ flipped: versionsOpen[module.id] }" />
          </button>
          <button class="button button-primary button-small" :disabled="!canOpenPackage(module) || Boolean(pending)" @click="$emit('open', module.id)">打开功能</button>
        </div>
        <div v-if="versionsOpen[module.id]" class="package-versions">
          <div v-for="version in module.versions" :key="version.digest" class="package-version-row">
            <div>
              <strong>v{{ version.version }}</strong>
              <span class="version-source">{{ originLabel(version) }}</span>
              <code :title="version.digest">{{ version.digest.slice(0, 16) }}…</code>
              <div class="package-provenance">
                <span v-if="version.sourceCommit" :title="version.sourceCommit">Git {{ version.sourceCommit.slice(0, 10) }}</span>
                <span v-else>Git 来源未提供</span>
                <span v-if="version.sourceDirty" class="source-dirty">含未提交修改</span>
                <a v-if="safeRepositoryLink(version.sourceRepository)" :href="safeRepositoryLink(version.sourceRepository)" target="_blank" rel="noopener noreferrer">来源仓库 ↗</a>
              </div>
              <p v-if="version.error" class="package-error">{{ version.error }}</p>
            </div>
            <span v-if="module.selectedDigest === version.digest" class="package-selected"><Check :size="14" />当前选择</span>
            <button v-else class="button button-secondary button-small" :disabled="!host.available || Boolean(pending) || !canSelectPackage(module, version)" @click="select(module, version)">{{ version.compatible ? '使用此版本' : '不兼容' }}</button>
          </div>
        </div>
      </article>

      <section class="panel import-history">
        <div class="panel-heading"><div class="panel-title"><Archive :size="18" /><h3>导入记录</h3></div><span class="panel-caption">{{ imports.length }} 条 · 原文件保留</span></div>
        <p v-if="!imports.length" class="panel-description">尚无导入记录。失败和重复导入会保留原因，不覆盖已安装版本。</p>
        <details v-for="entry in imports" :key="entry.id" class="import-entry" :open="entry.status === 'rejected'">
          <summary><span class="import-status" :class="entry.status">{{ statusLabel(entry.status) }}</span><strong>{{ entry.fileName }}</strong><time>{{ importDate(entry.createdAt) }}</time></summary>
          <div class="import-details"><p v-if="entry.moduleId">{{ entry.moduleId }} · {{ entry.version ? `v${entry.version}` : '版本未知' }}</p><p v-if="entry.error" class="package-error">{{ entry.error }}</p><label>原文件保留位置<code>{{ entry.storedPath }}</code></label><label v-if="entry.digest">包摘要<code>{{ entry.digest }}</code></label></div>
        </details>
      </section>
    </template>
  </div>
</template>

<style>
.packages-subtabs {
  display: inline-flex; flex-wrap: wrap; gap: 8px; padding: 5px;
  border-radius: 12px; border: 1px solid var(--border); background: var(--surface);
  align-self: flex-start;
}
.packages-subtab {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 8px 14px; border-radius: 8px; border: 1px solid transparent;
  background: transparent; color: var(--muted); font-size: 13px; font-weight: 550; cursor: pointer;
  transition: all .15s ease;
}
.packages-subtab:hover { color: var(--text); background: var(--surface-soft); }
.packages-subtab.active {
  color: var(--accent); background: var(--accent-soft);
  border-color: color-mix(in srgb, var(--accent) 35%, transparent);
}
.subtab-count {
  font-size: 11px; padding: 1px 6px; border-radius: 999px;
  background: var(--surface-soft); color: var(--muted);
}
.subtab-badge {
  font-size: 10.5px; padding: 2px 7px; border-radius: 999px;
  background: var(--accent); color: var(--on-accent, #fff); font-weight: 600;
}
.module-remote-update-bar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 10px; padding: 9px 12px; border-radius: 9px;
  border: 1px solid color-mix(in srgb, var(--accent) 38%, var(--border));
  background: var(--accent-soft);
}
.module-remote-update-info {
  display: inline-flex; align-items: center; gap: 8px; color: var(--accent); font-size: 12.5px;
}
.module-remote-update-info small { color: var(--muted); font-size: 11.5px; margin-left: 4px; }
</style>
