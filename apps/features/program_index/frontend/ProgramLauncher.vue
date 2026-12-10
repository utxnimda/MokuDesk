<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Pencil, Play } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src';
import { categoryIcon, categoryIconKey } from './categories';
import { displaySources, type ApplicationFamily, type EntriesResult, type LaunchEntry, type Program, type ProgramFilters } from './types';

const props = defineProps<{ host: LimitedHost; family: ApplicationFamily; filters: ProgramFilters; expanded: boolean; disabled: boolean }>();
const emit = defineEmits<{ edit: [installation: Program] }>();
const installations = ref<Program[]>([]);
const selectedProgramId = ref('');
const installation = computed(() => installations.value.find(item => item.id === selectedProgramId.value) ?? props.family.representative);
const entries = ref<LaunchEntry[]>([]);
const selectedEntryId = ref<string | null>(null);
const entry = computed(() => entries.value.find(item => item.id === selectedEntryId.value));
const installationTotal = ref(0);
const entryTotal = ref(0);
const loadingInstalls = ref(false);
const loadingEntries = ref(false);
const installError = ref('');
const entryError = ref('');
const pending = ref(false);
const launchError = ref('');
const requested = ref('');
const pageSize = 12;
let installGeneration = 0;
let entryGeneration = 0;
let retryInstallOffset = 0;
let retryInstallCount = 0;
let receivedInstallPage = false;
const kindLabels = { shortcut: '快捷方式', file: '程序文件', app: '注册应用' };

async function readInstalls(offset: number, minimumCount = offset + pageSize) {
  const generation = ++installGeneration;
  const keepId = selectedProgramId.value;
  retryInstallOffset = offset;
  retryInstallCount = minimumCount;
  loadingInstalls.value = true;
  installError.value = '';
  try {
    const list = offset ? installations.value.slice(0, offset) : [];
    let total: number;
    do {
      const result = await props.host.callWorker<{ items: Program[]; total: number }>('programs.installations', {
        id: props.family.id, ...props.filters, offset: list.length, limit: pageSize,
      });
      if (generation !== installGeneration) return;
      total = result.total;
      if (!result.items.length && list.length < total) throw new Error('安装列表已变化，请重试。');
      list.push(...result.items);
    } while (list.length < total && (list.length < minimumCount || (!!keepId && !list.some(item => item.id === keepId))));
    installations.value = list;
    installationTotal.value = total;
    receivedInstallPage = true;
    selectedProgramId.value = list.find(item => item.id === keepId)?.id ?? list[0]?.id ?? '';
  } catch (error) {
    if (generation === installGeneration) installError.value = errorMessage(error);
  } finally {
    if (generation === installGeneration) loadingInstalls.value = false;
  }
}

async function readEntries(offset: number) {
  const generation = ++entryGeneration;
  const id = installation.value.id;
  loadingEntries.value = true;
  entryError.value = '';
  try {
    const result = await props.host.callWorker<EntriesResult>('programs.entries', { id, offset, limit: pageSize });
    if (generation !== entryGeneration || id !== installation.value.id) return;
    entries.value = offset ? [...entries.value, ...result.items] : result.items;
    entryTotal.value = result.total;
    if (!entries.value.some(item => item.id === selectedEntryId.value)) {
      selectedEntryId.value = entries.value.find(item => item.id === installation.value.defaultEntryId)?.id ?? entries.value[0]?.id ?? null;
    }
  } catch (error) {
    if (generation === entryGeneration) entryError.value = errorMessage(error);
  } finally {
    if (generation === entryGeneration) loadingEntries.value = false;
  }
}

// The representative is already the first installation matching the current filters.
watch(() => props.family, (next, previous) => {
  installGeneration++;
  installError.value = '';
  loadingInstalls.value = false;
  installationTotal.value = next.matchedCount;
  if (next.matchedCount === 1 || !previous || !receivedInstallPage) {
    installations.value = [next.representative];
    selectedProgramId.value = next.representative.id;
    receivedInstallPage = false;
  }
  if (next.matchedCount > 1 && (props.expanded || receivedInstallPage)) {
    void readInstalls(0, Math.max(pageSize, installations.value.length));
  }
}, { immediate: true });

watch(() => props.expanded, opened => {
  if (opened && props.family.matchedCount > 1 && !receivedInstallPage && !loadingInstalls.value) void readInstalls(0);
  if (opened && installation.value.entryCount && !entries.value.length && !loadingEntries.value) void readEntries(0);
});

watch([() => installation.value.id, () => installation.value.entryCount, () => installation.value.defaultEntryId], () => {
  entryGeneration++;
  entries.value = [];
  entryTotal.value = installation.value.entryCount;
  selectedEntryId.value = installation.value.defaultEntryId;
  loadingEntries.value = false;
  entryError.value = '';
  requested.value = '';
  launchError.value = '';
  if (props.expanded && installation.value.entryCount) void readEntries(0);
}, { immediate: true });

