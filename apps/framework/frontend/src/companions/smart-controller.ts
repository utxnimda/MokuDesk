import { onMounted, onUnmounted, provide, reactive, shallowRef, watch, type InjectionKey, type Ref } from 'vue';
import { errorMessage, type HostAdapter } from '../core/host';
import { Feedback, isChat, validSnapshot } from './feedback';
import { emptyReceipt, quickMessage, quickPet } from './pet-quick';
import { clampChatOpacity, clampPanelSize, smartDefaults, type PanelState, type SmartAction, type SmartContext, type SmartEvent, type SmartSettings, type SmartSnapshot, type SmartSurfaceKey, type SmartUpdate, type SmartView } from './smart';

interface Config { provider:string; settings:SmartSettings|null }
interface SmartControls {
  provider:string; settings:SmartSettings; summary:string; busy:boolean; failure:string;
  save(settings:SmartSettings):void; preview():void;
  show(view:SmartView):void; openProvider():void;
}
export const smartKey:InjectionKey<SmartControls> = Symbol('companion feedback controls');

export function useSmartCompanion(host:HostAdapter,theme:Ref<string>,navigate:(id:string,builtin?:boolean)=>void) {
  const port=host.smart;
  if(!port)return;
  const state=reactive<SmartControls>({
    provider:'',settings:smartDefaults(),summary:'',busy:false,failure:'',
    show(view){void openImmediate({type:view})},
    openProvider(){if(state.provider)navigate(state.provider)},
    save(settings){enqueue(()=>save(settings))},
    preview(){enqueue(async()=>{
      state.busy=true;
      state.failure='';
      try { state.summary=await port.request<string>({type:'preview',provider:state.provider}) }
      finally { state.busy=false }
    })},
  });
  provide(smartKey,state);
  let feedback=new Feedback();
  let snapshot:SmartSnapshot|null=null;
  let ctx:SmartContext={visible:false,fullscreen:false,locked:true,panelVisible:false};
  let panel:PanelState=emptyPanel();
  let quick=emptyReceipt();
  let disposed=false;
  let panelCreated=false;
  let requestedTopic:string|null=null;
  let connectionFailure='';
  let sync=Promise.resolve();
  const cleanup:Array<()=>void>=[];
  function emptyPanel():PanelState{
    return {snapshot:null,view:'chat',selectedId:'',pinned:false,busy:false,failure:'',sentRequestId:'',theme:theme.value,unread:[]};
  }
  function enqueue(run:()=>Promise<void>){
    sync=sync.then(async()=>{if(!disposed)await run()}).catch(async e=>{
      if(disposed)return;
      state.failure=errorMessage(e);
      panel.failure=state.failure;
      panel.busy=false;
      try{await publish()}catch(failure){console.error('Companion display update failed',errorMessage(failure))}
    });
    return sync;
  }

  async function publish(){
    if(!port||disposed)return;
    const p=state.settings;
    const now=Date.now();
    if(!state.provider||!p.enabled){
      await port.surface({type:'publish',pet:null,menu:null,panel:null});
      return;
    }
    panel.theme=theme.value;
    panel.chatOpacity=clampChatOpacity(p.chatOpacity);
    panel.chatFrosted=Boolean(p.chatFrosted);
    panel.visible=ctx.panelVisible && !ctx.locked;
    panel.unread=[...feedback.unread.keys()];
    // Keep unread records navigable if they have fallen out of the plugin's recent slice.
    const older=[...feedback.unread.values()].filter(e=>snapshot?.live?.id!==e.id && !snapshot?.events.some(row=>row.id===e.id));
    panel.snapshot=snapshot && (!requestedTopic||requestedTopic===snapshot.topicId)
      ? {...snapshot,events:[...older,...snapshot.events]}:null;
    const petQuick=snapshot
      ? quickPet(snapshot,ctx,p,quick,panel.busy || !!requestedTopic && requestedTopic!==snapshot.topicId)
      : null;
    const syncHint=!snapshot
      ? (connectionFailure || '正在等待伙伴初次同步…')
      : !petQuick
        ? (ctx.locked ? '系统当前处于锁屏/勿扰态，解锁后恢复（或点右上角 ↗ 在独立小窗聊）。'
          : !ctx.visible ? '正在同步桌面宠物窗口状态…'
          : !snapshot.topicId ? '伙伴尚未准备好当前话题，请打开虚拟伙伴页签检查。'
          : '正在同步伙伴…')
        : undefined;
    const pet=snapshot ? {
      ...feedback.pet(snapshot,ctx,p,now),
      quick:petQuick,
      ...(syncHint ? { syncHint } : {}),
    } : {
      bubbleStyle:p.bubbleStyle ?? 'auto',
      bubbleLayout:p.bubbleLayout ?? 'expanded',
      chatOpacity:clampChatOpacity(p.chatOpacity),
      chatFrosted:Boolean(p.chatFrosted),
      count:0,latest:'',thinking:false,wave:'',status:'',statusId:'',bubble:null,
      ...(syncHint ? { syncHint } : {}),
    };
    await port.surface({type:'publish',pet,
      panel:panelCreated ? panel : null,menu:{paused:p.paused,muted:now<p.muteUntil,live:!!snapshot?.live}});
  }

  async function apply(config:Config|null){
    const changed=state.provider!==config?.provider;
    state.provider=config?.provider||'';
    state.settings=config?.settings??smartDefaults();
    if(changed||!state.settings.enabled){
      feedback=new Feedback(); snapshot=null;panel=emptyPanel();quick=emptyReceipt();requestedTopic=null;panelCreated=false;
      state.summary='';
    }
    state.failure='';
    feedback.applyPreferences(ctx,state.settings,Date.now());
    await publish();
  }
  async function refresh(){
    if(port)await apply(await port.request<Config|null>({type:'status'}));
  }
  async function save(settings:SmartSettings){
    if(!port || !state.provider)return;
    state.busy=true;
    try {await apply(await port.request<Config|null>({type:'save',provider:state.provider,settings}))}
    catch(e){await refresh();throw e}
    finally{state.busy=false}
  }
  async function setTopic(id:string|null){
    if(!port)return;
    await port.request({type:'topic',id});
    requestedTopic=id;
  }
  async function open(view:SmartView,event?:SmartEvent,automatic=false){
    if(!port)return;
    panel.view=view; panel.selectedId=event?.id||''; panel.failure='';
    panelCreated=true;
    feedback.fold();
    if(view==='chat' && event?.topicId && event.topicId!==snapshot?.topicId)await setTopic(event.topicId);
    await publish();
    try {
      await port.window('show',automatic,panel.pinned);
      ctx.panelVisible=true;
      await publish();
    } catch(e){
      if(!automatic||!errorMessage(e).includes('COMPANION_PANEL_SUPPRESSED'))throw e;
    }
  }

  async function receive(update:SmartUpdate){
    if(update.refresh)return refresh();
    if(!state.settings.enabled || !port)return;
    const s=update.snapshot;
    if(update.error || !s || !update.context || !validSnapshot(s)){
      feedback.fold();
      snapshot=null;
      connectionFailure=update.error || '伙伴数据格式不兼容，请检查插件版本。';
      throw new Error(connectionFailure);
    }
    if(connectionFailure){
      if(panel.failure===connectionFailure)panel.failure='';
      if(state.failure===connectionFailure)state.failure='';
      connectionFailure='';
    }
    if(snapshot && snapshot.topicId!==s.topicId)quick.failure='';
    quick.awaitingSnapshot=false;
    ctx=update.context;
    snapshot=s;
    state.summary=s.summary;
    if(requestedTopic && !s.topics.some(t=>t.id===requestedTopic))await setTopic(null);
    if(ctx.locked && ctx.panelVisible)await port.window('hide',false,panel.pinned);
    const selected=feedback.update(snapshot,ctx,state.settings,Date.now());
    if(selected)await open(isChat(selected)?'chat':'feed',selected,true);
    else await publish();
  }

  async function act(action:SmartAction){
    if(!port||!state.settings.enabled)return;
    const id=action.id||'';
    const item=snapshot?feedback.find(id,snapshot):undefined;
    switch(action.type){
      case 'chat':case 'feed':
        if(action.inPanel){panel.view=action.type;panel.selectedId='';break}
        return open(action.type);
      case 'live':return open('feed',snapshot?.live??undefined);
      case 'open':return open(!item||isChat(item)?'chat':'feed',item);
      case 'later':feedback.fold(id);break;
      case 'read':feedback.read(id);break;
      case 'topic':await setTopic(id);panel.selectedId='';break;
      case 'pin':panel.pinned=!!action.pinned;await port.window('show',false,panel.pinned);break;
      case 'close':await port.window('hide',false,panel.pinned);ctx.panelVisible=false;break;
      case 'main':case 'settings':
        await host.openCompanionApp();
        if (action.type === 'main') navigate(state.provider);
        else navigate('settings', true);
        return;
      case 'pause':return save({...state.settings,paused:!state.settings.paused});
      case 'mute':return save({...state.settings,muteUntil:action.until??0});
      case 'appearance': {
        const next = {
          ...state.settings,
          ...(action.chatOpacity !== undefined ? { chatOpacity: clampChatOpacity(action.chatOpacity) } : {}),
          ...(action.chatFrosted !== undefined ? { chatFrosted: Boolean(action.chatFrosted) } : {}),
          ...clampPanelSize(action.panelWidth, action.panelHeight),
        };
        // Deduplicate against confirmed preferences, not the last attempted IPC.
        const keys = ['panelWidth','panelHeight','chatOpacity','chatFrosted'] as const;
        if (keys.some(key => next[key] !== state.settings[key])) return save(next);
        return;
      }
      case 'sync':
        if(!snapshot)return refresh();
        break;
      case 'source':
        if(action.url)await port.request({type:'source',url:action.url});
        break;
      case 'quickSend': {
        quick.failure='';
        panel.busy=true;
        try {
          await publish();
          if(!snapshot || ctx.locked || !ctx.visible || (requestedTopic && requestedTopic!==snapshot.topicId)) {
            throw new Error('伙伴正在同步，请稍后重试。');
          }
          if(quick.awaitingSnapshot || ['running','cancelling'].includes(snapshot.reply?.status || '')) {
            throw new Error('请等当前回答结束后再发送。');
          }
          const message=quickMessage(action.message,id,item,snapshot,state.settings);
          await port.request({type:'send',message});
          quick.sentRequestId=message.requestId;
          quick.awaitingSnapshot=true;
          if(id)feedback.read(id);
          if(message.topicId!==snapshot.topicId)await setTopic(message.topicId);
        } catch(e) {
          quick.failure=errorMessage(e);
        } finally {
          panel.busy=false;
        }
        break;
      }
      case 'send':
        if(!action.message||panel.busy)return;
        panel.busy=true;panel.failure='';
        await publish();
        try{
          await port.request({type:'send',message:action.message});
          panel.sentRequestId=action.message.requestId;
        }catch(e){panel.failure=errorMessage(e)}
        finally{panel.busy=false}
        break;
    }
    await publish();
  }
  function fastOpenAction(action: SmartAction): boolean {
    return (
      !action.inPanel &&
      (action.type === 'chat' || action.type === 'feed' || action.type === 'open' || action.type === 'live')
    );
  }
  async function openImmediate(action: SmartAction) {
    if (!port || !state.settings.enabled || disposed) return;
    const id = action.id || '';
    const item = snapshot ? feedback.find(id, snapshot) : undefined;
    const view: SmartView =
      action.type === 'feed' || action.type === 'live'
        ? 'feed'
        : action.type === 'open'
          ? (!item || isChat(item) ? 'chat' : 'feed')
          : 'chat';
    const target = action.type === 'live' ? (snapshot?.live ?? undefined) : item;
    panel.view = view;
    panel.selectedId = target?.id || '';
    panel.failure = '';
    panelCreated = true;
    feedback.fold();
    try {
      // Publish latest cached snapshot & reveal window immediately without waiting for in-flight quickSend/snapshot RPCs.
      await publish();
      await port.window('show', false, panel.pinned);
      ctx.panelVisible = true;
      await publish();
    } catch (e) {
      if (!disposed) {
        state.failure = errorMessage(e);
        panel.failure = state.failure;
        try { await publish(); } catch { /* ignore */ }
      }
      return;
    }
    if (view === 'chat' && target?.topicId && target.topicId !== snapshot?.topicId) {
      enqueue(async () => {
        await setTopic(target.topicId!);
        await publish();
      });
    }
  }
  onMounted(()=>{
    enqueue(async()=>{
      for(const listen of [
        ()=>port.listen<SmartUpdate>('smart-snapshot',s=>enqueue(()=>receive(s))),
        ()=>port.listen<SmartAction>('smart-action',a=>{
          if (fastOpenAction(a)) {
            void openImmediate(a);
          } else {
            enqueue(()=>act(a));
          }
        }),
        ()=>host.subscribePackagesChanged(()=>enqueue(refresh)),
      ]) {
        const release=await listen();
        if(disposed){release();return}
        cleanup.push(release);
      }
      await refresh();
    });
  });
  watch(theme,()=>{if(panelCreated)enqueue(publish)});
  onUnmounted(()=>{disposed=true;cleanup.forEach(fn=>fn())});
  return state;
}

// Each owned window can read only its own presentation, never a module session/token.
export function useSmartSurface<T>(host:HostAdapter,surface:SmartSurfaceKey,fail:(e:unknown)=>void,resync?:Ref<number>){
  const value=shallowRef<T|null>(null);
  let dispose:(()=>void)|undefined;
  let closed=false;
  async function readNow(){
    if(!host.smart||closed)return;
    try{
      const state=await host.smart.surface<T|null>({type:'read'});
      if(!closed)value.value=state;
    }catch(e){fail(e)}
  }
  onMounted(async()=>{
    if(!host.smart)return;
    try{
      let updated=false;
      dispose=await host.smart.listen<T|null>(`smart-update-${surface}`,next=>{updated=true;value.value=next});
      if(closed){dispose();return}
      const state=await host.smart.surface<T|null>({type:'read'});
      if(!updated&&!closed)value.value=state;
    }catch(e){fail(e)}
  });
  if(resync) watch(resync,()=>{void readNow()});
  onUnmounted(()=>{closed=true;dispose?.()});
  return value;
}
