<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Check, FolderPlus, FolderSearch, Globe, Layers, LoaderCircle, Monitor, RefreshCw, RotateCcw, Save, Sparkles, Trash2 } from '@lucide/vue';
import type { Appearance } from '../../../module-sdk/src/index';
import { clonePackageUpdateSettings, errorMessage, type HostAdapter, type Settings, type StageVisual, type Theme, type UIStyle } from '../core/host';
import type { PackageUpdatesScan } from '../core/packages';
import { STAGE_VISUAL_PRESETS } from '../core/stage-visuals';
import { UI_STYLE_PRESETS } from '../core/ui-styles';
import CompanionSettings from './CompanionSettings.vue';
import GeneralAISettings from './GeneralAISettings.vue';
import LumenSelect from './LumenSelect.vue';
import RemoteAccessSettings from './RemoteAccessSettings.vue';
import StageDynamicGraphic from './StageDynamicGraphic.vue';
import { clonePersonalization, type Personalization } from '../core/personalization';
import type { CompanionCatalog } from '../companions/contracts';

const props = defineProps<{
  host: HostAdapter;
  settings: Settings;
  settingsReady: boolean;
  companions?: CompanionCatalog;
  scanReport?: PackageUpdatesScan | null;
  scanning?: boolean;
  checkingRemote?: boolean;
  initialSection?: string;
}>();
const emit = defineEmits<{
  saved: [settings: Settings];
  previewTheme: [theme: Theme];
  previewStyle: [style: UIStyle];
  previewFrosted: [frosted: boolean];
  previewStageVisual: [visual: StageVisual];
  previewPersonalization: [value: Personalization];
  scanUpdates: [];
  checkRemoteUpdates: [force: boolean];
  openPluginLibrary: [];
}>();
function copySettings(value: Settings): Settings {
  return {
    ...value,
    frostedGlass: value.frostedGlass ?? false,
    stageVisual: value.stageVisual ?? 'orbit',
    personalization: clonePersonalization(value.personalization),
    packageUpdates: clonePackageUpdateSettings(value.packageUpdates),
  };
}
const draft = ref<Settings>(copySettings(props.settings));
const mirrorUrlDraft = ref<string>(props.settings.packageUpdates?.officialCatalogUrl ?? '');
let previousSettings = copySettings(props.settings);
const saving = ref(false); const failure = ref(''); const saved = ref(false);
const updateBusy = ref(false); const updateNotice = ref(''); const updateError = ref('');
const locked = computed(() => saving.value);
const section = ref(props.initialSection || 'style');
watch(() => props.initialSection, (value) => { if (value) section.value = value; });
const showStylePicker = computed(() => UI_STYLE_PRESETS.length > 1);
const sections = computed(() => [
  { id: 'style', label: showStylePicker.value ? '风格与视觉' : '配色与视觉' },
  { id: 'companion', label: '宠物陪伴' },
  { id: 'ai', label: '通用 AI' },
  { id: 'remote', label: '手机远程' },
  { id: 'updates', label: '包体与更新' },
  { id: 'window', label: '窗口行为' },
]);
const dirty = computed(() => draft.value.theme !== props.settings.theme
  || draft.value.uiStyle !== props.settings.uiStyle
  || draft.value.frostedGlass !== (props.settings.frostedGlass ?? false)
  || draft.value.stageVisual !== (props.settings.stageVisual ?? 'orbit')
  || draft.value.closeToTray !== props.settings.closeToTray);
