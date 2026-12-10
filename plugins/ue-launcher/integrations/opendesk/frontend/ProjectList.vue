<script setup lang="ts">
import { computed, ref } from 'vue';
import { filePath, statusLabel, type Candidate, type LauncherState, type Submit } from './types';

const props = defineProps<{ state: LauncherState; submit: Submit; pending: boolean }>();
const manualPath = ref('');
const p4Directory = ref('');
const showDiscovery = ref(false);
const scanning = computed(() => ['running', 'scanning', 'discovering', 'queued'].includes(props.state.discovery.status));
const normalize = (path: string) => path.replaceAll('/', '\\').toLowerCase();
const added = computed(() => new Set(props.state.projects.map(project => normalize(project.path))));
async function discover() {
  showDiscovery.value = true;
  const directory = filePath(p4Directory.value);
  await props.submit('ue.discover', directory ? {directory} : {});
}
async function add(candidate?: Candidate) {
  if (candidate) {
    await props.submit('ue.add', {path: candidate.path, client: candidate.client, stream: candidate.stream});
  } else if (await props.submit('ue.add', {path: filePath(manualPath.value)})) {
    manualPath.value = '';
  }
}
</script>

<template>
  <aside class="panel projects">
    <h2>我的工程</h2>
    <nav aria-label="已添加的 UE 工程">
      <button v-for="item in state.projects" :key="item.id" class="project-choice"
        :aria-current="item.id === state.selectedProject ? 'true' : undefined"
        :disabled="pending" :title="item.path" @click="submit('ue.select', {projectId: item.id})">
        <strong>{{ item.name }}</strong><span>{{ item.stream || item.client || item.path }}</span>
        <small v-if="item.stream && item.client">{{ item.client }}</small>
      </button>
      <p v-if="!state.projects.length" class="muted">还没有添加工程。</p>
    </nav>
    <div class="add-project">
      <button class="block" :disabled="pending || scanning" @click="discover">{{ scanning ? '正在发现…' : '从 P4 发现工程' }}</button>
      <details>
        <summary>P4 发现设置</summary>
        <label>P4 工作目录<input v-model="p4Directory" placeholder="默认使用当前工程或本机 P4 配置" /></label>
        <p class="muted">可填写使用该 .p4config 的本机工作区目录。</p>
      </details>
      <div v-if="showDiscovery || scanning" class="discovery" aria-live="polite">
        <p v-if="scanning">{{ statusLabel(state.discovery.status) }}</p>
        <template v-for="candidate in state.discovery.projects" :key="candidate.client + candidate.path">
          <div class="candidate">
            <strong>{{ candidate.stream || candidate.client }}</strong>
            <code>{{ candidate.path }}</code>
            <button :disabled="pending || added.has(normalize(candidate.path))" @click="add(candidate)">
              {{ added.has(normalize(candidate.path)) ? '已添加' : '添加此工程' }}
            </button>
          </div>
        </template>
        <p v-if="!scanning && !state.discovery.projects.length && !state.discovery.warnings.length">未发现可添加的工程，可输入本机路径。</p>
        <p v-for="warning in state.discovery.warnings" :key="warning" class="warning">{{ warning }}</p>
      </div>
      <details :open="state.projects.length === 0">
        <summary>手动添加</summary>
        <form @submit.prevent="add()">
          <label>工程文件路径<input v-model="manualPath" placeholder="本机 .uproject 文件的完整路径" required /></label>
          <button :disabled="pending || !manualPath.trim()">添加工程</button>
        </form>
      </details>
    </div>
  </aside>
</template>
