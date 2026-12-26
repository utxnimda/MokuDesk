<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import {
  ArrowLeft, ArrowUpRight, ChevronRight, Compass, ExternalLink, GripHorizontal,
  MessageCircle, MessagesSquare, Pin, PinOff, Send, SlidersHorizontal, Sparkles, X,
} from '@lucide/vue';
import { isChat } from './feedback';
import { CHAT_OPACITY_MAX, CHAT_OPACITY_MIN, clampChatOpacity, type PanelResizeDirection, type RequestMedia, type SmartEvent, type SmartSend, type SmartSnapshot, type SmartView } from './smart';
import { createPanelMedia } from './panel-media';
import SmartMediaCard from './SmartMediaCard.vue';
import LumenSelect from '../components/LumenSelect.vue';

const props = defineProps<{
  snapshot: SmartSnapshot | null;
  view: SmartView;
  selectedId: string;
  unread: string[];
  pinned: boolean;
  busy: boolean;
  failure: string;
  sentRequestId: string;
  visible?: boolean;
  requestMedia?: RequestMedia;
  chatOpacity?: number;
  chatFrosted?: boolean;
}>();
const emit = defineEmits<{
  view: [view: SmartView];
  topic: [topicId: string];
  read: [id: string];
  send: [payload: SmartSend];
  source: [url: string];
  pin: [enabled: boolean];
  appearance: [patch: { chatOpacity?: number; chatFrosted?: boolean }];
  drag: [];
  resize: [direction: PanelResizeDirection];
  close: [];
  openMain: [];
}>();

const chat = computed(() => props.view === 'chat');
const mediaSession = createPanelMedia(async (id, action) => {
  if (!props.requestMedia) throw new Error('当前宿主不支持媒体卡片。');
  return props.requestMedia(id, action);
});
function closePanel() {
  mediaSession.playing.value = undefined;
  emit('close');
}
watch(() => props.visible, visible => {
  if (!visible) {
    mediaSession.clear();
    appearanceOpen.value = false;
  } else if (chat.value) {
    scrollToMessage(props.selectedId);
  }
});
const topicId = computed(() => props.snapshot?.topicId || '');
const topicTitle = computed(() => props.snapshot?.topics.find(topic => topic.id === topicId.value)?.title || '未命名话题');
const topicOptions = computed(() =>
  (props.snapshot?.topics ?? []).map(topic => ({
    value: topic.id,
    label: `${unreadTopics.value.has(topic.id) ? '● ' : ''}${topic.title || '未命名话题'}`,
  })),
);