function mergeSettings(value: Settings) {
  const current = draft.value;
  const incoming = copySettings(value);
  // Preserve only locally edited appearance fields; pet state always comes from the host.
  if (current.theme !== previousSettings.theme) incoming.theme = current.theme;
  if (current.uiStyle !== previousSettings.uiStyle) incoming.uiStyle = current.uiStyle;
  if (current.frostedGlass !== previousSettings.frostedGlass) incoming.frostedGlass = current.frostedGlass;
  if (current.stageVisual !== previousSettings.stageVisual) incoming.stageVisual = current.stageVisual;
  if (current.closeToTray !== previousSettings.closeToTray) incoming.closeToTray = current.closeToTray;
  previousSettings = copySettings(value);
  draft.value = incoming;
  mirrorUrlDraft.value = incoming.packageUpdates.officialCatalogUrl ?? '';
}
watch(() => props.settings, mergeSettings, { deep: true });
const previewPalette = computed<Appearance>(() => (draft.value.theme === 'system' ? 'ocean' : draft.value.theme));
const themes = [
  { id: 'ocean', label: '海盐极光', description: '默认推荐 · 冰蓝天青光场与晶透玻璃' },
  { id: 'sakura', label: '樱月星光', description: '柔雾樱粉光场，搭配星月 阿沐更和谐' },
  { id: 'light', label: '晴空晶白', description: '高洁冰白纸感，极简低彩度专注办公' },
  { id: 'dusk', label: '暮霭柔暗', description: '柔和暮蓝深灰光场，比曜石暗夜更明亮通透' },
  { id: 'dark', label: '曜石暗夜', description: '低眩光中性曜石黑，夜间舒适高对比' },
  { id: 'system', label: '跟随系统', description: '自动跟随 Windows 明暗模式切换' },
] satisfies Array<{ id: Theme; label: string; description: string }>;

function selectTheme(theme: Theme) { if (locked.value) return; draft.value.theme = theme; saved.value = false; emit('previewTheme', theme); }
function selectStyle(style: UIStyle) {
  if (locked.value) return;
  draft.value.uiStyle = style;
  saved.value = false;
  emit('previewStyle', style);
}
function toggleFrostedGlass(event: Event) {
  if (locked.value) return;
  const checked = (event.target as HTMLInputElement).checked;
  draft.value.frostedGlass = checked;
  saved.value = false;
  emit('previewFrosted', checked);
}
function selectStageVisual(visual: StageVisual) {
  if (locked.value) return;
  draft.value.stageVisual = visual;
  saved.value = false;
  emit('previewStageVisual', visual);
}
function personalize(value: Personalization) {
  if (saving.value) return;
  draft.value.personalization = clonePersonalization(value);
  saved.value = false;
  emit('previewPersonalization', clonePersonalization(value));
}
function companionSaved(settings: Settings) {
  mergeSettings(settings);
  // App receives authoritative settings, while its active preview keeps this form's edits.
  emit('saved', settings);
  emit('previewTheme', draft.value.theme);
  emit('previewStyle', draft.value.uiStyle);
  emit('previewFrosted', draft.value.frostedGlass);
  emit('previewStageVisual', draft.value.stageVisual);
}
async function save() {
  if (!props.settingsReady || locked.value) return;
  saving.value = true; failure.value = ''; saved.value = false;
  try { const settings = await props.host.saveAppearance(copySettings(draft.value)); emit('saved', settings); saved.value = true; }
  catch (error) { failure.value = errorMessage(error); }
  finally { saving.value = false; }
}
async function toggleAutoPrompt(event: Event) {
  if (!props.host.available || !props.settingsReady || updateBusy.value) return;
  const enabled = (event.target as HTMLInputElement).checked;
  updateBusy.value = true; updateError.value = ''; updateNotice.value = '';
  try {
    const next = await props.host.savePackageUpdates(enabled);
    emit('saved', next);
    updateNotice.value = enabled ? '已开启本地包体自动扫描与版本切换提示。' : '已关闭自动提示，仍可随时手动点击「立即扫描更新」。';
  } catch (error) {
    updateError.value = errorMessage(error);
  } finally {
    updateBusy.value = false;
  }
}
async function addScanDir() {
  if (!props.host.available || !props.settingsReady || updateBusy.value) return;
  updateBusy.value = true; updateError.value = ''; updateNotice.value = '';
  try {
    const beforeCount = draft.value.packageUpdates.scanDirectories.length;
    const next = await props.host.addPackageScanDir();
    emit('saved', next);
    if (next.packageUpdates.scanDirectories.length > beforeCount) {
      updateNotice.value = '已添加本地扫描目录。';
    }
  } catch (error) {
    updateError.value = errorMessage(error);
  } finally {
    updateBusy.value = false;
  }
}
async function removeScanDir(path: string) {
  if (!props.host.available || !props.settingsReady || updateBusy.value) return;
  updateBusy.value = true; updateError.value = ''; updateNotice.value = '';
  try {
    const next = await props.host.removePackageScanDir(path);
    emit('saved', next);
    updateNotice.value = '已移除该扫描目录。';
  } catch (error) {
    updateError.value = errorMessage(error);
  } finally {
    updateBusy.value = false;
  }
}
const builtInScanDirs = computed(() =>
  (props.scanReport?.directories ?? []).filter((item) => !item.removable),
);
const sourceLabel = (source: string) =>
  ({ inbox: '默认待装目录', 'app-packages': '应用 packages 目录', 'app-dir': '应用根目录', custom: '自定义目录' }[source] ?? source);

