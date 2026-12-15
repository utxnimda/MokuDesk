<script setup lang="ts">
import { ref, watch } from 'vue';
import { errorMessage, host } from '../core/host';
import SmartPanel from './SmartPanel.vue';
import type { PanelState, RequestMedia, SmartAction } from './smart';
import { useSmartSurface } from './smart-controller';

const failure=ref('');
function fail(error:unknown){failure.value=errorMessage(error)}
const state=useSmartSurface<PanelState>(host,'panel',fail);
const media: RequestMedia = async (episodeId, action) => {
  if (!host.smart || !state.value?.visible) throw new Error('请在小窗中重试。');
  return host.smart.surface({ type:'media', episodeId, action });
};
watch(state, panel=>{
  if(!panel)return;
  document.documentElement.dataset.theme=panel.theme;
  document.documentElement.dataset.uiStyle='lumen';
});
function act(action:SmartAction){
  failure.value='';
  void host.smart?.surface({type:'action',action}).catch(fail);
}
function drag(){
  void host.smart?.window('drag',false,false).catch(fail);
}
</script>

<template>
  <SmartPanel v-if="state" :snapshot="state.snapshot" :view="state.view" :selected-id="state.selectedId"
    :visible="!!state.visible" :request-media="media"
    :pinned="state.pinned" :unread="state.unread" :busy="state.busy" :sent-request-id="state.sentRequestId"
    :failure="failure || state.failure" @drag="drag" @close="act({type:'close'})" @open-main="act({type:'main'})"
    @pin="act({type:'pin',pinned:$event})" @read="act({type:'read',id:$event})" @view="act({type:$event,inPanel:true})"
    @topic="act({type:'topic',id:$event})" @send="act({type:'send',message:$event})" @source="act({type:'source',url:$event})" />
  <p v-else-if="failure" class="alert alert-error" role="alert">{{failure}}</p>
</template>
<style>
html[data-surface="companion-panel"], html[data-surface="companion-panel"] :is(body,#app) {
  width:100%; height:100%; min-width:0; min-height:0; padding:0; background:transparent; overflow:hidden;
}
</style>
