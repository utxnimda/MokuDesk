<script setup lang="ts">
import { ref } from 'vue';
import { errorMessage, type ModuleBridge } from '@opendesk/module-sdk';
import { statusLabel, type LauncherState, type Submit } from './types';

const props = defineProps<{state: LauncherState; submit: Submit; pending: boolean; bridge: ModuleBridge}>();
const logUrl = ref('');
const logError = ref('');
let logRequest = 0;
async function setLimit(event: Event) {
  const select = event.target as HTMLSelectElement;
  if (!await props.submit('ue.limit', {count: Number(select.value)})) select.value = String(props.state.buildLimit);
}

async function toggleMonitor(event: Event) {
  const { open } = event.currentTarget as HTMLDetailsElement;
  const request = ++logRequest;
  logUrl.value = '';
  logError.value = '';
  if (!open) return;
  try {
    const result = await props.bridge.host.callWorker<{url: string}>('ue.monitor', {});
    const url = new URL(result.url);
    if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || url.username || url.password) {
      throw new Error('日志服务没有返回有效的本机地址。');
    }
    if (request === logRequest) logUrl.value = url.href;
  } catch (error) {
    if (request === logRequest) logError.value = errorMessage(error);
  }
}
</script>

<template>
  <section class="panel tasks">
    <div class="section-heading"><h2>任务</h2><label class="inline">同时构建
      <select :value="state.buildLimit" :disabled="pending" @change="setLimit">
        <option v-for="n in 4" :key="n" :value="n">{{ n }} 个</option>
      </select>
    </label></div>
    <p v-if="!state.tasks.length" class="muted">暂无启动或构建任务。</p>
    <ul v-else class="task-list">
      <li v-for="task in state.tasks" :key="task.id">
        <div class="task-body"><strong>{{ task.label }}</strong>
          <span v-if="task.detail">{{ task.detail }}</span>
          <code v-if="task.logs?.length">{{ task.logs.at(-1) }}</code>
        </div>
        <span class="status" :data-state="task.status">{{ statusLabel(task.status) }}</span>
        <button v-if="['queued', 'waiting', 'running'].includes(task.status)" :disabled="pending" @click="submit('ue.cancel', {id: task.id})">取消</button>
      </li>
    </ul>
    <details @toggle="toggleMonitor"><summary>查看构建日志</summary>
      <p v-if="logError" class="error" role="alert">{{ logError }}</p>
      <iframe v-else-if="logUrl" :src="logUrl" title="实时构建日志" referrerpolicy="no-referrer" sandbox="allow-scripts"></iframe>
      <p v-else role="status">正在加载日志…</p>
    </details>
  </section>
</template>
