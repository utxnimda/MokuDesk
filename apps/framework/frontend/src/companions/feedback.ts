import { clampChatOpacity, smartKinds, type SmartEvent, type SmartPet, type SmartSnapshot, type SmartContext, type SmartSettings } from './smart';

const priority = ['reply','assigned','error','draft','proactive','share','thought','receipt','memory','outing'];
export const isChat = (e:SmartEvent) => e.kind === 'proactive' || e.kind === 'reply';
const autonomous = (e:SmartEvent) => !['reply','assigned','error'].includes(e.kind);
export function level(e:SmartEvent, p:SmartSettings) {
  if (e.source && p.mutedSources.includes(e.source)) return 'record';
  if (e.kind==='share' && !e.shared && !p.unshared) return 'record';
  const value = p.levels[e.kind];
  return p.privacy && value==='panel' ? 'badge' : value;
}
const isNotice = (value:string) => ['badge','bubble','panel'].includes(value);
export function suppress(ctx:SmartContext,p:SmartSettings,now:number) {
  return !ctx.visible || ctx.locked || (p.fullscreen && ctx.fullscreen) || p.muteUntil>now;
}
export function validSnapshot(s: SmartSnapshot): boolean {
  return s?.v===1 && typeof s.topicId==='string' && typeof s.name==='string' && Array.isArray(s.topics) && Array.isArray(s.messages)
    && s.messages.every(m=>m && typeof m.text==='string' && typeof m.id==='string')
    && (!s.reply || typeof s.reply.text==='string')
    && Array.isArray(s.events) && s.events.length<=100
    && [...s.events,...(s.live?[s.live]:[])].every(e=>e && smartKinds.includes(e.kind) && typeof e.title==='string'
      && typeof e.text==='string' && typeof e.id==='string' && Number.isFinite(e.at));
}

// A page reload seeds the cursor from history. Closing a preview never edits plugin data.
export class Feedback {
  private primed = false;
  private seen = new Set<string>();
  private lastAuto = -Infinity;
  private liveId = '';
  private transient?: { event:SmartEvent; until:number };
  private faults = new Map<string,number>();
  readonly unread = new Map<string,SmartEvent>();
  bubble:SmartEvent|null = null;
  wave = '';

  read(id:string) {
    this.unread.delete(id);
    this.fold(id);
  }
  fold(id?:string) {
    if(!id || this.bubble?.id===id) this.bubble=null;
  }
  applyPreferences(ctx:SmartContext,p:SmartSettings,now:number) {
    if(this.bubble && (ctx.panelVisible || suppress(ctx,p,now) || level(this.bubble,p)!=='bubble')) this.fold();
  }
  find(id:string, snapshot:SmartSnapshot) {
    return this.unread.get(id) ?? (snapshot.live?.id===id ? snapshot.live : snapshot.events.find(e=>e.id===id));
  }
  update(s:SmartSnapshot,ctx:SmartContext,p:SmartSettings,now:number):SmartEvent|undefined {
    const blocked=suppress(ctx,p,now);
    const fresh:SmartEvent[]=[];
    for(const event of s.events){
      const known=this.seen.has(event.id) || (!!event.messageId && this.seen.has(event.messageId));
      this.seen.add(event.id);
      if(event.messageId)this.seen.add(event.messageId);
      if(!this.primed || known) continue;
      fresh.push(event);
    }
    this.primed=true;
    if(this.seen.size>500) this.seen=new Set([...this.seen].slice(-250));
    const live=s.live;
    if(live && live.id!==this.liveId && level(live,p)!=='record'){
      if(!blocked && level(live,p)==='status') this.wave='out:'+live.id;
      if(isNotice(level(live,p))) fresh.push(live);
    }
    if(this.liveId && live?.id!==this.liveId) this.read(this.liveId);
    if(live && live.id===this.liveId && this.unread.has(live.id)){
      this.unread.set(live.id, live);
      if(this.bubble?.id===live.id) this.bubble=live;
    }
    this.liveId=live?.id||'';
    if(blocked || ctx.panelVisible) this.fold();
    if(blocked) this.wave='';
    for(const [id,e] of this.unread) {
      if(!isNotice(level(e,p)) || (e.messageId && e.topicId && s.readingTopicId===e.topicId)) this.read(id);
    }
    const eligible: SmartEvent[]=[];
    for(const e of fresh){
      const how=level(e,p);
      if(how==='record'||(e.messageId && e.topicId && s.readingTopicId===e.topicId)) continue;
      if(how==='status'){
        if(!blocked && e!==live) this.transient={event:e,until:now+6000};
        continue;
      }
      if(e.kind==='error'){
        const fault=(e.source||'')+e.title;
        const last=this.faults.get(fault);
        this.faults.set(fault,now);
        for(const old of this.unread.values()){
          if(old.kind==='error' && (old.source||'')+old.title===fault) this.read(old.id);
        }
        if(last!==undefined && now-last<600_000){this.unread.set(e.id,e);continue}
      }
      this.unread.set(e.id,e);
      if(blocked || ctx.panelVisible || how==='badge')continue;
      if(autonomous(e) && now-this.lastAuto<p.intervalMinutes*60_000)continue;
      eligible.push(e);
    }
    for(const id of [...this.unread.keys()].slice(0,-60)) this.read(id);
    const chosen=eligible.sort((a,b)=>priority.indexOf(a.kind)-priority.indexOf(b.kind)||b.at-a.at)[0];
    if(!chosen || (this.bubble && priority.indexOf(this.bubble.kind)<priority.indexOf(chosen.kind)))return;
    if(autonomous(chosen)) this.lastAuto=now;
    this.wave='notice:'+chosen.id;
    if(level(chosen,p)==='panel'){this.fold();return chosen}
    this.bubble=chosen;
  }
  pet(s:SmartSnapshot,ctx:SmartContext,p:SmartSettings,now:number):SmartPet{
    const blocked=suppress(ctx,p,now);
    const live=s.live && level(s.live,p)!=='record'?s.live:null;
    const current=this.transient && this.transient.until>now && level(this.transient.event,p)==='status'?this.transient.event:null;
    const item=live??current;
    const bubble=!blocked ? this.bubble : null;
    const chatBusy=s.reply?.status==='running'||s.reply?.status==='cancelling';
    return {
      bubbleStyle:p.bubbleStyle ?? 'auto',
      bubbleLayout:p.bubbleLayout ?? 'expanded',
      chatOpacity:clampChatOpacity(p.chatOpacity),
      chatFrosted:Boolean(p.chatFrosted),
      count:blocked?0:this.unread.size, latest:[...this.unread.keys()].at(-1)||'',
      wave:blocked?'':this.wave, thinking:!blocked && !p.privacy && (!!live || chatBusy),
      status:blocked||(!item&&!chatBusy)?'':p.privacy?'伙伴活动中':chatBusy?'正在思考':
        item?.stage ? (item.stage.startsWith(item.title) ? item.stage : item.title+' · '+item.stage) : item?.title||'',
      statusId:chatBusy?'':item?.id||'',
      bubble:bubble?{ id:bubble.id, seconds:p.bubbleSeconds,chat:!p.privacy && isChat(bubble),
        canAsk:!p.privacy && canDiscuss(bubble), kind:p.privacy ? undefined : bubble.kind,
        title:p.privacy?'智能陪伴':bubble.title.slice(0,36),
        text:p.privacy?'有一条新提醒，点击查看。':bubble.text.slice(0,360) }:null,
    };
  }
}

export function canDiscuss(item:SmartEvent) {
  return !!item.episodeId && ['assigned','share','thought'].includes(item.kind);
}