const appearanceOpen = ref(false);
const draggingOpacity = ref(false);
const draftOpacity = ref(clampChatOpacity(props.chatOpacity));
const draftFrosted = ref(Boolean(props.chatFrosted));
watch(() => props.chatOpacity, value => {
  if (!draggingOpacity.value) draftOpacity.value = clampChatOpacity(value);
});
watch(() => props.chatFrosted, value => {
  draftFrosted.value = Boolean(value);
});
const sliderPct = computed(() => ((draftOpacity.value - CHAT_OPACITY_MIN) / (CHAT_OPACITY_MAX - CHAT_OPACITY_MIN)) * 100);
const panelStyle = computed(() => {
  const ratio = draftOpacity.value / 100;
  // Frosted mode sits above live Win11 Acrylic blur so a slightly airier tint lets the blur shine through
  const bgPct = Math.round((draftFrosted.value ? ratio * 0.78 : ratio) * 100);
  const cardPct = Math.round(Math.min(0.96, Math.max(0.56, ratio * 0.94)) * 100);
  const composerPct = Math.round(Math.min(0.97, Math.max(0.62, ratio * 0.96)) * 100);
  return {
    '--panel-bg-pct': `${bgPct}%`,
    '--panel-card-pct': `${cardPct}%`,
    '--panel-composer-pct': `${composerPct}%`,
    '--panel-alpha': String(ratio),
  };
});
function onPanelOpacityInput(event: Event) {
  draggingOpacity.value = true;
  draftOpacity.value = clampChatOpacity(Number((event.target as HTMLInputElement).value));
}
function onPanelOpacityCommit(event: Event) {
  draggingOpacity.value = false;
  const next = clampChatOpacity(Number((event.target as HTMLInputElement).value));
  draftOpacity.value = next;
  emit('appearance', { chatOpacity: next });
}
function togglePanelFrosted() {
  const next = !draftFrosted.value;
  draftFrosted.value = next;
  emit('appearance', { chatFrosted: next });
}
const reply = computed(() => props.snapshot?.reply);
const streaming = computed(() => ['running', 'cancelling'].includes(reply.value?.status || ''));
const feed = computed(() => {
  const { events = [], live } = props.snapshot || {};
  const history = events.filter(event => !isChat(event) && event.id !== live?.id).sort((a, b) => b.at - a.at);
  return live ? [live, ...history] : history;
});
const detailId = ref(props.selectedId);
const detail = computed<SmartEvent | undefined>(previous => {
  const fresh = feed.value.find(row => row.id === detailId.value);
  // A retained unread card outside the recent slice drops out once acknowledged.
  // Keep its detail until navigation, without retaining an ended live activity.
  return fresh ?? (previous?.id === detailId.value && !previous.stage ? previous : undefined);
});
const activeOuting = computed(() => !chat.value && !!detail.value && detail.value.id === props.snapshot?.live?.id);
const canDiscuss = computed(() => detail.value?.episodeId && ['assigned', 'share', 'thought'].includes(detail.value.kind));
const now = ref(Date.now());
const elapsed = computed(() => {
  const start = props.snapshot?.live?.at;
  if (!start) return '';
  const seconds = Math.max(0, Math.floor((now.value - start) / 1000));
  return seconds < 60 ? seconds + ' 秒' : Math.floor(seconds / 60) + ' 分 ' + (seconds % 60) + ' 秒';
});
const unread = computed(() => new Set(props.unread));
const feedUnread = computed(() => feed.value.filter(item => unread.value.has(item.id)).length);
const chatUnread = computed(() => (props.snapshot?.events || []).filter(item => isChat(item) && unread.value.has(item.id)));
const unreadTopics = computed(() => new Set(chatUnread.value.map(item => item.topicId)));
// A notification can outlive the worker's bounded chat history. Do not treat an
// off-screen conversation as read or leave an unreachable badge on the pet.
const earlierUnread = computed(() => {
  const visibleIds = new Set(props.snapshot?.messages.map(item => item.id));
  return chatUnread.value.filter(item => item.topicId === topicId.value && item.messageId && !visibleIds.has(item.messageId));
});
const messageList = ref<HTMLElement>();
const feedList = ref<HTMLElement>();
const editor = ref<HTMLTextAreaElement>();
const composerHeight = ref<number>(48);
let composerDrag: { startY: number; startH: number; pointerId: number } | null = null;
function startComposerResize(event: PointerEvent) {
  if (event.button !== 0) return;
  composerDrag = { startY: event.clientY, startH: editor.value?.offsetHeight || composerHeight.value, pointerId: event.pointerId };
  (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
}
function moveComposerResize(event: PointerEvent) {
  if (!composerDrag || composerDrag.pointerId !== event.pointerId) return;
  const delta = composerDrag.startY - event.clientY;
  composerHeight.value = Math.max(42, Math.min(240, Math.round(composerDrag.startH + delta)));
}
function endComposerResize(event: PointerEvent) {
  if (!composerDrag || composerDrag.pointerId !== event.pointerId) return;
  const target = event.currentTarget as HTMLElement;
  if (target.hasPointerCapture(event.pointerId)) target.releasePointerCapture(event.pointerId);
  composerDrag = null;
}
const sourceName = (source?: string) => source === 'bilibili' ? 'B 站' : source === 'acfun' ? 'AcFun' : source;
const timestamp = (at: number) => new Date(at).toLocaleString('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
});

