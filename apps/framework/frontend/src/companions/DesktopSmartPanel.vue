<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import { errorMessage, host } from '../core/host';
import SmartPanel from './SmartPanel.vue';
import { clampPanelSize, type PanelResizeDirection, type PanelState, type RequestMedia, type SmartAction } from './smart';
import { useSmartSurface } from './smart-controller';

const failure = ref('');
function fail(error: unknown) { failure.value = errorMessage(error); }
const state = useSmartSurface<PanelState>(host, 'panel', fail);
const media: RequestMedia = async (episodeId, action) => {
  if (!host.smart || !state.value?.visible) throw new Error('请在小窗中重试。');
  return host.smart.surface({ type: 'media', episodeId, action });
};
watch(state, panel => {
  if (!panel) return;
  document.documentElement.dataset.theme = panel.theme;
  document.documentElement.dataset.uiStyle = 'lumen';
});
function act(action: SmartAction) {
  failure.value = '';
  void host.smart?.surface({ type: 'action', action }).catch(fail);
}
function drag() {
  void host.smart?.window('drag', false, false).catch(fail);
}
function resize(dir: PanelResizeDirection) {
  void host.smart?.window(`resize:${dir}`, false, false).catch(fail);
}

let resizeSaveTimer: ReturnType<typeof setTimeout> | undefined;
let lastSavedSize = '';
function onWindowResize() {
  if (!state.value?.visible) return;
  if (resizeSaveTimer) clearTimeout(resizeSaveTimer);
  resizeSaveTimer = setTimeout(() => {
    resizeSaveTimer = undefined;
    if (!state.value?.visible) return;
    const clamped = clampPanelSize(window.innerWidth, window.innerHeight);
    if (!clamped.panelWidth || !clamped.panelHeight) return;
    const key = `${clamped.panelWidth}x${clamped.panelHeight}`;
    if (key === lastSavedSize) return;
    lastSavedSize = key;
    act({ type: 'appearance', panelWidth: clamped.panelWidth, panelHeight: clamped.panelHeight });
  }, 420);
}
onMounted(() => {
  lastSavedSize = `${Math.round(window.innerWidth)}x${Math.round(window.innerHeight)}`;
  window.addEventListener('resize', onWindowResize);
});
onUnmounted(() => {
  if (resizeSaveTimer) clearTimeout(resizeSaveTimer);
  window.removeEventListener('resize', onWindowResize);
});
</script>

<template>
  <SmartPanel v-if="state" :snapshot="state.snapshot" :view="state.view" :selected-id="state.selectedId"
    :visible="!!state.visible" :request-media="media"
    :chat-opacity="state.chatOpacity" :chat-frosted="state.chatFrosted"
    :pinned="state.pinned" :unread="state.unread" :busy="state.busy" :sent-request-id="state.sentRequestId"
    :failure="failure || state.failure" @drag="drag" @resize="resize" @close="act({type:'close'})" @open-main="act({type:'main'})"
    @pin="act({type:'pin',pinned:$event})" @appearance="act({type:'appearance',...$event})"
    @read="act({type:'read',id:$event})" @view="act({type:$event,inPanel:true})"
    @topic="act({type:'topic',id:$event})" @send="act({type:'send',message:$event})" @source="act({type:'source',url:$event})" />
  <p v-else-if="failure" class="alert alert-error" role="alert">{{failure}}</p>
</template>
<style>
html[data-surface="companion-panel"], html[data-surface="companion-panel"] :is(body,#app) {
  width:100%; height:100%; min-width:0; min-height:0; padding:0; background:transparent; overflow:hidden;
}
</style>