const remoteSources = computed(() => draft.value.packageUpdates.sources ?? []);
const dismissedCount = computed(() => {
  const modCount = Object.keys(draft.value.packageUpdates.dismissedModuleVersions ?? {}).length;
  return modCount + (draft.value.packageUpdates.dismissedAppVersion ? 1 : 0);
});
const intervalOptions = [
  { value: 0, label: '仅手动检查' },
  { value: 1, label: '每 1 小时' },
  { value: 6, label: '每 6 小时（推荐）' },
  { value: 12, label: '每 12 小时' },
  { value: 24, label: '每天一次' },
  { value: 168, label: '每周一次' },
];

async function saveRemotePref(
  patch: Partial<{
    remoteCheckEnabled: boolean;
    checkIntervalHours: number;
    includePrerelease: boolean;
    officialCatalogUrl: string | null;
  }>,
  noticeText: string,
) {
  if (!props.host.available || !props.settingsReady || !props.host.saveRemoteUpdates || updateBusy.value) return;
  updateBusy.value = true;
  updateError.value = '';
  updateNotice.value = '';
  try {
    const cur = clonePackageUpdateSettings(draft.value.packageUpdates);
    const next = await props.host.saveRemoteUpdates({
      remoteCheckEnabled: patch.remoteCheckEnabled ?? cur.remoteCheckEnabled,
      checkIntervalHours: patch.checkIntervalHours ?? cur.checkIntervalHours,
      includePrerelease: patch.includePrerelease ?? cur.includePrerelease,
      officialCatalogUrl:
        patch.officialCatalogUrl !== undefined ? patch.officialCatalogUrl : cur.officialCatalogUrl,
    });
    emit('saved', next);
    updateNotice.value = noticeText;
  } catch (error) {
    updateError.value = errorMessage(error);
  } finally {
    updateBusy.value = false;
  }
}

async function toggleRemoteEnabled(event: Event) {
  const enabled = (event.target as HTMLInputElement).checked;
  await saveRemotePref(
    { remoteCheckEnabled: enabled },
    enabled
      ? '已开启官方插件库与个人源自动版本检测（仅提醒，不自动静默下载）。'
      : '已关闭在线版本检测，当前完全离线运行。',
  );
  if (enabled) emit('checkRemoteUpdates', false);
}

async function changeCheckInterval(value: string) {
  const hours = Number(value);
  await saveRemotePref({ checkIntervalHours: hours }, '已更新自动检测周期。');
}

async function toggleIncludePrerelease(event: Event) {
  const enabled = (event.target as HTMLInputElement).checked;
  await saveRemotePref(
    { includePrerelease: enabled },
    enabled ? '已开启测试版（Beta / Pre-release）版本展示。' : '已切换为仅追踪稳定版（Stable）。',
  );
  emit('checkRemoteUpdates', false);
}

async function saveMirrorUrl() {
  const trimmed = mirrorUrlDraft.value.trim();
  await saveRemotePref(
    { officialCatalogUrl: trimmed || null },
    trimmed ? '已保存自定义官方插件库镜像地址。' : '已恢复使用内置官方插件库地址。',
  );
  emit('checkRemoteUpdates', false);
}

async function togglePersonalSourceInSettings(sourceId: string, enabled: boolean) {
  if (!props.host.available || !props.host.toggleCatalogSource || updateBusy.value) return;
  updateBusy.value = true;
  updateError.value = '';
  try {
    const next = await props.host.toggleCatalogSource(sourceId, enabled);
    emit('saved', next);
  } catch (error) {
    updateError.value = errorMessage(error);
  } finally {
    updateBusy.value = false;
  }
}

