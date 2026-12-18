<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { BRIDGE_PROTOCOL, type Appearance } from '../../module-sdk/src/index';
import { createPackageBroker, isModuleHello, packageAppearance } from '../../frontend/src/core/package-broker';
import { callModuleRpc, RemoteApiError, type MobileModuleEntry } from './api';

const props = defineProps<{
  module: MobileModuleEntry;
  appearance: Appearance;
  frosted: boolean;
  visible: boolean;
}>();

const emit = defineEmits<{ unauthorized: [] }>();

const frame = ref<HTMLIFrameElement | null>(null);
const loading = ref(true);
const error = ref('');

const generation = ref('');
let port: MessagePort | null = null;
let broker: ReturnType<typeof createPackageBroker> | null = null;
let visibilityNegotiated = false;

function newGeneration(): string {
  return `m-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

const iframeSrc = computed(() => {
  if (!props.module.uiUrl || !generation.value) return '';
  const origin = encodeURIComponent(window.location.origin);
  return `${props.module.uiUrl}#nd-host-origin=${origin}&nd-generation=${encodeURIComponent(generation.value)}`;
});

function teardown() {
  broker?.dispose();
  broker = null;
  if (port) {
    port.onmessage = null;
    port.close();
    port = null;
  }
  visibilityNegotiated = false;
}

function initSession() {
  teardown();
  generation.value = newGeneration();
  loading.value = true;
  error.value = '';
}

function postTheme() {
  if (!port || !generation.value) return;
  const payload = packageAppearance(props.appearance, 'lumen', undefined, { frosted: props.frosted });
  port.postMessage({ type: 'theme', generation: generation.value, ...payload, hostBackdrop: 'transparent' });
}

function postVisibility() {
  if (!port || !generation.value || !visibilityNegotiated) return;
  port.postMessage({ type: 'visibility', generation: generation.value, visible: props.visible && !document.hidden });
}

function onWindowMessage(event: MessageEvent) {
  const win = frame.value?.contentWindow;
  if (!win || !generation.value) return;
  if (!isModuleHello(event, win, window.location.origin, generation.value)) return;
  teardown();

  const channel = new MessageChannel();
  port = channel.port1;
  const currentGen = generation.value;
  visibilityNegotiated = (event.data as { moduleVisibility?: unknown }).moduleVisibility === 1;

  broker = createPackageBroker(
    currentGen,
    async (method, params) => {
      try {
        return await callModuleRpc(props.module.id, method, params);
      } catch (e) {
        if (e instanceof RemoteApiError && e.status === 401) emit('unauthorized');
        throw e;
      }
    },
    () => {
      loading.value = false;
    },
  );

  port.onmessage = (msg) => {
    void broker?.receive(msg.data, (reply) => port?.postMessage(reply));
  };
  port.start();

  const appearance = packageAppearance(props.appearance, 'lumen', undefined, { frosted: props.frosted });
  win.postMessage(
    {
      type: 'nimdadesk:connect',
      protocol: BRIDGE_PROTOCOL,
      identity: {
        moduleId: props.module.id,
        version: props.module.version,
        digest: props.module.digest,
        generation: currentGen,
      },
      ...appearance,
      hostBackdrop: 'transparent',
      viewport: { formFactor: 'mobile' },
      ...(visibilityNegotiated ? { moduleVisibility: 1, visible: props.visible && !document.hidden } : {}),
    },
    window.location.origin,
    [channel.port2],
  );
}

watch(() => `${props.module.id}@${props.module.digest}`, initSession, { immediate: true });
watch([() => props.appearance, () => props.frosted], postTheme);
watch(() => props.visible, postVisibility);

function onDocumentVisibility() {
  postVisibility();
}

onMounted(() => {
  window.addEventListener('message', onWindowMessage);
  document.addEventListener('visibilitychange', onDocumentVisibility);
});
onUnmounted(() => {
  window.removeEventListener('message', onWindowMessage);
  document.removeEventListener('visibilitychange', onDocumentVisibility);
  teardown();
});
</script>

<template>
  <div class="mobile-frame-wrap">
    <div v-if="loading" class="mobile-frame-status">正在连接桌面 {{ module.label }}…</div>
    <div v-if="error" class="mobile-frame-error">{{ error }}</div>
    <iframe
      v-if="iframeSrc"
      ref="frame"
      :key="generation"
      class="mobile-module-iframe"
      :src="iframeSrc"
      :title="module.label"
      sandbox="allow-scripts allow-same-origin allow-forms"
    />
  </div>
</template>

<style scoped>
.mobile-frame-wrap {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.mobile-module-iframe {
  flex: 1 1 auto;
  width: 100%;
  height: 100%;
  border: 0;
  background: transparent;
}
.mobile-frame-status,
.mobile-frame-error {
  padding: 14px 16px;
  font-size: 13px;
  color: var(--muted);
  text-align: center;
}
.mobile-frame-error {
  color: #ef4444;
}
</style>