function chooseProgram(event: Event) {
  selectedProgramId.value = (event.target as HTMLSelectElement).value;
}
function chooseEntry(event: Event) {
  selectedEntryId.value = (event.target as HTMLSelectElement).value;
  launchError.value = '';
  requested.value = '';
}

const canLaunch = computed(() => !props.disabled && !pending.value && !loadingInstalls.value && !installError.value &&
  !!selectedEntryId.value && (!props.expanded || (!loadingEntries.value && !entryError.value && !!entry.value)));

async function launch() {
  if (!canLaunch.value) return;
  const id = installation.value.id;
  const entryId = selectedEntryId.value;
  const label = entry.value?.name ?? installation.value.name;
  pending.value = true;
  launchError.value = '';
  requested.value = '';
  try {
    const result = await props.host.callWorker<{ status: string }>('programs.launch', { id, entryId });
    if (result.status !== 'requested') throw new Error('后台未确认启动请求，请检查程序后重试。');
    if (id === installation.value.id && entryId === selectedEntryId.value) requested.value = '已请求启动 ' + label;
  } catch (error) {
    if (id === installation.value.id && entryId === selectedEntryId.value) launchError.value = errorMessage(error);
  } finally {
    pending.value = false;
  }
}
</script>

<template>
  <section class="card-launcher" :class="{ 'is-expanded': expanded }" :aria-label="family.name + ' 的启动选项'">
    <div v-if="expanded" class="install-detail">
      <h3>{{ family.name }}</h3>
      <label class="detail-label">
        <span>版本 / 安装位置</span>
        <select :value="installation.id" aria-label="版本 / 安装位置" class="detail-select" :disabled="disabled || pending || loadingInstalls || !installations.length" @change="chooseProgram">
          <option v-for="item in installations" :key="item.id" :value="item.id">{{ item.versionLabel || '版本未知' }} · {{ item.target }}</option>
        </select>
      </label>
      <p class="entry-path" dir="auto">{{ installation.target }}</p>
      <p v-if="loadingInstalls" class="launch-note" role="status">正在读取安装位置…</p>
      <p v-if="installError" class="entry-failure" role="alert">获取安装位置失败。{{ installError }}
        <button type="button" class="text-button" @click="readInstalls(retryInstallOffset, retryInstallCount)">重试</button>
      </p>
      <button v-else-if="installationTotal > installations.length && !loadingInstalls" type="button" class="text-button" @click="readInstalls(installations.length)">更多安装位置（{{ installations.length }}/{{ installationTotal }}）</button>

      <label v-if="installation.entryCount" class="detail-label">
        <span>启动入口</span>
        <select :value="selectedEntryId" aria-label="启动入口" class="detail-select" :disabled="disabled || pending || !entries.length" @change="chooseEntry">
          <option v-for="item in entries" :key="item.id" :value="item.id">{{ item.name }}{{ item.id === installation.defaultEntryId ? '（默认）' : '' }} · {{ item.path }}</option>
        </select>
      </label>
      <template v-if="entry">
        <p class="entry-meta">{{ kindLabels[entry.kind] }} · {{ displaySources(entry.sources) }}</p>
        <p class="entry-path" dir="auto">{{ entry.path }}</p>
      </template>
      <p v-if="loadingEntries" class="launch-note" role="status">正在读取入口…</p>
      <p v-if="entryError" class="entry-failure" role="alert">读取入口失败。{{ entryError }}
        <button type="button" class="text-button" @click="readEntries(entries.length)">重试</button>
      </p>
      <button v-else-if="entryTotal > entries.length && !loadingEntries" type="button" class="text-button" @click="readEntries(entries.length)">更多启动入口（{{ entries.length }}/{{ entryTotal }}）</button>
    </div>
    <p v-else class="program-path" dir="auto" :title="installation.target">{{ installation.versionLabel ? installation.versionLabel + ' · ' : '' }}{{ installation.target }}</p>
    <p v-if="!expanded && entry && entry.id !== installation.defaultEntryId" class="launch-note">所选入口 · {{ entry.name }}</p>
    <div class="card-actions">
      <button type="button" class="category-tag" :data-icon-key="categoryIconKey(installation.category)"
        :disabled="disabled || pending || loadingInstalls" :aria-label="'更改 ' + installation.name + ' 的分类，当前为' + installation.category" @click="emit('edit', installation)">
        <component :is="categoryIcon(installation.category)" :size="13" aria-hidden="true" /><span>{{ installation.category }}</span><Pencil :size="12" aria-hidden="true" />
      </button>
      <button type="button" class="button button-primary launch-button" :disabled="!canLaunch" :aria-label="'启动 ' + family.name" @click="launch">
        <Play :size="13" aria-hidden="true" />{{ pending ? '正在请求…' : '启动' }}
      </button>
    </div>
    <p v-if="!installation.defaultEntryId" class="launch-note">刷新索引后可启动</p>
    <p v-if="launchError" class="entry-failure" role="alert">{{ launchError }}</p>
    <p v-else-if="requested" class="launch-note" role="status">{{ requested }}</p>
  </section>
</template>