async function removePersonalSourceInSettings(sourceId: string) {
  if (!props.host.available || !props.host.removeCatalogSource || updateBusy.value) return;
  updateBusy.value = true;
  updateError.value = '';
  updateNotice.value = '';
  try {
    const next = await props.host.removeCatalogSource(sourceId);
    emit('saved', next);
    updateNotice.value = '已移除该个人插件源。';
  } catch (error) {
    updateError.value = errorMessage(error);
  } finally {
    updateBusy.value = false;
  }
}

async function clearDismissed() {
  if (!props.host.available || !props.host.clearDismissedUpdates || updateBusy.value) return;
  updateBusy.value = true;
  updateError.value = '';
  updateNotice.value = '';
  try {
    const next = await props.host.clearDismissedUpdates();
    emit('saved', next);
    updateNotice.value = '已恢复全部被忽略的版本更新提醒。';
    emit('checkRemoteUpdates', false);
  } catch (error) {
    updateError.value = errorMessage(error);
  } finally {
    updateBusy.value = false;
  }
}
</script>

<template>
  <div class="page-stack settings-page">
    <div class="page-intro settings-intro"><div><p class="eyebrow">MAKE IT YOURS</p><h2>设置与个性化</h2><p>让界面与陪伴适合你的使用习惯。</p></div><button class="button button-primary" :disabled="!host.available || !settingsReady || locked || !dirty" @click="save"><LoaderCircle v-if="saving" class="spinning" :size="16" /><Save v-else :size="16" />{{ saving ? '正在保存…' : '保存设置' }}</button></div>
    <div v-if="failure" class="alert alert-error" role="alert"><strong>保存失败</strong><span>{{ failure }}</span></div><div v-if="saved" class="alert alert-success" role="status">设置已保存。</div>
    <nav class="settings-sections" aria-label="设置分类"><button v-for="item in sections" :key="item.id" :class="{ active: section === item.id }" :aria-pressed="section === item.id" @click="section = item.id">{{ item.label }}</button></nav>
    <section v-if="showStylePicker" v-show="section === 'style'" class="panel ui-style-panel">
      <div class="panel-heading"><div class="panel-title"><Sparkles :size="17" /><h3>UE5 界面风格</h3></div><span class="panel-caption">{{ UI_STYLE_PRESETS.length }} 套 UE5 光场风格 · 即时预览</span></div>
      <div class="style-options" role="group" aria-label="界面风格">
        <button v-for="preset in UI_STYLE_PRESETS" :key="preset.id" class="style-option" :class="{ selected: draft.uiStyle === preset.id }" :disabled="locked" :aria-label="`${preset.label}风格`" :aria-pressed="draft.uiStyle === preset.id" @click="selectStyle(preset.id)">
          <span class="style-preview" :data-style-preview="preset.id" aria-hidden="true">
            <span class="mini-sidebar"><b></b><i></i><i></i><i></i></span>
            <span class="mini-main"><span class="mini-hero"><i></i><i></i><b></b></span><span class="mini-cards"><i></i><i></i><i></i></span></span>
            <span class="mini-sparkle">✦</span>
          </span>
          <span class="style-option-heading"><strong>{{ preset.label }}</strong><Check v-if="draft.uiStyle === preset.id" :size="15" aria-hidden="true" /><small v-else>{{ preset.caption }}</small></span>
          <span class="style-option-copy">{{ preset.description }}</span>
        </button>
      </div>
    </section>

    <section v-show="section === 'style'" class="panel appearance-panel">
      <div class="panel-heading"><div class="panel-title"><Sparkles :size="17" /><h3>配色主题</h3></div><span class="panel-caption">{{ themes.length }} 款配色 · 实时同步插件与桌面宠物</span></div>
      <div v-if="!showStylePicker" class="lumen-style-banner">
        <strong>UE5 LUMEN · 虚幻炫光</strong>
        <span>统一采用实时光场着色器、晶透毛玻璃与全息棱镜布局，切换配色实时同步所有插件与桌面宠物。</span>
      </div>
      <div class="theme-options" role="group" aria-label="显示主题">
        <button v-for="theme in themes" :key="theme.id" class="theme-option" :class="{ selected: draft.theme === theme.id }" :disabled="locked" :aria-label="theme.label" :aria-pressed="draft.theme === theme.id" @click="selectTheme(theme.id)">
          <span class="theme-preview" :class="{ 'theme-preview-system': theme.id === 'system' }" :data-theme-preview="theme.id === 'system' ? 'light' : theme.id" aria-hidden="true">
            <template v-if="theme.id === 'system'"><Monitor :size="23" :stroke-width="1.6" /></template>
            <template v-else><span class="theme-preview-sidebar"><i></i><i></i><i></i></span><span class="theme-preview-content"><span class="theme-preview-panel"><i></i><i></i><b></b></span></span></template>
          </span>
          <span class="theme-option-title">{{ theme.label }}<Check v-if="draft.theme === theme.id" class="theme-check" :size="14" aria-hidden="true" /></span>
          <span class="theme-option-description">{{ theme.description }}</span>
        </button>
      </div>
      <p class="inline-note">预览后点击右上角「保存设置」，下次启动自动延续，并同步到所有已打开的功能插件与桌面宠物。</p>
    </section>

    <section v-show="section === 'style'" class="panel visual-effects-panel">
      <div class="panel-heading">
        <div class="panel-title"><Layers :size="17" /><h3>磨砂质感与动态图形</h3></div>
        <span class="panel-caption">叠加当前主题 · 即时预览</span>
      </div>
      <label class="setting-row frosted-setting-row">
        <span>
          <strong>深度磨砂玻璃（叠加当前配色）</strong>
          <small>在海盐极光、樱月星光、晴空晶白或曜石暗夜任意主题上叠加高通透磨砂模糊层，底层流光柔和透出卡片，同时保持文字清晰并同步兼容插件。</small>
        </span>
        <input
          class="switch"
          type="checkbox"
          aria-label="深度磨砂玻璃"
          :checked="draft.frostedGlass"
          :disabled="locked"
          @change="toggleFrostedGlass"
        />
      </label>

      <div class="stage-visual-picker">
        <div class="stage-visual-head">
          <strong>工作台与纯净背景动态图形</strong>
          <small>无宠物时居于工作台主视口；开启宠物后自动缩小至未遮挡的左上角或右上角；进入「纯净背景」模式时自动占满整个背景画布。</small>
        </div>
        <div class="stage-visual-grid" role="radiogroup" aria-label="动态图形选择">
          <button
            v-for="preset in STAGE_VISUAL_PRESETS"
            :key="preset.id"
            type="button"
            role="radio"
            class="stage-visual-card"
            :class="{ selected: draft.stageVisual === preset.id }"
            :aria-checked="draft.stageVisual === preset.id"
            :disabled="locked"
            @click="selectStageVisual(preset.id)"
          >
            <span class="stage-visual-thumb">
              <StageDynamicGraphic :visual="preset.id" :palette="previewPalette" mode="preview" />
            </span>
            <span class="stage-visual-meta">
              <span class="stage-visual-title">
                <strong>{{ preset.label }}</strong>
                <Check v-if="draft.stageVisual === preset.id" :size="14" class="theme-check" aria-hidden="true" />
                <small v-else>{{ preset.code }}</small>
              </span>
              <span class="stage-visual-desc">{{ preset.description }}</span>
            </span>
          </button>
        </div>
      </div>
      <p class="inline-note">调整磨砂或动态图形后会立即生效预览，别忘了点击右上角「保存设置」永久保存。</p>
    </section>
    <GeneralAISettings v-if="section === 'ai'" :host="host" />
    <CompanionSettings v-if="section === 'companion'" :host="host" :catalog="companions" :model-value="draft.personalization.pet" :disabled="locked || (host.available && !settingsReady)" @update:model-value="personalize({ ...draft.personalization, pet: $event })" @saved="companionSaved" />
    <section v-show="section === 'updates'" class="panel">
      <div class="panel-heading">
        <div class="panel-title"><Globe :size="17" /><h3>在线插件库与版本自动检测</h3></div>
        <div class="button-row">
          <button
            type="button"
            class="button button-quiet button-small"
            :disabled="!host.available"
            @click="emit('openPluginLibrary')"
          >
            打开插件库
          </button>
          <button
            type="button"
            class="button button-secondary button-small"
            :disabled="!host.available || !settingsReady || updateBusy || Boolean(checkingRemote) || draft.packageUpdates.remoteCheckEnabled === false"
            @click="emit('checkRemoteUpdates', true)"
          >
            <LoaderCircle v-if="checkingRemote" :size="14" class="spinning" />
            <RefreshCw v-else :size="14" />
            {{ checkingRemote ? '检查中…' : '立即检查云端更新' }}
          </button>
        </div>
      </div>
      <p class="panel-description">
        默认通过主仓库自动发布的静态索引检测 MokuDesk 宿主与插件新版本（走 ETag 条件缓存、绝不静默下载执行）。你可以随时关闭此开关，完全离线使用。
      </p>
      <div v-if="updateError" class="alert alert-error" role="alert"><strong>设置未保存</strong><span>{{ updateError }}</span></div>
      <div v-if="updateNotice" class="alert alert-success" role="status">{{ updateNotice }}</div>

      <label class="setting-row">
        <span>
          <strong>启用官方插件库与个人源自动版本检测</strong>
          <small>默认开启；关闭后将不再发起任何联网索引检查，且仍保留本机已安装版本与本地目录扫描。</small>
        </span>
        <input
          class="switch"
          type="checkbox"
          aria-label="启用官方插件库与个人源自动版本检测"
          :checked="draft.packageUpdates.remoteCheckEnabled !== false"
          :disabled="!host.available || !settingsReady || updateBusy"
          @change="toggleRemoteEnabled"
        />
      </label>

      <div class="setting-row">
        <span>
          <strong>自动检查周期</strong>
          <small>启动后延迟 10 秒首次检查，并按此周期利用 ETag 缓存增量检查。</small>
        </span>
        <LumenSelect
          class="settings-select-wrap"
          aria-label="自动检查周期"
          align="right"
          :model-value="draft.packageUpdates.checkIntervalHours ?? 6"
          :options="intervalOptions"
          :disabled="!host.available || !settingsReady || updateBusy || draft.packageUpdates.remoteCheckEnabled === false"
          @update:model-value="changeCheckInterval"
        />
      </div>

      <label class="setting-row">
        <span>
          <strong>接收测试版（Beta / Pre-release）</strong>
          <small>默认仅追踪稳定版；开启后在插件库中也展示测试渠道版本。</small>
        </span>
        <input
          class="switch"
          type="checkbox"
          aria-label="接收测试版更新"
          :checked="Boolean(draft.packageUpdates.includePrerelease)"
          :disabled="!host.available || !settingsReady || updateBusy || draft.packageUpdates.remoteCheckEnabled === false"
          @change="toggleIncludePrerelease"
        />
      </label>

      <div class="mirror-row">
        <label class="mirror-field">
          <strong>官方插件库镜像地址（可选）</strong>
          <small>留空默认使用主仓库自动发布的静态索引；网络受限时可填入自建或镜像的 https:// catalog.json 链接。</small>
          <div class="mirror-input-bar">
            <input
              v-model="mirrorUrlDraft"
              type="url"
              class="settings-text-input"
              placeholder="留空使用默认官方地址（https://utxnimda.github.io/MokuDesk/catalog.json）"
              :disabled="!host.available || !settingsReady || updateBusy"
            />
            <button
              type="button"
              class="button button-secondary button-small"
              :disabled="!host.available || !settingsReady || updateBusy"
              @click="saveMirrorUrl"
            >
              保存地址
            </button>
          </div>
        </label>
      </div>

      <div class="scan-dirs-block">
        <div class="scan-dirs-head">
          <div>
            <h4>已添加的个人插件源（{{ remoteSources.length }}）</h4>
            <p class="inline-note">支持静态 catalog.json 链接或 GitHub 仓库地址。可在「功能管理 → 插件库」中探测并添加新源。</p>
          </div>
          <button
            v-if="dismissedCount > 0"
            type="button"
            class="button button-quiet button-small"
            :disabled="!host.available || updateBusy"
            @click="clearDismissed"
          >
            <RotateCcw :size="13" />恢复已忽略提醒（{{ dismissedCount }}）
          </button>
        </div>
        <ul v-if="remoteSources.length" class="scan-dir-list">
          <li v-for="src in remoteSources" :key="src.id" class="scan-dir-item">
            <div class="scan-dir-info">
              <strong>{{ src.name }}</strong>
              <span class="subtle-badge">{{ src.kind === 'github-repo' ? 'GitHub 仓库' : '静态索引' }}</span>
              <code>{{ src.url }}</code>
            </div>
            <div class="button-row">
              <input
                type="checkbox"
                class="switch"
                :aria-label="`启用个人插件源 ${src.name}`"
                :checked="src.enabled"
                :disabled="!host.available || updateBusy"
                @change="togglePersonalSourceInSettings(src.id, !src.enabled)"
              />
              <button
                type="button"
                class="button button-quiet button-small"
                :aria-label="`移除个人插件源 ${src.name}`"
                :disabled="!host.available || updateBusy"
                @click="removePersonalSourceInSettings(src.id)"
              >
                <Trash2 :size="13" />移除
              </button>
            </div>
          </li>
        </ul>
        <p v-else class="inline-note">尚未添加个人插件源。前往「功能管理 → 插件库」即可粘贴链接添加。</p>
      </div>
    </section>

    <section v-show="section === 'updates'" class="panel">
      <div class="panel-heading">
        <div class="panel-title"><FolderSearch :size="17" /><h3>本地包体扫描与版本提示</h3></div>
        <button
          type="button"
          class="button button-secondary button-small"
          :disabled="!host.available || !settingsReady || updateBusy || scanning"
          @click="emit('scanUpdates')"
        >
          <LoaderCircle v-if="scanning" :size="14" class="spinning" />
          <FolderSearch v-else :size="14" />
          {{ scanning ? '正在扫描…' : '立即扫描更新' }}
        </button>
      </div>
      <p class="panel-description">仅扫描本机目录中的 .ndpkg 文件，不进行联网下载，也不会在未经你确认前静默安装或切换版本。</p>
      <label class="setting-row">
        <span>
          <strong>自动扫描并提示安装 / 切换新版本</strong>
          <small>开启后，启动或切回 MokuDesk 时会自动检查更新包体并提示一键安装与切换；关闭后不再自动弹窗提示。</small>
        </span>
        <input
          class="switch"
          type="checkbox"
          aria-label="自动扫描并提示安装和切换新版本"
          :checked="draft.packageUpdates.autoPrompt"
          :disabled="!host.available || !settingsReady || updateBusy"
          @change="toggleAutoPrompt"
        />
      </label>

      <div class="scan-dirs-block">
        <div class="scan-dirs-head">
          <div>
            <h4>自定义扫描目录</h4>
            <p class="inline-note">添加存放本地 .ndpkg 包体的目录（例如打包输出目录或下载文件夹），最多支持 32 个目录。</p>
          </div>
          <button
            type="button"
            class="button button-secondary button-small"
            :disabled="!host.available || !settingsReady || updateBusy"
            @click="addScanDir"
          >
            <FolderPlus :size="14" />添加扫描目录
          </button>
        </div>

        <ul v-if="draft.packageUpdates.scanDirectories.length" class="scan-dir-list">
          <li v-for="dir in draft.packageUpdates.scanDirectories" :key="dir" class="scan-dir-item">
            <div class="scan-dir-info">
              <code>{{ dir }}</code>
              <span class="subtle-badge">自定义目录</span>
            </div>
            <button
              type="button"
              class="button button-quiet button-small"
              :aria-label="`移除扫描目录 ${dir}`"
              :disabled="!host.available || !settingsReady || updateBusy"
              @click="removeScanDir(dir)"
            >
              <Trash2 :size="13" />移除
            </button>
          </li>
        </ul>
        <p v-else class="inline-note">尚未添加自定义扫描目录。你可以点击「添加扫描目录」选择常用的本地包体目录。</p>

        <div v-if="builtInScanDirs.length" class="scan-builtin-list">
          <h4>内置扫描位置</h4>
          <ul class="scan-dir-list">
            <li v-for="item in builtInScanDirs" :key="item.path" class="scan-dir-item">
              <div class="scan-dir-info">
                <code>{{ item.path }}</code>
                <span class="subtle-badge">{{ sourceLabel(item.source) }}</span>
                <span class="inline-note">{{ item.exists ? `发现 ${item.packageFiles} 个 .ndpkg` : '目录未创建' }}</span>
              </div>
            </li>
          </ul>
        </div>
        <p v-else class="inline-note">除自定义目录外，扫描时也会自动检查应用数据目录下的 <code>module-packages/inbox</code> 与应用同级的 <code>packages</code> 目录。</p>
      </div>
    </section>
    <RemoteAccessSettings v-if="section === 'remote'" :host="host" />
    <RemoteAccessSettings v-if="section === 'remote'" :host="host" />
    <section v-show="section === 'window'" class="panel"><div class="panel-heading"><h3>窗口行为</h3></div><label class="setting-row"><span><strong>关闭窗口时收起到托盘</strong><small>保留应用运行。需要结束应用时，使用托盘菜单中的「退出」。</small></span><input v-model="draft.closeToTray" class="switch" type="checkbox" :disabled="!host.available || !settingsReady || locked" @change="saved = false" /></label></section>
    <div class="settings-footer"><p v-if="!host.available" class="inline-note">风格与配色只在本次浏览器预览中生效，不会写入桌面设置。</p><p v-else-if="!settingsReady" class="inline-note">尚未成功读取本机设置。请先重试读取，再进行保存。</p><p v-else class="inline-note">未保存的外观在离开设置时恢复。设置保存在本机应用数据目录。</p></div>
  </div>