// Drafts only live in this window, per topic. A failed or late reply must never discard newer input.
type Draft = { text: string; reference?: { id: string; title: string } };
const drafts = reactive(new Map<string, Draft>());
watch(topicId, key => { if (!drafts.has(key)) drafts.set(key, { text: '' }); }, { immediate: true });
const draft = computed(() => drafts.get(topicId.value)!);
let pending: SmartSend | undefined;
const canSend = computed(() => !!topicId.value && !props.busy && !streaming.value && !!draft.value.text.trim());
function send() {
  if (!canSend.value || pending) return;
  pending = {
    requestId: crypto.randomUUID(), topicId: topicId.value, text: draft.value.text,
    ...(draft.value.reference ? { focusEpisodeId: draft.value.reference.id } : {}),
  };
  emit('send', pending);
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    send();
  }
}
watch(() => props.sentRequestId, id => {
  if (!pending || id !== pending.requestId) return;
  const original = drafts.get(pending.topicId);
  if (original && original.text === pending.text && original.reference?.id === pending.focusEpisodeId) {
    drafts.set(pending.topicId, { text: '' });
  }
  pending = undefined;
  scrollToMessage();
});
watch(() => [props.busy, props.failure], () => {
  if (props.failure && !props.busy) pending = undefined;
});
let focusAfterDiscussion = false;
function discuss(item: SmartEvent) {
  if (!item.episodeId || !topicId.value) return;
  draft.value.reference = { id: item.episodeId, title: item.title };
  if (!draft.value.text.trim()) draft.value.text = '聊聊这次见闻吧，你印象最深的是什么？';
  focusAfterDiscussion = true;
  emit('view', 'chat');
}

function openDetail(id: string) {
  detailId.value = id;
  nextTick(() => {
    feedList.value?.scrollTo(0, 0);
    markVisible();
  });
}
function changeView(view: SmartView) {
  if (view === 'feed') detailId.value = '';
  emit('view', view);
}
const readSent = new Set<string>();
function mark(id: string) {
  if (readSent.has(id)) return;
  readSent.add(id);
  emit('read', id);
}
function markVisible() {
  if (!props.visible || document.hidden || !document.hasFocus()) return;
  if (!chat.value) {
    if (detail.value && feedList.value?.clientHeight && unread.value.has(detail.value.id)) mark(detail.value.id);
    return;
  }
  const list = messageList.value;
  if (!list?.clientHeight) return;
  const viewport = list.getBoundingClientRect();
  for (const item of props.snapshot?.events || []) {
    if (!unread.value.has(item.id) || !item.messageId || (item.topicId && item.topicId !== topicId.value)) continue;
    const row = [...list.children].find(child => child.getAttribute('data-message') === item.messageId);
    if (!row) continue;
    const bounds = row.getBoundingClientRect();
    if (bounds.height && Math.min(viewport.bottom, bounds.bottom) - Math.max(viewport.top, bounds.top) >= Math.min(32, bounds.height)) {
      mark(item.id);
    }
  }
}
function scrollToMessage(id?: string) {
  nextTick(() => {
    const list = messageList.value;
    if (!list) return;
    const event = id ? props.snapshot?.events.find(row => row.id === id) : null;
    const selected = event?.messageId && [...list.children].find(child =>
      child.getAttribute('data-message') === event.messageId || child.getAttribute('data-earlier') === event.messageId);
    if (selected) selected.scrollIntoView({ block: 'nearest' });
    else list.scrollTop = list.scrollHeight;
    if (focusAfterDiscussion) {
      focusAfterDiscussion = false;
      if (!document.hidden && document.hasFocus()) editor.value?.focus();
    }
    markVisible();
  });
}
watch(() => props.selectedId, id => {
  if (chat.value) scrollToMessage(id);
  openDetail(id);
});
watch([topicId, chat], () => {
  if (chat.value) scrollToMessage(props.selectedId);
  else nextTick(markVisible);
});
watch([() => props.snapshot?.messages.at(-1)?.id, () => reply.value?.text], () => {
  const list = messageList.value;
  if (list && list.scrollHeight - list.scrollTop - list.clientHeight < 50) scrollToMessage();
});
watch(() => props.unread, () => {
  for (const id of readSent) if (!unread.value.has(id)) readSent.delete(id);
  nextTick(markVisible);
});
watch(() => props.failure, value => { if (value) readSent.clear(); });
onMounted(() => {
  watch(activeOuting, (active, _, cleanup) => {
    if (!active) return;
    now.value = Date.now();
    const timer = setInterval(() => { if (!document.hidden) now.value = Date.now(); }, 1000);
    cleanup(() => clearInterval(timer));
  }, { immediate: true });
  if (chat.value) scrollToMessage(props.selectedId);
  else markVisible();
  document.addEventListener('visibilitychange', markVisible);
  window.addEventListener('focus', markVisible);
  window.addEventListener('resize', markVisible);
});
onUnmounted(() => {
  document.removeEventListener('visibilitychange', markVisible);
  window.removeEventListener('focus', markVisible);
  window.removeEventListener('resize', markVisible);
});
</script>

