<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import ProjectSettings from './ProjectSettings.vue';
import { lines, statusLabel, type Preset, type Project, type RunOptions, type Submit } from './types';

const props = defineProps<{project: Project; pending: boolean; submit: Submit}>();
const presetName = ref(props.project.selectedPreset || '');
const saveName = ref('');
const targetId = ref(props.project.selectedTarget || '');
const choosingTarget = ref(false);
const target = computed(() => props.project.targets.find(item => item.id === targetId.value));
const savedTarget = computed(() => props.project.targets.find(item => item.id === props.project.selectedTarget)?.id);
const targetLabels = computed(() => {
  const labels = props.project.targets.map(item => {
    const components = (item.root ?? '').split(/[\\/]+/).filter(Boolean);
    const staged = components.findIndex(part => part.toLowerCase() === 'stagedbuilds');
    const source = item.kind === 'editor' ? '' : components.slice(staged >= 0 ? staged : -3).join('/');
    const effective = item.kind === 'editor' && item.id === targetId.value ? buildConfig.value : item.configuration;
    const config = effective === 'Unknown' ? '配置未知' : effective;
    return [item.label, config, source].filter(Boolean).join(' · ');
  });
  const counts = new Map<string, number>();
  for (const label of labels) counts.set(label, (counts.get(label) ?? 0) + 1);
  return labels.map((label, index) => counts.get(label) !== 1
    ? label + ' · ' + (props.project.targets[index].executable || props.project.targets[index].root) : label);
});
const scanning = computed(() => ['running', 'queued', 'scanning'].includes(props.project.scanStatus));
const freshness = { current: '与本机工程一致', stale: '需要重新构建', unknown: '构建版本待确认' };
const options = ref<RunOptions>({});
const buildConfigurations = computed(() => target.value?.buildConfigurations ?? []);
const buildConfig = computed(() => options.value.configuration || target.value?.configuration || '');
const selectedFreshness = computed(() => {
  const item = target.value;
  if (!item) return 'unknown';
  if (item.kind !== 'editor') return item.freshness;
  return item.freshnessByConfiguration?.[buildConfig.value]
    ?? (buildConfig.value === item.configuration ? item.freshness : 'unknown');
});
const supportsConfig = computed(() => buildConfigurations.value.includes(buildConfig.value));
const canBuild = computed(() => Boolean(target.value?.buildable && supportsConfig.value));
const extra = ref('');
const notice = ref('');
function loadOptions(preset?: Preset) {
  options.value = {configuration: '', ...preset?.options};
  extra.value = (options.value.extra ?? []).join('\n');
}
loadOptions(props.project.presets.find(item => item.name === presetName.value));
watch(savedTarget, next => {
  if (next && !choosingTarget.value && next !== targetId.value) targetId.value = next;
});
watch(() => props.project.targets, targets => {
  if (!targets.some(item => item.id === targetId.value)) {
    const preferred = targets.find(item => item.id === props.project.selectedTarget);
    targetId.value = (preferred ?? targets.find(item => item.runnable) ?? targets[0])?.id ?? '';
  }
}, {immediate: true});

async function setTarget(event: Event) {
  const select = event.target as HTMLSelectElement;
  const previous = targetId.value;
  const next = select.value;
  choosingTarget.value = true;
  targetId.value = next;
  try {
    if (!await props.submit('ue.preference', {projectId: props.project.id, targetId: next, presetName: presetName.value})) {
      targetId.value = savedTarget.value ?? previous;
      select.value = targetId.value;
    }
  } finally {
    choosingTarget.value = false;
  }
}
async function setPreset(event: Event) {
  const next = (event.target as HTMLSelectElement).value;
  if (await props.submit('ue.preference', {projectId: props.project.id, targetId: targetId.value, presetName: next})) {
    presetName.value = next;
    loadOptions(props.project.presets.find(item => item.name === next));
    saveName.value = '';
    notice.value = '';
  } else (event.target as HTMLSelectElement).value = presetName.value;
}
function runOptions() {
  const payload: RunOptions = {...options.value, extra: lines(extra.value)};
  // Empty number inputs are empty strings in Vue. Omit all unset values so UE can use its defaults.
  return Object.fromEntries(Object.entries(payload).filter(([,v]) => v !== '' && v != null));
}
async function savePreset() {
  const name = saveName.value.trim() || presetName.value;
  if (!name) return;
  if (!await props.submit('ue.preset', {projectId: props.project.id, name, options: runOptions()})) return;
  presetName.value = name;
  saveName.value = '';
  notice.value = '已保存预设「' + name + '」。';
}
function start(action: 'launch' | 'build' | 'buildLaunch') {
  notice.value = '';
  return props.submit('ue.start', {projectId: props.project.id, targetId: targetId.value, action, options: runOptions()});
}
</script>

