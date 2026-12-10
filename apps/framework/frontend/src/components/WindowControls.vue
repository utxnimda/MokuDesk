<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue';
import type { HostAdapter } from '../core/host';

const props = defineProps<{ host: HostAdapter }>();
const maximized = ref(false);

async function syncMaximized() {
  if (!props.host.available || !props.host.isWindowMaximized) return;
  try {
    maximized.value = await props.host.isWindowMaximized();
  } catch {
    // Ignore transient query errors during window transitions.
  }
}

async function minimize() {
  if (!props.host.available || !props.host.minimizeWindow) return;
  try { await props.host.minimizeWindow(); } catch { /* handled by host */ }
}

async function toggleMaximize() {
  if (!props.host.available || !props.host.toggleMaximizeWindow) return;
  try {
    maximized.value = await props.host.toggleMaximizeWindow();
  } catch {
    void syncMaximized();
  }
}

async function close() {
  if (!props.host.available || !props.host.closeWindow) return;
  try { await props.host.closeWindow(); } catch { /* handled by host */ }
}

function onResize() {
  void syncMaximized();
}

onMounted(() => {
  void syncMaximized();
  if (typeof window !== 'undefined') window.addEventListener('resize', onResize);
});
onUnmounted(() => {
  if (typeof window !== 'undefined') window.removeEventListener('resize', onResize);
});
</script>

<template>
  <div v-if="host.available" class="window-controls" role="group" aria-label="窗口控制">
    <button class="window-control-btn" type="button" aria-label="最小化" title="最小化" @click="minimize">
      <svg width="11" height="11" viewBox="0 0 11 11" aria-hidden="true"><path d="M1.5 5.5h8" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" /></svg>
    </button>
    <button
      class="window-control-btn"
      type="button"
      :aria-label="maximized ? '还原窗口' : '最大化'"
      :title="maximized ? '还原窗口' : '最大化'"
      @click="toggleMaximize"
    >
      <svg v-if="maximized" width="11" height="11" viewBox="0 0 11 11" aria-hidden="true">
        <path d="M3.2 3.2V1.8h6v6H7.8" fill="none" stroke="currentColor" stroke-width="1.15" stroke-linejoin="round" />
        <rect x="1.8" y="3.2" width="6" height="6" rx="0.8" fill="none" stroke="currentColor" stroke-width="1.15" />
      </svg>
      <svg v-else width="11" height="11" viewBox="0 0 11 11" aria-hidden="true">
        <rect x="1.8" y="1.8" width="7.4" height="7.4" rx="1" fill="none" stroke="currentColor" stroke-width="1.15" />
      </svg>
    </button>
    <button class="window-control-btn is-close" type="button" aria-label="关闭窗口" title="关闭窗口" @click="close">
      <svg width="11" height="11" viewBox="0 0 11 11" aria-hidden="true">
        <path d="M2 2l7 7M9 2l-7 7" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" />
      </svg>
    </button>
  </div>
</template>
