<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import {
  ArrowLeft, ArrowUpRight, ChevronDown, ChevronRight, Compass, ExternalLink, GripHorizontal,
  MessageCircle, MessagesSquare, Pin, PinOff, Send, Sparkles, X,
} from '@lucide/vue';
import { isChat } from './feedback';
import type { RequestMedia, SmartEvent, SmartSend, SmartSnapshot, SmartView } from './smart';
import { createPanelMedia } from './panel-media';
import SmartMediaCard from './SmartMediaCard.vue';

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
}>();
const emit = defineEmits<{
  view: [view: SmartView];
  topic: [topicId: string];
  read: [id: string];
  send: [payload: SmartSend];
  source: [url: string];
  pin: [enabled: boolean];
  drag: [];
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
watch(() => props.visible, visible => { if (!visible) mediaSession.clear(); });
const topicId = computed(() => props.snapshot?.topicId || '');
const topicTitle = computed(() => props.snapshot?.topics.find(topic => topic.id === topicId.value)?.title || '未命名话题');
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
  if (document.hidden || !document.hasFocus()) return;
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
});
onUnmounted(() => {
  document.removeEventListener('visibilitychange', markVisible);
  window.removeEventListener('focus', markVisible);
});
</script>

<template>
  <section class="smart-panel" aria-label="智能陪伴小窗" @keydown.esc.stop="!$event.isComposing && closePanel()">
    <header>
      <div class="handle" title="拖动窗口" @mousedown.left.prevent="emit('drag')">
        <Sparkles class="spark" :size="18" />
        <strong>{{ snapshot?.name || '智能陪伴' }}</strong><GripHorizontal :size="15" />
      </div>
      <button type="button" title="打开主界面" aria-label="打开主界面" @click="emit('openMain')"><ArrowUpRight :size="16" /></button>
      <button type="button" :title="pinned ? '取消固定' : '固定位置'" aria-label="固定位置" :aria-pressed="pinned" @click="emit('pin', !pinned)">
        <PinOff v-if="pinned" :size="15" /><Pin v-else :size="15" />
      </button>
      <button type="button" title="收起小窗" aria-label="收起小窗" @click="closePanel"><X :size="17" /></button>
    </header>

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
        <label v-if="chat && snapshot.topics.length" class="topic" :title="topicTitle">
          <span aria-hidden="true">{{ topicTitle }}</span>
          <select :value="topicId" aria-label="当前话题" :disabled="busy"
            @change="emit('topic', ($event.target as HTMLSelectElement).value)">
            <option v-for="topic in snapshot.topics" :key="topic.id" :value="topic.id">
              {{ unreadTopics.has(topic.id) ? '● ' : '' }}{{ topic.title || '未命名话题' }}
            </option>
          </select>
          <ChevronDown :size="13" />
        </label>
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
          <div v-if="draft.reference" class="reference">
            <span>{{ draft.reference.title }}</span>
            <button type="button" title="移除见闻" aria-label="移除见闻" @click="draft.reference = undefined"><X :size="13" /></button>
          </div>
          <textarea ref="editor" v-model="draft.text" rows="2" maxlength="4000" :disabled="!topicId"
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
  </section>
</template>

<style scoped>
.smart-panel {
  display: flex; flex-direction: column; width: 100%; height: 100%; min-height: 0;
  overflow: hidden; border-radius: 15px; border: 1px solid var(--control-border);
  background: var(--bg-ambient); color: var(--text); font-size: 13px; line-height: 1.6;
}
header, .handle, nav, button, .reference, .send-row, .tools, small { display: flex; align-items: center; gap: 6px; }
header { user-select: none; flex: none; gap: 2px; padding: 8px 10px 0 16px; }
.handle { flex: 1; min-width: 0; padding: 5px 12px 5px 0; font-size: 15px; gap: 9px; cursor: move; }
.handle > svg { color: var(--muted); flex: none; }
.handle > .spark { color: var(--accent-hover); }
.handle strong, .reference span, .summary strong { text-overflow: ellipsis; overflow: hidden; white-space: nowrap; }
button { border: 0; border-radius: 8px; padding: 6px; color: var(--muted); background: transparent; justify-content: center; }
button:hover:not(:disabled), header button[aria-pressed=true], .topic:hover { color: var(--accent-hover); background: var(--accent-soft); }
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
.topic {
  position: relative; display: flex; align-items: center; gap: 5px; margin-left: auto;
  min-width: 0; max-width: 44%; padding: 4px 8px; border-radius: 8px; color: var(--text);
  font: inherit; line-height: 20px; background: var(--surface-soft); border: 1px solid var(--border);
}
.topic span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.topic svg { flex: none; color: var(--muted); }
.topic:focus-within { outline: 2px solid var(--focus); outline-offset: 1px; }
.topic select { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; font: inherit; }
option { color: var(--text); background: var(--bg); }
.scroll {
  min-height: 0; flex: 1; overflow: auto; overscroll-behavior: contain; padding: 12px 14px;
  scrollbar-width: thin; scrollbar-color: var(--control-border) transparent;
}
.messages { display: flex; flex-direction: column; gap: 12px; align-items: flex-start; }
article { flex: none; overflow-wrap: anywhere; }
.messages article { width: fit-content; max-width: 91%; padding: 9px 12px; border-radius: 4px 14px 14px; background: var(--surface); }
.messages .with-media { width: 91%; }
article p { margin: 4px 0 0; white-space: pre-wrap; line-height: 1.72; }
.messages article.mine { align-self: flex-end; background: var(--accent-soft); border-radius: 14px 4px 14px 14px; }
.mine p { margin: 0; }
.composer { flex: none; margin: 0 12px 12px; padding: 8px 10px; border: 1px solid var(--control-border); border-radius: 12px; background: var(--surface); }
.composer:focus-within { border-color: var(--accent); background: var(--surface); }
.reference { padding-left: 7px; border-radius: 6px; background: var(--accent-soft); color: var(--accent-hover); font-size: 12px; }
.reference button { margin-left: auto; padding: 4px; }
.smart-panel .composer textarea {
  display: block; margin: 0; padding: 3px 2px; width: 100%; color: var(--text); border: 0;
  resize: none; font: inherit; line-height: 21px; letter-spacing: normal; outline: none;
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
  header { padding-top: 3px; }
  nav button { padding-block: 5px; }
  textarea { height: 35px; }
  .composer { padding: 4px 8px; }
}
@media (max-width: 320px) {
  nav { padding: 0 10px; gap: 8px; }
  nav button { gap: 3px; }
  .send-row small { font-size: 10px; }
}
</style>
