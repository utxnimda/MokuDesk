<script setup lang="ts">
import { ref, watch } from 'vue';
import { filePath, lines, type Project, type Submit } from './types';

const props = defineProps<{project: Project; submit: Submit; pending: boolean}>();
const engineRoot = ref(props.project.engineOverride ?? '');
const extraRoots = ref((props.project.extraRoots ?? []).join('\n'));
const removing = ref(false);
watch(() => props.project.engineOverride, value => { engineRoot.value = value ?? ''; });
watch(() => (props.project.extraRoots ?? []).join('\n'), value => { extraRoots.value = value; });
</script>

<template>
  <details @toggle="removing = false">
    <summary>工程设置</summary>
    <form @submit.prevent="submit('ue.configure', {projectId: project.id, engineRoot: filePath(engineRoot), extraRoots: lines(extraRoots).map(filePath)})">
      <label>引擎目录<input v-model="engineRoot" :placeholder="project.engineRoot || '自动检测，或填写 Engine 目录'" /></label>
      <label>额外包体目录<textarea v-model="extraRoots" rows="2" placeholder="归档或下载的包体目录，每行一个" /></label>
      <div class="actions"><button :disabled="pending">保存目录</button>
        <button v-if="!removing" type="button" class="plain" @click="removing = true">从列表移除工程</button>
      </div>
    </form>
    <div v-if="removing" class="confirmation"><p>从启动器移除「{{ project.name }}」及其预设？磁盘上的工程会保留。</p>
      <div class="actions"><button :disabled="pending" @click="submit('ue.remove', {projectId: project.id})">确认移除</button><button @click="removing = false">保留</button></div>
    </div>
  </details>
</template>