<template>
  <section class="smart-panel" :data-frosted="draftFrosted ? 'true' : 'false'" :style="panelStyle"
    aria-label="智能陪伴小窗" @keydown.esc.stop="!$event.isComposing && (appearanceOpen ? (appearanceOpen = false) : closePanel())">
    <header>
      <div class="handle" title="拖动窗口" @mousedown.left.prevent="emit('drag')">
        <Sparkles class="spark" :size="18" />
        <strong>{{ snapshot?.name || '智能陪伴' }}</strong><GripHorizontal :size="15" />
      </div>
      <button type="button" title="通透与磨砂设置" aria-label="通透与磨砂设置" :aria-pressed="appearanceOpen" @click="appearanceOpen = !appearanceOpen">
        <SlidersHorizontal :size="15" />
      </button>
      <button type="button" title="打开主界面" aria-label="打开主界面" @click="emit('openMain')"><ArrowUpRight :size="16" /></button>
      <button type="button" :title="pinned ? '取消固定' : '固定位置'" aria-label="固定位置" :aria-pressed="pinned" @click="emit('pin', !pinned)">
        <PinOff v-if="pinned" :size="15" /><Pin v-else :size="15" />
      </button>
      <button type="button" title="收起小窗" aria-label="收起小窗" @click="closePanel"><X :size="17" /></button>
    </header>

    <div v-if="appearanceOpen" class="appearance-bar" role="region" aria-label="小窗通透与磨砂">
      <div class="appearance-row">
        <label class="frost-toggle">
          <span>磨砂玻璃</span>
          <input type="checkbox" class="switch mini-switch" aria-label="小窗磨砂玻璃" :checked="draftFrosted" @change="togglePanelFrosted" />
        </label>
        <div class="appearance-slider-row">
          <span class="slider-title">不透明度</span>
          <input
            type="range"
            class="panel-opacity-range"
            aria-label="聊天栏不透明度"
            :min="CHAT_OPACITY_MIN"
            :max="CHAT_OPACITY_MAX"
            step="1"
            :value="draftOpacity"
            :style="{ '--slider-pct': sliderPct + '%' }"
            @input="onPanelOpacityInput"
            @change="onPanelOpacityCommit"
          />
          <span class="slider-val">{{ draftOpacity }}%</span>
        </div>
      </div>
    </div>

    <div v-if="failure" class="error" role="alert">{{ failure }}</div>
    <div v-if="!snapshot" class="empty" role="status">{{ failure ? '请在主界面检查伙伴状态' : '正在连接伙伴…' }}</div>
    <template v-else>
      <nav aria-label="小窗页面">
        <button type="button" :aria-pressed="chat" @click="changeView('chat')">
          <MessageCircle :size="15" />对话<span v-if="chatUnread.length" class="count">{{ chatUnread.length }}</span>
        </button>
        <button type="button" :aria-pressed="!chat" @click="changeView('feed')">
          <Compass :size="15" />见闻<span v-if="feedUnread" class="count">{{ feedUnread }}</span>
        </button>
        <div v-if="chat && snapshot.topics.length" class="topic-wrap" :title="topicTitle">
          <LumenSelect
            compact
            size="sm"
            align="right"
            aria-label="当前话题"
            :model-value="topicId"
            :options="topicOptions"
            :disabled="busy"
            @update:model-value="emit('topic', $event)"
          />
        </div>
      </nav>
      <template v-if="chat">
        <div ref="messageList" class="scroll messages" role="log" aria-label="对话记录" @scroll.passive="markVisible">
          <div v-if="!snapshot.messages.length && !earlierUnread.length && !reply" class="empty">
            <MessagesSquare :size="28" />{{ topicId ? '今天想聊点什么？' : '请先在主界面创建话题' }}
          </div>
          <article v-for="item in earlierUnread" :key="item.id" :data-earlier="item.messageId">
            <b>早前的{{ item.kind === 'proactive' ? '搭话' : '回答' }}</b>
            <p>{{ item.text }}</p>
            <button type="button" @click="mark(item.id)">标为已读</button>
          </article>
          <article v-for="msg in snapshot.messages" :key="msg.id" :data-message="msg.id"
            :class="{ mine: msg.role === 'user', 'with-media': msg.media }">
            <b v-if="msg.role === 'assistant'">{{ msg.kind === 'proactive' ? '主动' : '回答' }}</b>
            <p>{{ msg.text }}</p>
            <SmartMediaCard v-if="msg.media" :key="msg.media.episodeId" :media="msg.media"
              :session="mediaSession" :visible="!!visible" chat />
          </article>
          <article v-if="streaming" role="status">
            <b>{{ reply?.status === 'cancelling' ? '正在停止…' : reply?.text ? '回答中…' : '正在思考…' }}</b>
            <p v-if="reply?.text">{{ reply.text }}</p>
          </article>
          <div v-else-if="reply?.status === 'failed'" class="error" role="alert">{{ reply.error || '回答失败，请稍后重试。' }}</div>
        </div>
        <div class="composer">
          <div
            class="composer-resizer"
            title="上下拖动调整输入框高度"
            aria-hidden="true"
            @pointerdown.stop="startComposerResize"
            @pointermove="moveComposerResize"
            @pointerup="endComposerResize"
            @pointercancel="endComposerResize"
            @lostpointercapture="endComposerResize"
          ><span></span></div>
          <div v-if="draft.reference" class="reference">
            <span>{{ draft.reference.title }}</span>
            <button type="button" title="移除见闻" aria-label="移除见闻" @click="draft.reference = undefined"><X :size="13" /></button>
          </div>
          <textarea ref="editor" v-model="draft.text" rows="2" maxlength="4000" :disabled="!topicId"
            :style="{ height: composerHeight + 'px' }"
            aria-label="消息内容" placeholder="输入消息…" @keydown="keydown" />
          <div class="send-row">
            <small>Enter 发送 · Shift + Enter 换行</small>
            <button type="button" class="action" :disabled="!canSend" @click="send"><Send :size="14" />发送</button>
          </div>
        </div>
      </template>

      <div v-else ref="feedList" class="scroll feed" aria-label="伙伴见闻">
        <template v-if="detail">
          <button class="back" type="button" @click="openDetail('')"><ArrowLeft :size="14" />全部见闻</button>
          <article class="detail">
            <small>
              <span v-if="activeOuting" class="live">进行中 · {{ elapsed }}</span>
              {{ sourceName(detail.source) }} {{ timestamp(detail.at) }}
            </small>
            <h3>{{ detail.title }}</h3>
            <SmartMediaCard v-if="detail.media" :key="detail.media.episodeId" :media="detail.media"
              :session="mediaSession" :visible="!!visible" />
            <b v-if="detail.stage && !detail.text.startsWith(detail.stage)">{{ detail.stage }}</b>
            <p>{{ detail.text }}</p>
          </article>
          <div class="tools">
            <button v-if="canDiscuss && topicId" type="button" class="action" @click="discuss(detail)">
              <MessageCircle :size="14" />围绕它聊
            </button>
            <button v-if="detail.url" type="button" class="secondary" :disabled="busy" @click="emit('source', detail.url)">
              <ExternalLink :size="14" />打开原文
            </button>
            <button v-if="detail.kind === 'error' || detail.kind === 'draft'" type="button" class="secondary" @click="emit('openMain')">
              <ArrowUpRight :size="14" />去主界面处理
            </button>
          </div>
        </template>
        <div v-else-if="!feed.length" class="empty"><Compass :size="28" />还没有新见闻</div>
        <template v-else>
          <div v-for="item in feed" :key="item.id" class="feed-row">
            <SmartMediaCard v-if="item.media" :key="item.media.episodeId" :media="item.media"
              :session="mediaSession" :visible="!!visible" compact />
            <button class="open-detail" type="button" @click="openDetail(item.id)">
              <span class="summary">
                <small>
                  <span v-if="item.id === snapshot.live?.id" class="live">进行中</span>
                  <span v-if="unread.has(item.id)" class="live">未读</span>
                  {{ sourceName(item.source) }} {{ timestamp(item.at) }}
                </small>
                <strong>{{ item.title }}</strong>
                <span class="excerpt">{{ item.stage || item.text }}</span>
              </span>
              <ChevronRight :size="15" />
            </button>
          </div>
        </template>
      </div>
    </template>
    <!-- Frameless 8-way native window resize handles -->
    <div class="resize-edge is-n" aria-hidden="true" @mousedown.left.prevent="emit('resize', 'n')"></div>
    <div class="resize-edge is-s" aria-hidden="true" @mousedown.left.prevent="emit('resize', 's')"></div>
    <div class="resize-edge is-e" aria-hidden="true" @mousedown.left.prevent="emit('resize', 'e')"></div>
    <div class="resize-edge is-w" aria-hidden="true" @mousedown.left.prevent="emit('resize', 'w')"></div>
    <div class="resize-corner is-nw" aria-hidden="true" @mousedown.left.prevent="emit('resize', 'nw')"></div>
    <div class="resize-corner is-ne" aria-hidden="true" @mousedown.left.prevent="emit('resize', 'ne')"></div>
    <div class="resize-corner is-sw" aria-hidden="true" @mousedown.left.prevent="emit('resize', 'sw')"></div>
    <div class="resize-corner is-se" title="拖动调整大小" aria-hidden="true" @mousedown.left.prevent="emit('resize', 'se')"></div>
  </section>