</template>

<style scoped>
.settings-page .ui-style-panel .style-options { grid-template-columns: repeat(auto-fit, minmax(min(180px, 100%), 1fr)); }
.frosted-setting-row { margin-bottom: 18px; }
.stage-visual-picker { display: flex; flex-direction: column; gap: 12px; }
.stage-visual-head { display: flex; flex-direction: column; gap: 4px; }
.stage-visual-head strong { font-size: 13.5px; color: var(--text); }
.stage-visual-head small { font-size: 11.5px; color: var(--muted); line-height: 1.6; }
.stage-visual-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
.stage-visual-card {
  display: flex; flex-direction: column; gap: 10px; padding: 12px; text-align: left;
  border-radius: 13px; border: 1px solid var(--border); background: var(--surface-soft); color: var(--text);
  cursor: pointer; transition: border-color .16s ease, background-color .16s ease, box-shadow .16s ease, transform .16s ease;
}
.stage-visual-card:hover:not(:disabled) { border-color: var(--accent); transform: translateY(-1px); }
.stage-visual-card.selected {
  border-color: var(--accent); background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent), 0 8px 20px color-mix(in srgb, var(--accent) 18%, transparent);
}
.stage-visual-thumb {
  display: block; width: 100%; height: 92px; border-radius: 9px; overflow: hidden;
  border: 1px solid var(--border); background: var(--bg);
}
.stage-visual-meta { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.stage-visual-title { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.stage-visual-title strong { font-size: 13px; font-weight: 620; }
.stage-visual-title small { font-size: 9.5px; font-family: "Cascadia Code", Consolas, monospace; color: var(--muted); letter-spacing: 0.4px; }
.stage-visual-desc { font-size: 11px; color: var(--muted); line-height: 1.55; }
.settings-select-wrap { min-width: 168px; }
.mirror-row { padding: 14px 0; border-top: 1px solid var(--border); }
.mirror-field { display: flex; flex-direction: column; gap: 6px; }
.mirror-field strong { font-size: 13px; color: var(--text); }
.mirror-field small { font-size: 11.5px; color: var(--muted); line-height: 1.55; }
.mirror-input-bar { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.settings-text-input {
  flex: 1 1 260px; padding: 8px 11px; border-radius: 8px;
  border: 1px solid var(--border); background: var(--surface-soft); color: var(--text); font-size: 12px;
}
</style>
