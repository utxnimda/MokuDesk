<script setup lang="ts">
import { ref, watch } from 'vue';
import { Copy } from '@lucide/vue';
import { masterSize } from './quality';
import type { ActionMeta } from './types';

const props = defineProps<{ action: ActionMeta }>();
const pathField = ref<HTMLInputElement | null>(null);
const copyStatus = ref('');

watch(() => props.action, () => { copyStatus.value = ''; });

async function copyPath() {
  const path = props.action.masterPath;
  if (!path) return;
  try {
    await navigator.clipboard.writeText(path);
    if (path === props.action.masterPath) copyStatus.value = '已复制母版路径。';
  } catch {
    if (path !== props.action.masterPath || !pathField.value) return;
    pathField.value.focus();
    pathField.value.select();
    copyStatus.value = '自动复制不可用，已选中路径，请按 Ctrl+C 复制。';
  }
}
</script>

<template>
  <div v-if="action.canvasSize === masterSize" class="cs-master">
    <div class="cs-row">
      <strong>4K 透明母版 · {{ masterSize }}×{{ masterSize }} APNG</strong>
      <span v-if="action.masterBytes" class="cs-badge">{{ (action.masterBytes / 1048576).toFixed(1) }} MiB</span>
    </div>
    <div v-if="action.masterPath" class="cs-master-path">
      <div class="cs-field">
        <input
          ref="pathField"
          :value="action.masterPath"
          :title="action.masterPath"
          aria-label="4K 母版文件路径"
          readonly
          spellcheck="false"
          @focus="pathField?.select()"
          @click="pathField?.select()"
        />
      </div>
      <button type="button" class="button button-secondary button-small" @click="copyPath">
        <Copy :size="13" />复制路径
      </button>
    </div>
    <p v-else class="cs-muted" role="alert">未找到母版路径，请检查工程文件或重新抠图。</p>
    <p v-if="copyStatus" class="cs-muted" role="status">{{ copyStatus }}</p>
    <p class="cs-muted">预览和桌宠注册使用播放版。查看 4K 细节时，请从本地路径打开母版。</p>
    <p class="cs-muted">改回普通尺寸会保留这份母版。再次生成 4K 成功后会替换它，删除动作或工程也会删除母版。需要保留时请先复制文件。</p>
  </div>
</template>