</template>

<style scoped>
.smart-panel {
  position: relative;
  display: flex; flex-direction: column; width: 100%; height: 100%; min-height: 0;
  overflow: hidden; border-radius: 15px; border: 1px solid var(--control-border);
  background:
    radial-gradient(ellipse at 14% 8%, color-mix(in srgb, var(--accent) calc(var(--panel-bg-pct, 100%) * 0.14), transparent), transparent 55%),
    color-mix(in srgb, var(--bg) var(--panel-bg-pct, 100%), transparent);
  color: var(--text); font-size: 13px; line-height: 1.6;
  transition: background .18s ease, border-radius .15s ease, box-shadow .18s ease;
}
.smart-panel[data-frosted='true'] {
  /* Align seamlessly with Windows 11 DWMWCP_ROUND corners so native Acrylic never bleeds past corners */
  border-radius: 9px;
  border-color: color-mix(in srgb, var(--accent) 34%, var(--control-border));
  box-shadow: inset 0 1px 0 color-mix(in srgb, #ffffff 28%, transparent);
  backdrop-filter: saturate(150%);
}
.appearance-bar {
  flex: none; display: flex; flex-direction: column; gap: 6px;
  margin: 6px 12px 2px; padding: 8px 11px; border-radius: 11px;
  border: 1px solid color-mix(in srgb, var(--accent) 28%, var(--border));
  background: color-mix(in srgb, var(--surface) var(--panel-composer-pct, 92%), transparent);
  backdrop-filter: blur(14px) saturate(150%);
}
.appearance-row, .appearance-slider-row, .frost-toggle {
  display: flex; align-items: center; gap: 8px;
}
.appearance-row { justify-content: space-between; flex-wrap: wrap; gap: 8px 12px; }
.frost-toggle { flex: none; font-size: 12px; font-weight: 550; color: var(--text); cursor: pointer; gap: 6px; }
.mini-switch { transform: scale(0.84); transform-origin: left center; margin: 0; }
.appearance-slider-row { flex: 1 1 150px; min-width: 0; font-size: 11.5px; color: var(--muted); }
.slider-title { flex: none; }
.slider-val { flex: none; min-width: 34px; text-align: right; font-variant-numeric: tabular-nums; color: var(--accent); font-weight: 620; }
.panel-opacity-range {
  -webkit-appearance: none; appearance: none; flex: 1; min-width: 60px; height: 5px; border-radius: 999px; cursor: pointer; outline: none;
  background: linear-gradient(90deg, var(--accent) 0%, var(--accent) var(--slider-pct, 100%), var(--border) var(--slider-pct, 100%), var(--border) 100%);
}
.panel-opacity-range::-webkit-slider-thumb {
  -webkit-appearance: none; appearance: none; width: 14px; height: 14px; border-radius: 50%;
  background: #ffffff; border: 2px solid var(--accent); box-shadow: 0 2px 6px var(--accent-glow);
}
.resize-edge, .resize-corner { position: absolute; z-index: 20; user-select: none; }
.resize-edge.is-n, .resize-edge.is-s { left: 16px; right: 16px; height: 8px; cursor: ns-resize; }
.resize-edge.is-n { top: 0; }
.resize-edge.is-s { bottom: 0; right: 22px; }
.resize-edge.is-w, .resize-edge.is-e { top: 16px; bottom: 16px; width: 8px; cursor: ew-resize; }
.resize-edge.is-w { left: 0; }
.resize-edge.is-e { right: 0; bottom: 22px; }
.resize-corner { width: 16px; height: 16px; }
.resize-corner.is-nw { top: 0; left: 0; cursor: nwse-resize; }
.resize-corner.is-ne { top: 0; right: 0; cursor: nesw-resize; }
.resize-corner.is-sw { bottom: 0; left: 0; cursor: nesw-resize; }
.resize-corner.is-se { bottom: 0; right: 0; width: 22px; height: 22px; cursor: nwse-resize; color: var(--muted); }
.resize-corner.is-se::after {
  content: "";
  position: absolute; right: 5px; bottom: 5px; width: 12px; height: 12px;
  background: linear-gradient(135deg, transparent 44%, currentColor 45% 53%, transparent 54% 65%, currentColor 66% 74%, transparent 75%);
}
.resize-corner.is-se:hover { color: var(--accent); }
header, .handle, nav, button, .reference, .send-row, .tools, small { display: flex; align-items: center; gap: 6px; }
header { user-select: none; flex: none; gap: 2px; padding: 10px 12px 0 16px; }
.handle { flex: 1; min-width: 0; padding: 5px 12px 5px 0; font-size: 15px; gap: 9px; cursor: move; }
.handle > svg { color: var(--muted); flex: none; }
.handle > .spark { color: var(--accent-hover); }
.handle strong, .reference span, .summary strong { text-overflow: ellipsis; overflow: hidden; white-space: nowrap; }
button { border: 0; border-radius: 8px; padding: 6px; color: var(--muted); background: transparent; justify-content: center; }
button:hover:not(:disabled), header button[aria-pressed=true] { color: var(--accent-hover); background: var(--accent-soft); }
header button { width: 30px; height: 30px; }
header button:last-child:hover { background: var(--error-bg); color: var(--error-text); }
nav { flex: none; padding: 0 14px; border-bottom: 1px solid var(--border); gap: 14px; }
nav button { position: relative; flex: none; padding: 9px 3px 10px; }
nav button[aria-pressed=true] { color: var(--accent-hover); font-weight: 650; }
nav button:hover:not(:disabled) { background: transparent; }
nav button[aria-pressed=true]::after {
  content: ""; position: absolute; inset: auto 0 -1px; height: 2px; border-radius: 2px;
  background: var(--accent-gradient); box-shadow: 0 0 6px var(--accent-glow);
}
.count, .live, b { color: var(--accent-hover); font-size: 11px; line-height: 1.4; font-weight: 650; }
.count, .live { background: var(--accent-soft); border-radius: 10px; padding: 2px 6px; }
.topic-wrap { margin-left: auto; min-width: 0; max-width: 48%; display: flex; align-items: center; }
.scroll {
  min-height: 0; flex: 1; overflow-y: auto; overflow-x: hidden; overscroll-behavior: contain;
  /* Keep the scrollbar inside the resize strip. */
  margin-right: 8px;
  padding: 12px 2px 12px 14px;
  scrollbar-gutter: stable;
}
.scroll::-webkit-scrollbar { width: 6px; }
.scroll::-webkit-scrollbar-button { display: none; width: 0; height: 0; }
.scroll::-webkit-scrollbar-track { background: transparent; }
.scroll::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--control-border) 68%, transparent);
  border: 1px solid transparent;
  background-clip: content-box;
}
.scroll::-webkit-scrollbar-thumb:hover {
  background: color-mix(in srgb, var(--accent) 62%, transparent);
  background-clip: content-box;
}
.messages { display: flex; flex-direction: column; gap: 12px; align-items: stretch; }
article { flex: none; overflow-wrap: anywhere; box-sizing: border-box; }
.messages article {
  width: 100%; max-width: 100%; padding: 10px 13px; border-radius: 6px 14px 14px 14px;
  background: color-mix(in srgb, var(--surface) var(--panel-card-pct, 92%), transparent);
  border: 1px solid color-mix(in srgb, var(--border) 72%, transparent);
}
.messages .with-media { width: 100%; }
article p { margin: 4px 0 0; white-space: pre-wrap; line-height: 1.72; }
.messages article.mine {
  width: fit-content; max-width: 90%; align-self: flex-end;
  background: color-mix(in srgb, var(--accent-soft) 92%, color-mix(in srgb, var(--surface) var(--panel-card-pct, 92%), transparent));
  border-color: color-mix(in srgb, var(--accent) 28%, transparent);
  border-radius: 14px 6px 14px 14px;
}
.mine p { margin: 0; }
.composer {
  position: relative; display: flex; flex-direction: column; flex: 0 1 auto; min-height: 0;
  margin: 8px 14px 12px; padding: 4px 10px 8px;
  border: 1px solid var(--control-border); border-radius: 12px; box-sizing: border-box;
  background: color-mix(in srgb, var(--surface) var(--panel-composer-pct, 94%), transparent);
}
.composer:focus-within { border-color: var(--accent); }
.composer > :not(textarea) { flex: none; }
.messages { flex: 1 0 56px; }
.composer-resizer {
  display: flex; justify-content: center; align-items: center; height: 10px; margin: -2px -6px 2px;
  cursor: ns-resize; touch-action: none; user-select: none;
}
.composer-resizer span {
  width: 32px; height: 3px; border-radius: 999px;
  background: color-mix(in srgb, var(--muted) 32%, transparent);
  transition: background-color .15s ease, width .15s ease;
}
.composer-resizer:hover span { width: 46px; background: var(--accent); }
.reference { padding-left: 7px; border-radius: 6px; background: var(--accent-soft); color: var(--accent-hover); font-size: 12px; }
.reference button { margin-left: auto; padding: 4px; }
.smart-panel .composer textarea {
  display: block; margin: 0; padding: 3px 2px; width: 100%; color: var(--text); border: 0;
  flex: 0 1 auto; min-height: 27px; resize: none; font: inherit; line-height: 21px; letter-spacing: normal; outline: none;
  background: transparent !important;
}
.composer textarea::placeholder { font: inherit; opacity: 1; }
textarea::placeholder, small, .excerpt { color: var(--muted); }
small { font-size: 11px; line-height: 1.5; }
.send-row { justify-content: space-between; }
.action, .secondary { padding: 6px 12px; font-size: 12px; }
.secondary { background: var(--surface); }
button.action { background: var(--accent-gradient); color: var(--on-accent); font-weight: 650; }
button.action:hover:not(:disabled) { color: var(--on-accent); background: var(--accent-gradient); box-shadow: 0 3px 12px var(--accent-glow); }
.error { padding: 8px 12px; background: var(--error-bg); color: var(--error-text); border-radius: 9px; overflow: auto; max-height: 86px; font-size: 12px; overflow-wrap: anywhere; }
.smart-panel > .error { margin: 6px 12px; }
.empty { display: flex; flex-direction: column; gap: 12px; align-items: center; justify-content: center; color: var(--muted); flex: 1; width: 100%; }
.feed .empty { height: 100%; }
.feed-row { display: flex; align-items: center; gap: 6px; width: 100%; padding: 7px 0; }
.feed-row + .feed-row { border-top: 1px solid var(--border); }
.feed-row:has(.playing) { flex-direction: column; }
.open-detail { flex: 1; width: 100%; min-width: 0; text-align: left; color: var(--text); }
.open-detail .summary strong { white-space: normal; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow-wrap: anywhere; }
.summary { display: grid; gap: 5px; min-width: 0; flex: 1; }
.excerpt { font-size: 12px; overflow-wrap: anywhere; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
.detail { padding: 8px; }
.detail h3 { font-size: 15px; margin: 8px 0; }
.back { margin-bottom: 6px; }
.tools { flex-wrap: wrap; margin-top: 12px; }
@media (max-height: 406px) {
  header { padding-top: 8px; }
  nav button { padding-block: 5px; }
  .composer { padding: 4px 8px; }
  .appearance-bar { position: absolute; z-index: 5; top: 38px; left: 0; right: 0; background: var(--surface); }
  .smart-panel > .error { max-height: 36px; padding-block: 3px; }
  .messages { flex-basis: 46px; padding-block: 4px; }
  .smart-panel:has(> .error) .messages { flex-basis: 20px; }
}
@media (max-width: 320px) {
  nav { padding: 0 10px; gap: 8px; }
  nav button { gap: 3px; }
  .send-row small { font-size: 10px; }
}
</style>