<template>
  <section class="panel launch-panel">
    <header class="section-heading">
      <div class="heading-text"><h2>{{ project.name }}</h2><span class="muted path">{{ project.path }}</span></div>
      <button :disabled="pending || scanning" @click="submit('ue.refresh', {projectId: project.id})">{{ scanning ? '扫描中…' : '刷新目标' }}</button>
    </header>
    <dl class="metadata">
      <div><dt>分支 / Stream</dt><dd>{{ project.stream || '未识别' }}</dd></div>
      <div><dt>P4 工作区</dt><dd>{{ project.client || '未关联' }}</dd></div>
      <div v-if="project.p4Status"><dt>P4 状态</dt><dd>{{ project.p4Status }}</dd></div>
    </dl>
    <p v-if="project.scanError" class="error" role="alert">{{ project.scanError }}</p>
    <div v-if="project.targets.length" class="launch-controls">
      <label>启动目标
        <select :value="targetId" :disabled="pending" @change="setTarget">
          <option v-for="(item,index) in project.targets" :key="item.id" :value="item.id">{{ targetLabels[index] }}</option>
        </select>
      </label>
      <template v-if="target">
        <div class="target-info">
          <span class="status" :data-state="selectedFreshness">{{ freshness[selectedFreshness] || '构建版本待确认' }}</span>
          <span v-if="!target.runnable" class="muted">{{ target.executable && target.platform !== 'Win64' ? '当前平台无法运行' : '尚无可运行入口' }}</span>
        </div>
        <code v-if="target.executable" class="path target-path">{{ target.executable }}</code>
      </template>
      <label>启动预设
        <select :value="presetName" :disabled="pending" @change="setPreset">
          <option value="">默认参数</option>
          <option v-for="item in project.presets" :key="item.name" :value="item.name">{{ item.name }}</option>
        </select>
      </label>
      <div class="actions">
        <button class="primary" :disabled="pending || !target?.runnable" @click="start('launch')">{{ target?.kind === 'editor' ? '打开 Editor' : '启动包体' }}</button>
        <button :disabled="pending || !canBuild || target?.platform !== 'Win64'" @click="start('buildLaunch')">构建并启动</button>
        <button :disabled="pending || !canBuild" @click="start('build')">仅构建</button>
      </div>
      <label v-if="target?.buildable && buildConfigurations.length">构建配置
        <select v-model="options.configuration">
          <option value="">跟随目标{{ target.configuration ? ' · ' + target.configuration : '' }}</option>
          <option v-if="options.configuration && !buildConfigurations.includes(options.configuration)" :value="options.configuration">{{ options.configuration }} · 当前目标不支持</option>
          <option v-for="config in buildConfigurations" :key="config" :value="config">{{ config }}</option>
        </select>
        <span v-if="!supportsConfig" class="muted">此目标无法构建当前配置，请选择可用配置。</span>
      </label>
      <details>
        <summary>运行参数与预设</summary>
        <form @submit.prevent="savePreset">
          <div class="fields">
            <label>地图<input v-model.trim="options.map" :disabled="!!options.address" placeholder="可选，例如 /Game/Maps/Main" /></label>
            <label v-if="target?.kind !== 'server' || options.address">连接地址<input v-model.trim="options.address" :disabled="!!options.map" placeholder="可选，例如 127.0.0.1" /></label>
            <label>端口<input v-model.number="options.port" type="number" min="1" max="65535" placeholder="使用默认值" /></label>
          </div>
          <div class="checks">
            <label><input v-model="options.windowed" type="checkbox" /> 窗口模式</label>
            <label><input v-model="options.log" type="checkbox" /> 显示日志窗口</label>
          </div>
          <details><summary>详细参数</summary>
            <div class="fields">
              <label>窗口宽度<input v-model.number="options.width" type="number" min="1" max="16384" placeholder="像素" /></label>
              <label>窗口高度<input v-model.number="options.height" type="number" min="1" max="16384" placeholder="像素" /></label>
            </div>
            <label>附加 UE 参数<textarea v-model="extra" rows="3" placeholder="每行一个参数，例如 -nosound" /></label>
          </details>
          <div class="preset-save"><label>预设名称<input v-model="saveName" maxlength="64" :placeholder="presetName || '例如：本地联调'" /></label>
            <button :disabled="pending || (!saveName.trim() && !presetName)">{{ presetName && (!saveName.trim() || saveName.trim() === presetName) ? '保存更改' : '保存预设' }}</button></div>
          <p v-if="notice" class="muted" role="status">{{ notice }}</p>
        </form>
      </details>
    </div>
    <p v-else class="muted">{{ scanning ? statusLabel(project.scanStatus) : '尚未找到启动目标，可在工程设置中指定引擎和包体目录。' }}</p>
    <ProjectSettings :project="project" :submit="submit" :pending="pending" />
  </section>
</template>
