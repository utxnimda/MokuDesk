<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { errorMessage, type ModuleBridge } from '@opendesk/module-sdk';
import ProjectList from './ProjectList.vue';
import LaunchPanel from './LaunchPanel.vue';
import TaskList from './TaskList.vue';
import type { LauncherState, Submit } from './types';

const { bridge } = defineProps<{bridge: ModuleBridge}>();
const state = ref<LauncherState | null>(null);
const project = computed(() => state.value?.projects.find(item => item.id === state.value?.selectedProject));
const pending = ref(false);
const error = ref('');
const refreshError = ref('');
let disposed = false;
let timer: ReturnType<typeof setTimeout> | undefined;
let reading: Promise<void> | undefined;

function refresh() {
  if (reading) return reading;
  reading = bridge.host.callWorker<LauncherState>('ue.state', {}).then(snapshot => {
    if (!disposed) {
      state.value = snapshot;
      refreshError.value = '';
    }
  }).catch(failure => { if (!disposed) refreshError.value = errorMessage(failure); })
    .finally(() => { reading = undefined; });
  return reading;
}

const submit: Submit = async (method, args = {}) => {
  if (pending.value) return false;
  pending.value = true;
  error.value = '';
  try {
    await reading;
    await bridge.host.callWorker(method, args);
    await refresh();
    return !refreshError.value;
  } catch (failure) {
    error.value = errorMessage(failure);
    await refresh();
    return false;
  } finally {
    pending.value = false;
  }
};

async function poll() {
  if (!pending.value) await refresh();
  if (!disposed) timer = setTimeout(poll, document.hidden ? 4500 : 1500);
}

onMounted(async () => {
  try {
    await bridge.ready;
    if (!disposed) void poll();
  } catch (failure) { refreshError.value = errorMessage(failure); }
});
onUnmounted(() => {
  disposed = true;
  clearTimeout(timer);
});
</script>

<template>
  <main class="launcher">
    <header class="page-heading"><h1>UE 启动器</h1></header>
    <p v-if="error || refreshError" role="alert" class="error">{{ error || refreshError }}</p>
    <p v-if="!state && !refreshError" role="status">正在读取工程与任务…</p>
    <template v-if="state">
      <div class="workbench">
        <ProjectList :state="state" :submit="submit" :pending="pending" />
        <LaunchPanel v-if="project" :key="project.id" :project="project" :submit="submit" :pending="pending" />
        <section v-else class="panel empty"><h2>选择一个 UE 工程</h2><p>从 P4 发现本机工作区，或添加本机的 .uproject 文件。</p></section>
      </div>
      <TaskList :state="state" :submit="submit" :pending="pending" :bridge="bridge" />
    </template>
  </main>
</template>
