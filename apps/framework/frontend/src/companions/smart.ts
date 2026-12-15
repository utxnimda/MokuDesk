export const smartKinds = ['proactive', 'reply', 'assigned', 'outing', 'share', 'receipt', 'draft', 'thought', 'memory', 'error'] as const;
export type SmartKind = typeof smartKinds[number];
export type SmartLevel = 'record' | 'status' | 'badge' | 'bubble' | 'panel';
export type SmartMode = 'quiet' | 'daily' | 'bubbles' | 'active';
export type BubbleStyle = 'auto' | 'dialogue' | 'cloud' | 'round';
export type BubbleLayout = 'expanded' | 'expandable' | 'summary';
export type PanelResizeDirection = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw';
export type PanelWindowAction = 'show' | 'hide' | 'drag' | `resize:${PanelResizeDirection}`;
export const CHAT_OPACITY_MIN = 35;
export const CHAT_OPACITY_MAX = 100;
export const PANEL_WIDTH_MIN = 310;
export const PANEL_WIDTH_MAX = 920;
export const PANEL_HEIGHT_MIN = 260;
export const PANEL_HEIGHT_MAX = 1200;
export function clampChatOpacity(value: number | undefined | null): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return CHAT_OPACITY_MAX;
  return Math.max(CHAT_OPACITY_MIN, Math.min(CHAT_OPACITY_MAX, Math.round(value)));
}
export function clampPanelSize(width?: number | null, height?: number | null): { panelWidth?: number; panelHeight?: number } {
  const out: { panelWidth?: number; panelHeight?: number } = {};
  if (typeof width === 'number' && Number.isFinite(width)) {
    out.panelWidth = Math.max(PANEL_WIDTH_MIN, Math.min(PANEL_WIDTH_MAX, Math.round(width)));
  }
  if (typeof height === 'number' && Number.isFinite(height)) {
    out.panelHeight = Math.max(PANEL_HEIGHT_MIN, Math.min(PANEL_HEIGHT_MAX, Math.round(height)));
  }
  return out;
}
export interface SmartSettings {
  enabled: boolean;
  paused: boolean;
  muteUntil: number;
  privacy: boolean;
  fullscreen: boolean;
  unshared: boolean;
  mutedSources: string[];
  bubbleSeconds: number;
  bubbleStyle?: BubbleStyle;
  bubbleLayout?: BubbleLayout;
  chatOpacity?: number;
  chatFrosted?: boolean;
  panelWidth?: number;
  panelHeight?: number;
  intervalMinutes: number;
  levels: Record<SmartKind, SmartLevel>;
}
export function smartPreset(mode: SmartMode): SmartSettings['levels'] {
  const levels: Record<SmartMode, SmartLevel[]> = {
    quiet: ['badge','badge','badge','record','record','record','badge','record','record','badge'],
    daily: ['bubble','bubble','bubble','status','bubble','record','badge','badge','record','bubble'],
    bubbles: ['bubble','bubble','bubble','bubble','bubble','bubble','bubble','bubble','status','bubble'],
    active: ['panel','panel','bubble','status','bubble','badge','bubble','bubble','status','bubble'],
  };
  return Object.fromEntries(smartKinds.map((key, i) => [key, levels[mode][i]])) as SmartSettings['levels'];
}
export interface SmartMedia {
  episodeId: string; type: 'video' | 'article'; title: string; inline: boolean;
  source?: string; author?: string; duration?: string; views?: number;
}
export type MediaAction = 'cover' | 'stream' | 'open';
export interface MediaResult {
  coverDataUrl?: string; streamUrl?: string; quality?: string; opened?: boolean;
  duration?: string; views?: number;
}
export type RequestMedia = (episodeId: string, action: MediaAction) => Promise<MediaResult>;
export interface SmartEvent {
  id: string; kind: SmartKind; title: string; text: string; at: number;
  source?: string; topicId?: string; messageId?: string; episodeId?: string;
  shared?: boolean; stage?: string; url?: string;
  media?: SmartMedia;
}
export interface SmartSnapshot {
  v: 1; name: string; summary: string; topicId: string;
  topics: {id: string; title: string}[];
  messages: {id: string; role: 'user' | 'assistant'; text: string; kind?: 'proactive' | 'reply'; media?: SmartMedia}[];
  reply?: {text: string; status: string; error?: string} | null;
  live?: SmartEvent | null; events: SmartEvent[]; readingTopicId?: string | null;
}
export type SmartView = 'chat' | 'feed';
export function smartDefaults(): SmartSettings {
  return {enabled:false,paused:false,muteUntil:0,privacy:false,fullscreen:true,unshared:false,
    mutedSources:[],bubbleSeconds:8,intervalMinutes:10,levels:smartPreset('daily')};
}
export interface QuickPet {
  name: string; topicId: string; busy: boolean; sentRequestId: string; failure: string;
  reply: string; replyId?: string;
  feed: {id: string; title: string; text: string; canAsk: boolean}[];
}
export interface SmartPet {
  bubbleStyle?: BubbleStyle;
  bubbleLayout?: BubbleLayout;
  chatOpacity?: number;
  chatFrosted?: boolean;
  count: number; latest: string; thinking: boolean; wave: string; status: string; statusId: string;
  bubble: {id:string; title:string; text:string; chat:boolean; seconds:number; canAsk?:boolean; kind?:SmartKind} | null;
  quick?: QuickPet | null;
  syncHint?: string;
}
export interface SmartMenu { muted:boolean; paused:boolean; live:boolean }
export interface PanelState {
  visible?: boolean;
  snapshot:SmartSnapshot|null; view:SmartView; selectedId:string; unread:string[]; pinned:boolean;
  busy:boolean; failure:string; sentRequestId:string; theme:string;
  chatOpacity?: number;
  chatFrosted?: boolean;
}
export interface SmartContext {visible:boolean;fullscreen:boolean;locked:boolean;panelVisible:boolean}
export interface SmartUpdate {snapshot?:SmartSnapshot; context?:SmartContext;error?:string;refresh?:boolean}
export interface SmartAction {
  type:'chat'|'feed'|'open'|'later'|'topic'|'send'|'quickSend'|'read'|'source'|'pin'|'close'|'main'|'live'|'mute'|'pause'|'settings'|'sync'|'appearance';
  generation?:number; message?:SmartSend; id?:string; url?:string; pinned?:boolean; until?:number; inPanel?:boolean;
  chatOpacity?: number; chatFrosted?: boolean; panelWidth?: number; panelHeight?: number;
}
export type SmartSurfaceKey = 'pet' | 'panel' | 'menu';
export interface SmartBridge {
  request<T>(request:{type:'status'}|{type:'preview';provider:string}|{type:'save';provider:string;settings:SmartSettings}
    |{type:'source';url:string}|{type:'send';message:SmartSend}|{type:'topic';id:string|null}):Promise<T>;
  surface<T>(request:{type:'read'}|{type:'action';action:SmartAction}
    |{type:'media';episodeId:string;action:MediaAction}
    |{type:'publish';pet:SmartPet|null;menu:SmartMenu|null;panel:PanelState|null}):Promise<T>;
  window(action:PanelWindowAction,automatic:boolean,pinned:boolean):Promise<void>;
  listen<T>(event:`smart-update-${SmartSurfaceKey}`|'smart-action'|'smart-snapshot',handler:(value:T)=>void):Promise<()=>void>;
}
export interface SmartSend { topicId: string; text: string; requestId: string; focusEpisodeId?: string }
