<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { ArrowRight, Check, Download, FolderSearch, LoaderCircle, Package, RefreshCw, X } from '@lucide/vue';
import {
  formatBytes,
  type InstallCandidate,
  type InstallCandidateResult,
  type SwitchCandidate,
  type SwitchVersionResult,
  type SwitchVersionTarget,
} from '../core/packages';

const props = defineProps<{
  open: boolean;
  mode: 'install' | 'switch';
  installCandidates: InstallCandidate[];
  switchCandidates: SwitchCandidate[];
  busy: boolean;
  autoPrompt: boolean;
  error?: string;
  installResults?: InstallCandidateResult[];
  switchResults?: SwitchVersionResult[];
}>();

const emit = defineEmits<{
  close: [];
  install: [candidateIds: string[]];
  switch: [targets: SwitchVersionTarget[]];
  setAutoPrompt: [enabled: boolean];
  openPackages: [];
}>();

const selectedInstallIds = ref<Set<string>>(new Set());
const selectedSwitchIds = ref<Set<string>>(new Set());
const chosenVersions = ref<Record<string, string>>({});
const enableOnSwitch = ref<Record<string, boolean>>({});
const muteAfter = ref(false);

const compatibleInstallCandidates = computed(() =>
  props.installCandidates.filter((item) => item.compatible),
);

watch(
  () => [props.open, props.mode, props.installCandidates] as const,
  () => {
    const next = new Set<string>();
    for (const item of props.installCandidates) {
      if (item.compatible) next.add(item.candidateId);
    }
    selectedInstallIds.value = next;
    muteAfter.value = false;
  },
  { immediate: true },
);

watch(
  () => [props.open, props.mode, props.switchCandidates] as const,
  () => {
    const nextIds = new Set<string>();
    const nextVersions: Record<string, string> = {};
    const nextEnable: Record<string, boolean> = {};
    for (const item of props.switchCandidates) {
      if (item.recommended) nextIds.add(item.moduleId);
      nextVersions[item.moduleId] = item.latestDigest;
      // Newly installed unselected apps default to enabling when switched
      nextEnable[item.moduleId] = !item.enabled && item.currentVersion === null;
    }
    selectedSwitchIds.value = nextIds;
    chosenVersions.value = nextVersions;
    enableOnSwitch.value = nextEnable;
  },
  { immediate: true },
);

function toggleInstall(candidateId: string) {
  const next = new Set(selectedInstallIds.value);
  if (next.has(candidateId)) next.delete(candidateId);
  else next.add(candidateId);
  selectedInstallIds.value = next;
}
function selectAllInstall(selectAll: boolean) {
  selectedInstallIds.value = selectAll
    ? new Set(compatibleInstallCandidates.value.map((item) => item.candidateId))
    : new Set();
}

function toggleSwitch(moduleId: string) {
  const next = new Set(selectedSwitchIds.value);
  if (next.has(moduleId)) next.delete(moduleId);
  else next.add(moduleId);
  selectedSwitchIds.value = next;
}
function selectAllSwitch(selectAll: boolean) {
  selectedSwitchIds.value = selectAll
    ? new Set(props.switchCandidates.map((item) => item.moduleId))
    : new Set();
}

function buildSwitchTargets(moduleIds: string[]): SwitchVersionTarget[] {
  const targets: SwitchVersionTarget[] = [];
  for (const item of props.switchCandidates) {
    if (!moduleIds.includes(item.moduleId)) continue;
    const digest = chosenVersions.value[item.moduleId] || item.latestDigest;
    const picked = item.availableVersions.find((v) => v.digest === digest) ?? item.availableVersions[0];
    if (!picked) continue;
    targets.push({
      id: item.moduleId,
      version: picked.version,
      digest: picked.digest,
      enable: Boolean(enableOnSwitch.value[item.moduleId]),
    });
  }
  return targets;
}

const installAllIds = computed(() => compatibleInstallCandidates.value.map((item) => item.candidateId));
const installSelectedIds = computed(() =>
  compatibleInstallCandidates.value
    .filter((item) => selectedInstallIds.value.has(item.candidateId))
    .map((item) => item.candidateId),
);
const isInstallSubset = computed(
  () => installSelectedIds.value.length > 0 && installSelectedIds.value.length < installAllIds.value.length,
);

const switchAllIds = computed(() => props.switchCandidates.map((item) => item.moduleId));
const switchSelectedIds = computed(() =>
  props.switchCandidates
    .filter((item) => selectedSwitchIds.value.has(item.moduleId))
    .map((item) => item.moduleId),
);
const isSwitchSubset = computed(
  () => switchSelectedIds.value.length > 0 && switchSelectedIds.value.length < switchAllIds.value.length,
);

function onMuteChange(event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  muteAfter.value = checked;
  emit('setAutoPrompt', !checked);
}

