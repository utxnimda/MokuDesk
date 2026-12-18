<script setup lang="ts">
import { Check, LoaderCircle, PawPrint } from '@lucide/vue';
import type { ActionId, StudioBootstrap, StudioProject } from './types';

defineProps<{
  activeProject: StudioProject;
  presets: StudioBootstrap['actionPresets'];
  available: boolean;
  registerBusy: boolean;
  jobBusy: boolean;
}>();
const emit = defineEmits<{ register: [select: boolean]; primary: [action: string] }>();
</script>

<template>
  <section class="cs-card" aria-label="注册到 MokuDesk 桌宠">
    <div class="cs-card-head">
      <h3><PawPrint :size="15" />安装到 MokuDesk 桌面宠物</h3>
      <span v-if="!available" class="cs-badge">需升级宿主 0.30.0</span>
    </div>
    <p class="cs-muted">
      已就绪动作：
      <strong v-if="Object.keys(activeProject.actions).length">
        {{ Object.keys(activeProject.actions).map(a => presets[a as ActionId]?.short ?? a).join('、') }}
      </strong>
      <span v-else>暂无（请先至少生成「待机」动作）</span>
    </p>
    <label v-if="Object.keys(activeProject.actions).some(a => ['walk', 'wave', 'thinking'].includes(a))" class="cs-field">
      <span>主点击触发的临时互动动作</span>
      <select :value="activeProject.primaryAction ?? ''" @change="emit('primary', ($event.target as HTMLSelectElement).value)">
        <option value="">自动选择</option>
        <option v-for="a in (['wave', 'thinking', 'walk'] as const).filter(k => Boolean(activeProject?.actions[k]))" :key="a" :value="a">
          {{ presets[a]?.label }}
        </option>
      </select>
    </label>
    <div class="cs-row">
      <button
        type="button"
        class="button button-secondary"
        :disabled="!activeProject.actions.idle || registerBusy || jobBusy"
        @click="emit('register', false)"
      >
        仅注册到宠物列表
      </button>
      <button
        type="button"
        class="button button-primary"
        :disabled="!activeProject.actions.idle || registerBusy || jobBusy"
        @click="emit('register', true)"
      >
        <LoaderCircle v-if="registerBusy" :size="14" class="spinning" />
        <Check v-else :size="14" />
        注册并立即设为桌面宠物
      </button>
    </div>
  </section>
</template>