function triggerInstallAll() {
  if (props.busy || !installAllIds.value.length) return;
  emit('install', installAllIds.value);
}
function triggerInstallSelected() {
  if (props.busy || !installSelectedIds.value.length) return;
  emit('install', installSelectedIds.value);
}
function triggerSwitchAll() {
  if (props.busy || !switchAllIds.value.length) return;
  emit('switch', buildSwitchTargets(switchAllIds.value));
}
function triggerSwitchSelected() {
  if (props.busy || !switchSelectedIds.value.length) return;
  emit('switch', buildSwitchTargets(switchSelectedIds.value));
}
</script>

<template>
  <div v-if="open" class="update-dialog-backdrop" role="presentation" @click.self="!busy && emit('close')">
    <section
      class="update-dialog panel"
      role="dialog"
      aria-modal="true"
      :aria-label="mode === 'install' ? '发现新版本功能包' : '切换到新版本应用'"
    >
      <header class="update-dialog-head">
        <div class="update-dialog-title">
          <span class="update-dialog-icon">
            <FolderSearch v-if="mode === 'install'" :size="19" />
            <RefreshCw v-else :size="19" />
          </span>
          <div>
            <h3>{{ mode === 'install' ? '发现本地新版本包体' : '切换到新版本应用' }}</h3>
            <p>
              {{
                mode === 'install'
                  ? '在本地扫描目录中发现尚未安装的更新包体。安装会保留旧版本，不会自动覆盖你的当前选择。'
                  : '以下应用已有更新的已安装兼容版本。你可以一键全部切换，或勾选自己需要切换的应用。'
              }}
            </p>
          </div>
        </div>
        <button
          type="button"
          class="button button-quiet button-small update-dialog-close"
          aria-label="关闭更新提示"
          :disabled="busy"
          @click="emit('close')"
        >
          <X :size="16" />
        </button>
      </header>

      <div v-if="error" class="alert alert-error" role="alert">
        <strong>操作提示</strong>
        <span>{{ error }}</span>
      </div>

      <div v-if="installResults?.length" class="update-result-list" role="status">
        <div
          v-for="item in installResults"
          :key="item.candidateId"
          class="update-result-row"
          :class="item.status"
        >
          <span class="import-status" :class="item.status">
            {{ item.status === 'installed' ? '已安装' : item.status === 'duplicate' ? '已存在' : '失败' }}
          </span>
          <strong>{{ item.label || item.moduleId || item.candidateId }}</strong>
          <span v-if="item.version">v{{ item.version }}</span>
          <span v-if="item.error" class="package-error">{{ item.error }}</span>
        </div>
      </div>

      <div v-if="switchResults?.length" class="update-result-list" role="status">
        <div
          v-for="item in switchResults"
          :key="`${item.id}-${item.digest}`"
          class="update-result-row"
          :class="item.ok ? 'installed' : 'rejected'"
        >
          <span class="import-status" :class="item.ok ? 'installed' : 'rejected'">
            {{ item.ok ? '已切换' : '未切换' }}
          </span>
          <strong>{{ item.id }}</strong>
          <span>v{{ item.version }}</span>
          <span v-if="item.error" class="package-error">{{ item.error }}</span>
        </div>
      </div>

      <!-- Phase 1: Install newly discovered packages -->
      <div v-if="mode === 'install'" class="update-select-bar">
        <span>已勾选 {{ installSelectedIds.length }} / {{ installAllIds.length }} 个可安装包体</span>
        <div class="button-row">
          <button type="button" class="button button-quiet button-small" :disabled="busy || installSelectedIds.length === installAllIds.length" @click="selectAllInstall(true)">全选</button>
          <button type="button" class="button button-quiet button-small" :disabled="busy || installSelectedIds.length === 0" @click="selectAllInstall(false)">清空勾选</button>
        </div>
      </div>
      <div v-if="mode === 'install'" class="update-candidate-list">
        <label
          v-for="item in installCandidates"
          :key="item.candidateId"
          class="update-candidate-row"
          :class="{ incompatible: !item.compatible }"
        >
          <input
            type="checkbox"
            :checked="selectedInstallIds.has(item.candidateId)"
            :disabled="busy || !item.compatible"
            :aria-label="`选择安装 ${item.label} v${item.version}`"
            @change="toggleInstall(item.candidateId)"
          />
          <span class="update-candidate-icon"><Package :size="16" /></span>
          <div class="update-candidate-main">
            <div class="update-candidate-top">
              <strong>{{ item.label }}</strong>
              <code>{{ item.moduleId }}</code>
              <span class="subtle-badge">{{ item.kind === 'update' ? '版本更新' : '新功能包' }}</span>
            </div>
            <div class="update-version-flow">
              <span>{{ item.highestInstalledVersion ? `已装最高 v${item.highestInstalledVersion}` : '尚未安装' }}</span>
              <ArrowRight :size="12" aria-hidden="true" />
              <strong>v{{ item.version }}</strong>
              <span class="update-file-meta">{{ item.fileName }} · {{ formatBytes(item.fileSize) }}</span>
            </div>
            <div class="update-dir-path" :title="item.directory">{{ item.directory }}</div>
            <p v-if="item.error" class="package-error">{{ item.error }}</p>
          </div>
        </label>
      </div>

      <!-- Phase 2: Switch to newly installed versions -->
      <template v-else>
      <div class="update-select-bar">
        <span>已勾选 {{ switchSelectedIds.length }} / {{ switchAllIds.length }} 个待切换应用</span>
        <div class="button-row">
          <button type="button" class="button button-quiet button-small" :disabled="busy || switchSelectedIds.length === switchAllIds.length" @click="selectAllSwitch(true)">全选</button>
          <button type="button" class="button button-quiet button-small" :disabled="busy || switchSelectedIds.length === 0" @click="selectAllSwitch(false)">清空勾选</button>
        </div>
      </div>
      <div class="update-candidate-list">
        <div
          v-for="item in switchCandidates"
          :key="item.moduleId"
          class="update-candidate-row"
        >
          <input
            type="checkbox"
            :checked="selectedSwitchIds.has(item.moduleId)"
            :disabled="busy"
            :aria-label="`选择切换 ${item.label}`"
            @change="toggleSwitch(item.moduleId)"
          />
          <span class="update-candidate-icon"><Package :size="16" /></span>
          <div class="update-candidate-main">
            <div class="update-candidate-top">
              <strong>{{ item.label }}</strong>
              <code>{{ item.moduleId }}</code>
              <span class="subtle-badge">{{ item.enabled ? '已启用' : '未启用' }}</span>
            </div>
            <div class="update-version-flow">
              <span>{{ item.currentVersion ? `当前 v${item.currentVersion}` : '未选择版本' }}</span>
              <ArrowRight :size="12" aria-hidden="true" />
              <select
                v-if="item.availableVersions.length > 1"
                v-model="chosenVersions[item.moduleId]"
                class="update-version-select"
                :aria-label="`选择 ${item.label} 的目标版本`"
                :disabled="busy"
              >
                <option v-for="ver in item.availableVersions" :key="ver.digest" :value="ver.digest">
                  v{{ ver.version }}
                </option>
              </select>
              <strong v-else>v{{ item.latestVersion }}</strong>
              <label v-if="!item.enabled" class="update-enable-check">
                <input v-model="enableOnSwitch[item.moduleId]" type="checkbox" :disabled="busy" />
                <span>同时启用</span>
              </label>
            </div>
          </div>
        </div>
      </div>
      </template>

      <footer class="update-dialog-foot">
        <label class="update-mute-toggle">
          <input
            type="checkbox"
            :checked="!autoPrompt || muteAfter"
            :disabled="busy"
            @change="onMuteChange"
          />
          <span>不再自动提示（可在「设置 → 包体与更新」恢复）</span>
        </label>

        <div class="update-dialog-actions">
          <button type="button" class="button button-quiet button-small" :disabled="busy" @click="emit('close')">
            {{ mode === 'install' ? '暂不安装' : '保持当前版本' }}
          </button>

          <template v-if="mode === 'install'">
            <button
              v-if="isInstallSubset"
              type="button"
              class="button button-secondary button-small"
              :disabled="busy || !installSelectedIds.length"
              @click="triggerInstallSelected"
            >
              <LoaderCircle v-if="busy" :size="14" class="spinning" />
              <Check v-else :size="14" />
              安装所选 ({{ installSelectedIds.length }})
            </button>
            <button
              type="button"
              class="button button-primary button-small"
              :disabled="busy || !installAllIds.length"
              @click="triggerInstallAll"
            >
              <LoaderCircle v-if="busy" :size="14" class="spinning" />
              <Download v-else :size="14" />
              {{ busy ? '正在安装…' : `一键安装全部 (${installAllIds.length})` }}
            </button>
          </template>

          <template v-else>
            <button
              v-if="isSwitchSubset"
              type="button"
              class="button button-secondary button-small"
              :disabled="busy || !switchSelectedIds.length"
              @click="triggerSwitchSelected"
            >
              <LoaderCircle v-if="busy" :size="14" class="spinning" />
              <Check v-else :size="14" />
              切换所选 ({{ switchSelectedIds.length }})
            </button>
            <button
              type="button"
              class="button button-primary button-small"
              :disabled="busy || !switchAllIds.length"
              @click="triggerSwitchAll"
            >
              <LoaderCircle v-if="busy" :size="14" class="spinning" />
              <RefreshCw v-else :size="14" />
              {{ busy ? '正在切换…' : `一键切换到新版本 (${switchAllIds.length})` }}
            </button>
          </template>
        </div>
      </footer>
    </section>
  </div>
</template>
