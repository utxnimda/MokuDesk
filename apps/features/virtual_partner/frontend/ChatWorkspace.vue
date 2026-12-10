<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ArrowUp, BookmarkCheck, BookmarkPlus, Check, ChevronDown, ChevronUp, Columns2, Copy, LayoutGrid, List, MessageCircle, PanelRight, Plus, RefreshCw, Sparkles, Square, X } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import PartnerAvatar from './PartnerAvatar.vue';
import PartnerReply from './PartnerReply.vue';
import BilibiliBooklet from './BilibiliBooklet.vue';
import {
  resolveSourceBadge,
  type AcfunAccountState,
  type ActiveReplyState,
  type BehaviorsState,
  type BilibiliAccountState,
  type ChatMessage,
  type Connection,
  type Episode,
  type LiveBehaviorProgress,
  type PartnerIdentity,
  type Topic,
} from './types';

const props = defineProps<{
  host: LimitedHost;
  identity: PartnerIdentity;
  fallbackAvatar: string;
  topics: Topic[];
  currentTopicId: string;
  messages: ChatMessage[];
  hasOlder: boolean;
  activeReply: ActiveReplyState | null;
  liveBehavior?: LiveBehaviorProgress | null;
  connection: Connection;
  bilibiliAccount?: BilibiliAccountState | null;
  acfunAccount?: AcfunAccountState | null;
  behaviors: BehaviorsState;
  sidePanelOpen: boolean;
  showIdentity?: boolean;
  hideSideToggle?: boolean;
  focusEpisode: Episode | null;
  loadingEarlier: boolean;
  error: string;
}>();

const emit = defineEmits<{
  send: [text: string];
  cancel: [];
  switchTopic: [topicId: string];
  createTopic: [title: string];
  loadEarlier: [];
  dismissProactive: [messageId: string];
  episodeUpdated: [Episode];
  discussEpisode: [Episode];
  clearFocusEpisode: [];
  openMemory: [];
  openSettings: [tab?: 'all' | 'profile' | 'bilibili' | 'acfun'];
  connectionUpdated: [Connection];
  acfunAccountUpdated: [AcfunAccountState];
  toggleSidePanel: [];
  avatarError: [string];
}>();

const SPLIT_FEED_KEY = 'opendesk.virtual-partner.splitFeed';
const FEED_WIDTH_KEY = 'opendesk.virtual-partner.feedWidth';
const FEED_VIEW_KEY = 'opendesk.virtual-partner.feedView';
function readSplitFeed(): boolean {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem(SPLIT_FEED_KEY) === '1';
  } catch {
    return false;
  }
}
function readFeedView(): 'grid' | 'row' {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem(FEED_VIEW_KEY) === 'row' ? 'row' : 'grid';
  } catch {
    return 'grid';
  }
}
function readFeedWidth(): number {
  try {
    const n = Number(typeof localStorage !== 'undefined' ? localStorage.getItem(FEED_WIDTH_KEY) : 0);
    return Number.isFinite(n) && n >= 240 && n <= 900 ? Math.round(n) : 380;
  } catch {
    return 380;
  }
}

const draft = ref('');
const newTopicOpen = ref(false);
const newTopicTitle = ref('');
const transcript = ref<HTMLElement>();
const feedScrollEl = ref<HTMLElement>();
const chatBodyEl = ref<HTMLElement>();
const inputEl = ref<HTMLTextAreaElement>();
const modelsLoading = ref(false);
const modelError = ref('');
const customModelOpen = ref(false);
const customModelDraft = ref('');
const expandedCardId = ref<string | null>(null);
const splitFeed = ref<boolean>(readSplitFeed());
const feedView = ref<'grid' | 'row'>(readFeedView());
const feedWidth = ref<number>(readFeedWidth());
const draggingFeed = ref(false);
const feedFilter = ref<'all' | 'content' | 'inbox' | 'other'>('all');
const copiedMsgId = ref('');

async function copyMessageText(msg: ChatMessage) {
  if (!msg.text) return;
  try {
    await navigator.clipboard.writeText(msg.text);
    copiedMsgId.value = msg.id;
    setTimeout(() => { if (copiedMsgId.value === msg.id) copiedMsgId.value = ''; }, 1600);
  } catch {
    // Ignore clipboard failure
  }
}

function setFeedView(mode: 'grid' | 'row') {
  feedView.value = mode;
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(FEED_VIEW_KEY, mode);
  } catch {
    // Ignore
  }
}
let nearBottom = true;
let dragStartX = 0;
let dragStartWidth = 380;

function onFeedResizeMove(event: PointerEvent) {
  if (!draggingFeed.value) return;
  const hostWidth = chatBodyEl.value?.clientWidth || 960;
  const maxWidth = Math.max(300, Math.floor(hostWidth * 0.72));
  const next = Math.min(maxWidth, Math.max(240, Math.round(dragStartWidth + (dragStartX - event.clientX))));
  feedWidth.value = next;
}

function stopFeedResize() {
  if (!draggingFeed.value) return;
  draggingFeed.value = false;
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onFeedResizeMove);
    window.removeEventListener('pointerup', stopFeedResize);
    window.removeEventListener('pointercancel', stopFeedResize);
  }
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(FEED_WIDTH_KEY, String(feedWidth.value));
  } catch {
    // Ignore storage errors
  }
}

function startFeedResize(event: PointerEvent) {
  draggingFeed.value = true;
  dragStartX = event.clientX;
  dragStartWidth = feedWidth.value;
  if (typeof window !== 'undefined') {
    window.addEventListener('pointermove', onFeedResizeMove);
    window.addEventListener('pointerup', stopFeedResize);
    window.addEventListener('pointercancel', stopFeedResize);
  }
}

function resetFeedWidth() {
  feedWidth.value = 380;
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(FEED_WIDTH_KEY, '380');
  } catch {
    // Ignore
  }
}

onBeforeUnmount(stopFeedResize);

function toggleSplitFeed() {
  splitFeed.value = !splitFeed.value;
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(SPLIT_FEED_KEY, splitFeed.value ? '1' : '0');
  } catch {
    // Ignore storage errors
  }
}

function toggleCard(messageId: string) {
  expandedCardId.value = expandedCardId.value === messageId ? null : messageId;
}

const directMessages = computed(() => props.messages.filter(m => m.kind !== 'proactive'));
const proactiveMessages = computed(() => props.messages.filter(m => m.kind === 'proactive'));
const visibleChatMessages = computed(() => (splitFeed.value ? directMessages.value : props.messages));
const filteredProactiveMessages = computed(() => {
  const list = proactiveMessages.value;
  if (feedFilter.value === 'all') return list;
  return list.filter(m => {
    const ctype = m.episode?.meta?.contentType;
    if (feedFilter.value === 'inbox') return ctype === 'inbox';
    if (feedFilter.value === 'content') return (m.episode?.kind === 'bilibili' || m.episode?.kind === 'acfun' || m.episode?.kind === 'followup') && ctype !== 'inbox';
    return m.episode?.kind !== 'bilibili' && m.episode?.kind !== 'acfun' && m.episode?.kind !== 'followup';
  });
});

let feedNearBottom = true;
function onFeedScroll() {
  const el = feedScrollEl.value;
  if (el) feedNearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 72;
}
function scrollFeedToBottom() {
  void nextTick(() => {
    if (feedScrollEl.value) feedScrollEl.value.scrollTop = feedScrollEl.value.scrollHeight;
  });
}

watch(
  () => [splitFeed.value, feedFilter.value, filteredProactiveMessages.value.at(-1)?.id, props.liveBehavior?.runId] as const,
  async (now, before) => {
    if (!now[0]) return;
    const justOpenedOrFiltered = !before?.[0] || now[1] !== before?.[1];
    await nextTick();
    if ((justOpenedOrFiltered || feedNearBottom) && feedScrollEl.value) {
      feedScrollEl.value.scrollTop = feedScrollEl.value.scrollHeight;
    }
  },
);

onMounted(() => {
  if (splitFeed.value) scrollFeedToBottom();
  void nextTick(() => {
    if (transcript.value) transcript.value.scrollTop = transcript.value.scrollHeight;
  });
});

function isBookletMessage(msg: ChatMessage): boolean {
  return Boolean(msg.kind === 'proactive' && msg.episode && (msg.episode.kind === 'bilibili' || msg.episode.kind === 'acfun' || msg.episode.kind === 'followup'));
}

function proactiveSummary(msg: ChatMessage): string {
  const firstLine = (msg.text || '').split(/\r?\n/).find(l => l.trim()) || '伙伴主动动态';
  return firstLine.length > 64 ? firstLine.slice(0, 64) + '…' : firstLine;
}

const msgShortFmt = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
const msgMdFmt = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const msgFullFmt = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });

function formatMsgTime(ms?: number | null): string {
  if (!ms) return '';
  const d = new Date(ms);
  const now = new Date();
  if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) {
    return msgShortFmt.format(d);
  }
  return msgMdFmt.format(d);
}

function formatMsgTimeFull(ms?: number | null): string {
  return ms ? msgFullFmt.format(new Date(ms)) : '';
}

const streaming = computed(() => Boolean(props.activeReply && ['running', 'cancelling'].includes(props.activeReply.status)));
const liveElapsedText = computed(() => {
  const sec = Math.max(1, Math.floor((props.liveBehavior?.elapsedMs ?? 0) / 1000));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
});
const connectionReady = computed(() => props.connection.ready ?? props.connection.hasKey);
const sharedApiMode = computed(() => props.connection.source === 'shared' && props.connection.sharedProvider === 'api' && Boolean(props.connection.sharedConfigured));
const sharedModelOptions = computed(() => {
  const list = props.connection.sharedModels ?? [];
  return props.connection.model && !list.includes(props.connection.model) ? [props.connection.model, ...list] : list;
});

async function fetchSharedModels() {
  if (!sharedApiMode.value || modelsLoading.value) return;
  modelsLoading.value = true;
  modelError.value = '';
  try {
    const res = await props.host.callWorker<{ models: string[]; connection: Connection }>('partner.connection.shared.models', {});
    emit('connectionUpdated', res.connection);
  } catch (cause) {
    modelError.value = errorMessage(cause);
  } finally {
    modelsLoading.value = false;
  }
}

async function selectSharedModel(modelId: string) {
  const clean = modelId.trim();
  if (!clean || streaming.value) return;
  modelError.value = '';
  try {
    const conn = await props.host.callWorker<Connection>('partner.connection.shared.model', { model: clean });
    emit('connectionUpdated', conn);
    customModelOpen.value = false;
    customModelDraft.value = '';
  } catch (cause) {
    modelError.value = errorMessage(cause);
  }
}

function onSharedModelChange(event: Event) {
  const val = (event.target as HTMLSelectElement).value;
  if (val === '__custom__') {
    customModelOpen.value = true;
    customModelDraft.value = props.connection.model;
  } else if (val) {
    void selectSharedModel(val);
  }
}

onMounted(() => {
  if (sharedApiMode.value && !(props.connection.sharedModels?.length)) {
    void fetchSharedModels();
  }
});

watch(sharedApiMode, ready => {
  if (ready && !(props.connection.sharedModels?.length)) {
    void fetchSharedModels();
  }
});
const currentTopicTitle = computed(() => props.topics.find(t => t.id === props.currentTopicId)?.title ?? '当前话题');
const proactiveLabels: Record<string, string> = {
  bilibili: 'B 站外出分享',
  acfun: 'AcFun 外出动态',
  followup: '念头追查动态',
  reflection: '记忆反思日记',
  reply_draft: '来评回复草稿',
  checkin: '伙伴主动搭话',
};

function proactiveBehaviorLabel(msg: ChatMessage): string {
  const ctype = msg.episode?.meta?.contentType;
  const kind = msg.episode?.kind ?? msg.refs?.kind ?? '';
  if (kind === 'acfun' || msg.episode?.meta?.platform === 'acfun') {
    if (ctype === 'moment') return 'AcFun 发帖';
    if (ctype === 'article') return 'AcFun 专栏外出';
    return 'AcFun 外出动态';
  }
  if (ctype === 'inbox') return 'B 站收件箱回复';
  if (ctype === 'article') return 'B 站专栏外出';
  return proactiveLabels[kind] ?? '伙伴行为动态';
}

function messageSourceBadge(msg: ChatMessage) {
  return resolveSourceBadge(msg.episode?.meta?.platform, msg.episode?.kind ?? msg.refs?.kind, msg.episode?.sourceUrl);
}

function submit() {
  const clean = draft.value.trim();
  if (!clean || streaming.value) return;
  nearBottom = true;
  emit('send', clean);
  draft.value = '';
}

function submitNewTopic() {
  const clean = newTopicTitle.value.trim();
  if (!clean) return;
  emit('createTopic', clean);
  newTopicTitle.value = '';
  newTopicOpen.value = false;
}

function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  submit();
}

function fillRemember() {
  draft.value = '记住：';
  void nextTick(() => inputEl.value?.focus());
}

function onScroll() {
  const el = transcript.value;
  if (el) nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 72;
}

function focusInput() {
  void nextTick(() => inputEl.value?.focus());
}

watch(
  () => props.messages[0]?.seq,
  async (nextFirst, prevFirst) => {
    if (!transcript.value || !nextFirst || !prevFirst || nextFirst >= prevFirst) return;
    const el = transcript.value;
    const prevHeight = el.scrollHeight;
    const prevTop = el.scrollTop;
    await nextTick();
    el.scrollTop = prevTop + (el.scrollHeight - prevHeight);
  },
  { flush: 'pre' },
);

watch(
  () => [props.currentTopicId, props.messages.at(-1)?.id, props.activeReply?.text] as const,
  async (now, before) => {
    const switched = now[0] !== before?.[0];
    await nextTick();
    if ((switched || nearBottom) && transcript.value) {
      transcript.value.scrollTop = transcript.value.scrollHeight;
    }
  },
);

defineExpose({ focusInput });
</script>

<template>
  <section class="vp-chat-workspace" aria-label="陪伴对话">
    <header class="vp-topbar">
      <div class="vp-topbar-left">
        <div v-if="showIdentity" class="vp-chat-identity">
          <PartnerAvatar
            class="vp-avatar-sm"
            :name="identity.name"
            :src="identity.avatar"
            :fallback="fallbackAvatar"
            @unavailable="emit('avatarError', $event)"
          />
          <strong class="vp-chat-name">{{ identity.name }}</strong>
          <span class="vp-mood-pill" :title="identity.focus ? '惦记：' + identity.focus : ''">
            <span class="vp-mood-dot" aria-hidden="true"></span>
            {{ identity.mood }} · 精力 {{ identity.energy }}
          </span>
        </div>
        <div class="vp-topic-picker">
          <MessageCircle :size="15" aria-hidden="true" />
          <span>{{ currentTopicTitle }}</span>
          <ChevronDown :size="13" aria-hidden="true" />
          <select
            :value="currentTopicId"
            aria-label="切换话题"
            :disabled="streaming"
            @change="emit('switchTopic', ($event.target as HTMLSelectElement).value)"
          >
            <option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.title }}</option>
          </select>
        </div>
        <button type="button" class="vp-ghost-sm" :disabled="streaming" @click="newTopicOpen = !newTopicOpen">
          <Plus :size="14" />新话题
        </button>
      </div>
      <div class="vp-topbar-right">
        <button
          type="button"
          class="vp-btn-outline vp-btn-xs"
          :class="{ active: splitFeed }"
          :aria-pressed="splitFeed"
          aria-label="切换非直接对话独立栏目"
          title="开启后将逛 B 站、回复、反思等非直接对话放到单独的「伙伴动态」栏目"
          @click="toggleSplitFeed"
        >
          <Columns2 :size="13" aria-hidden="true" />
          <span>动态分栏</span>
          <small v-if="proactiveMessages.length" class="vp-badge-mini">{{ proactiveMessages.length }}</small>
        </button>
        <slot name="topbar-extra" />
        <button
          v-if="!hideSideToggle"
          type="button"
          class="vp-btn-outline vp-split-toggle"
          :class="{ active: sidePanelOpen }"
          :aria-pressed="sidePanelOpen"
          aria-label="自主行为"
          @click="emit('toggleSidePanel')"
        >
          <PanelRight :size="15" aria-hidden="true" />
          <span>心智栏</span>
          <small v-if="behaviors.activeAutoCount" class="vp-badge-mini">{{ behaviors.activeAutoCount }}</small>
        </button>
      </div>
    </header>

    <div v-if="newTopicOpen" class="vp-inline-bar">
      <input
        v-model="newTopicTitle"
        type="text"
        maxlength="64"
        aria-label="新话题名称"
        placeholder="输入新话题名称，例如：周末画稿计划"
        @keydown.enter.prevent="submitNewTopic"
      />
      <button type="button" class="vp-btn-primary vp-btn-sm" :disabled="!newTopicTitle.trim()" @click="submitNewTopic">创建话题</button>
      <button type="button" class="vp-ghost-sm" @click="newTopicOpen = false">取消</button>
    </div>

    <p v-if="error" class="vp-banner-error" role="alert">{{ error }}</p>

    <div v-if="liveBehavior && !splitFeed" class="vp-live-card" role="status" aria-label="伙伴正在执行实时动态">
      <div class="vp-live-head">
        <span class="vp-live-dot" aria-hidden="true"></span>
        <strong>
          {{ identity.name }}正在{{ liveBehavior.behaviorId === 'bilibili_inbox' ? '处理 B 站评论与 @' : liveBehavior.behaviorId === 'acfun_explore' ? '逛 AcFun' : liveBehavior.behaviorId === 'bilibili_explore' ? '逛 B 站' : '执行自主行为' }}…
        </strong>
        <span class="vp-muted vp-ml-auto">已耗时 {{ liveElapsedText }}</span>
      </div>
      <div v-if="liveBehavior.itemTitle" class="vp-live-item">
        <span>{{ liveBehavior.itemKind === 'article' ? '专栏' : liveBehavior.itemKind === 'inbox' ? '消息' : '视频' }}：</span>
        <strong>《{{ liveBehavior.itemTitle }}》</strong>
        <span v-if="liveBehavior.itemAuthor || liveBehavior.durationText" class="vp-muted">
          {{ liveBehavior.itemAuthor }}{{ liveBehavior.durationText ? ' · ' + liveBehavior.durationText : '' }}
        </span>
      </div>
      <div v-if="liveBehavior.stages?.length" class="vp-live-steps">
        <span
          v-for="(st, idx) in liveBehavior.stages"
          :key="st"
          class="vp-live-step"
          :class="{ done: idx < liveBehavior.stageIndex, active: idx === liveBehavior.stageIndex }"
        >{{ idx + 1 }}. {{ st }}</span>
      </div>
      <p class="vp-live-action">{{ liveBehavior.currentAction }}</p>
    </div>

    <div ref="chatBodyEl" class="vp-chat-body" :class="{ 'has-feed-col': splitFeed, 'is-resizing': draggingFeed }">
      <div class="vp-chat-main-col">
        <div ref="transcript" class="vp-stream" aria-label="对话消息流" @scroll="onScroll">
          <div v-if="!visibleChatMessages.length && !streaming" class="vp-empty-chat">
            <PartnerAvatar
              class="vp-avatar-xl"
              :name="identity.name"
              :src="identity.avatar"
              :fallback="fallbackAvatar"
              @unavailable="emit('avatarError', $event)"
            />
            <h2>和 {{ identity.name }} 开始聊聊</h2>
            <p class="vp-muted">
              {{ splitFeed ? '当前已开启「动态分栏」，左侧仅显示直接对话，外出/回复动态都在右侧独立栏目中。' : (connectionReady ? '可以随便聊聊近况，或点右上角「心智栏」让我去 B 站逛逛并带回小册子。' : '先记一件事，或前往「设定与连接」配置模型开始对话。') }}
            </p>
            <div class="vp-empty-actions">
              <button v-if="hasOlder" type="button" class="vp-btn-primary" :disabled="loadingEarlier" @click="emit('loadEarlier')">
                {{ loadingEarlier ? '正在加载更早对话…' : '加载更早的对话记录' }}
              </button>
              <button v-if="!connectionReady" type="button" class="vp-btn-primary" @click="emit('openSettings')">设置模型连接</button>
              <button type="button" class="vp-btn-outline" @click="fillRemember"><BookmarkPlus :size="14" />记住一件事</button>
              <button v-if="!hideSideToggle" type="button" class="vp-btn-outline" @click="emit('toggleSidePanel')"><PanelRight :size="14" />展开心智栏</button>
            </div>
          </div>

          <div v-else class="vp-stream-inner">
            <button
              v-if="hasOlder"
              type="button"
              class="vp-ghost-sm vp-load-older"
              :disabled="loadingEarlier"
              @click="emit('loadEarlier')"
            >
              {{ loadingEarlier ? '读取更早消息…' : '查看更早消息' }}
            </button>

            <article
              v-for="msg in visibleChatMessages"
              :key="msg.id"
              class="vp-msg"
              :class="[msg.role, msg.kind]"
            >
              <!-- Proactive Behavior Turn inside Main Chat Stream (keeps speaker header like a normal partner turn) -->
              <template v-if="msg.kind === 'proactive'">
                <div class="vp-assistant-turn vp-proactive-turn">
                  <div class="vp-assistant-head">
                    <PartnerAvatar
                      class="vp-avatar-xs"
                      :name="identity.name"
                      :src="identity.avatar"
                      :fallback="fallbackAvatar"
                      @unavailable="emit('avatarError', $event)"
                    />
                    <span class="vp-msg-sender">{{ identity.name }}</span>
                    <span class="vp-inline-pill">
                      <Sparkles :size="11" aria-hidden="true" />{{ proactiveBehaviorLabel(msg) }}
                    </span>
                    <time v-if="msg.createdAt" class="vp-msg-time" :title="formatMsgTimeFull(msg.createdAt)">{{ formatMsgTime(msg.createdAt) }}</time>
                  </div>

                  <BilibiliBooklet
                    v-if="isBookletMessage(msg) && msg.episode"
                    :host="host"
                    :episode="msg.episode"
                    :account="bilibiliAccount"
                    :acfun-account="acfunAccount"
                    :share-text="msg.text"
                    :timestamp="msg.createdAt"
                    display-mode="row"
                    :expanded="expandedCardId === msg.id"
                    :removable="true"
                    @toggle="toggleCard(msg.id)"
                    @dismiss="emit('dismissProactive', msg.id)"
                    @updated="emit('episodeUpdated', $event)"
                    @acfun-account-updated="emit('acfunAccountUpdated', $event)"
                    @discuss="emit('discussEpisode', $event)"
                    @open-memory="emit('openMemory')"
                    @open-settings="emit('openSettings', $event)"
                  />

                  <section v-else class="vp-booklet vp-booklet-row" :class="{ open: expandedCardId === msg.id }">
                    <div class="vp-brow-head">
                      <button
                        type="button"
                        class="vp-brow-hit"
                        :aria-expanded="expandedCardId === msg.id"
                        :aria-label="(expandedCardId === msg.id ? '收起动态：' : '展开动态：') + proactiveSummary(msg)"
                        @click="toggleCard(msg.id)"
                      >
                        <div class="vp-brow-thumb vp-cover-other">
                          <div class="vp-cover-visual vp-cover-visual-sm">
                            <Sparkles :size="18" aria-hidden="true" />
                            <span>{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '动态' }}</span>
                          </div>
                          <span class="vp-cover-kind">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '动态' }}</span>
                        </div>
                        <div class="vp-brow-info">
                          <strong class="vp-brow-title" :title="proactiveSummary(msg)">{{ proactiveSummary(msg) }}</strong>
                          <div class="vp-bgrid-meta">
                            <span class="vp-bgrid-author">{{ identity.name }}</span>
                            <span v-if="msg.createdAt" class="vp-msg-time" :title="'推送时间：' + formatMsgTimeFull(msg.createdAt)">{{ formatMsgTime(msg.createdAt) }}</span>
                          </div>
                          <div class="vp-bgrid-stats">
                            <span class="vp-source-badge" :class="'src-' + messageSourceBadge(msg).tone"><i class="vp-source-dot" aria-hidden="true"></i>{{ messageSourceBadge(msg).label }}</span>
                            <span class="vp-chip accent">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态' }}</span>
                            <span class="vp-booklet-caret">
                              <span>{{ expandedCardId === msg.id ? '收起' : '展开' }}</span>
                              <component :is="expandedCardId === msg.id ? ChevronUp : ChevronDown" :size="12" aria-hidden="true" />
                            </span>
                          </div>
                        </div>
                      </button>
                      <div class="vp-booklet-tail">
                        <button
                          type="button"
                          class="vp-booklet-del"
                          title="移除这条动态"
                          aria-label="移除这条动态"
                          @click="emit('dismissProactive', msg.id)"
                        >
                          <X :size="13" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                    <div v-if="expandedCardId === msg.id" class="vp-booklet-body">
                      <div class="vp-exp-box">
                        <div class="vp-exp-meta-row">
                          <strong class="vp-exp-heading">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态' }}</strong>
                          <span v-if="msg.createdAt" class="vp-muted vp-booklet-ts">推送于 {{ formatMsgTimeFull(msg.createdAt) }}</span>
                        </div>
                        <PartnerReply :text="msg.text" />
                      </div>
                      <div class="vp-booklet-foot">
                        <button type="button" class="vp-ghost-sm vp-ml-auto" @click="toggleCard(msg.id)">
                          <ChevronUp :size="12" aria-hidden="true" />收起
                        </button>
                      </div>
                    </div>
                  </section>
                </div>
              </template>

              <!-- Direct Chat / Reply / Memory Messages (Codex-style clean typography & inline feedback) -->
              <template v-else-if="msg.role === 'user'">
                <div class="vp-user-turn">
                  <div class="vp-user-meta">
                    <span v-if="msg.kind === 'memory'" class="vp-inline-pill">
                      <BookmarkCheck :size="11" aria-hidden="true" />记忆指令
                    </span>
                    <time v-if="msg.createdAt" class="vp-msg-time" :title="formatMsgTimeFull(msg.createdAt)">{{ formatMsgTime(msg.createdAt) }}</time>
                  </div>
                  <p class="vp-user-bubble">{{ msg.text }}</p>
                </div>
              </template>

              <template v-else>
                <div class="vp-assistant-turn">
                  <div class="vp-assistant-head">
                    <PartnerAvatar
                      class="vp-avatar-xs"
                      :name="identity.name"
                      :src="identity.avatar"
                      :fallback="fallbackAvatar"
                      @unavailable="emit('avatarError', $event)"
                    />
                    <span class="vp-msg-sender">{{ identity.name }}</span>
                    <span v-if="msg.kind === 'memory'" class="vp-inline-pill">
                      <BookmarkCheck :size="11" aria-hidden="true" />已写入记忆
                    </span>
                    <time v-if="msg.createdAt" class="vp-msg-time" :title="formatMsgTimeFull(msg.createdAt)">{{ formatMsgTime(msg.createdAt) }}</time>
                    <button
                      v-if="msg.text && msg.status !== 'failed'"
                      type="button"
                      class="vp-copy-hover"
                      :aria-label="copiedMsgId === msg.id ? '已复制回复' : '复制回复'"
                      :title="copiedMsgId === msg.id ? '已复制' : '复制回复'"
                      @click="copyMessageText(msg)"
                    >
                      <component :is="copiedMsgId === msg.id ? Check : Copy" :size="12" aria-hidden="true" />
                      <span>{{ copiedMsgId === msg.id ? '已复制' : '复制' }}</span>
                    </button>
                  </div>

                  <details
                    v-if="msg.kind === 'reply' && ((msg.refs?.factIds?.length ?? 0) > 0 || (msg.refs?.episodes?.length ?? 0) > 0)"
                    class="vp-inline-trace"
                  >
                    <summary>
                      <Sparkles :size="11" aria-hidden="true" />
                      <span>参考了 {{ msg.refs?.factIds?.length ?? 0 }} 条语义记忆 · {{ msg.refs?.episodes?.length ?? 0 }} 条情景记忆</span>
                    </summary>
                    <ul>
                      <li v-for="ep in msg.refs?.episodes ?? []" :key="ep.id">{{ ep.title }}</li>
                    </ul>
                  </details>

                  <div v-if="msg.kind === 'memory'" class="vp-inline-feedback">
                    <BookmarkCheck :size="14" class="vp-accent-ico" aria-hidden="true" />
                    <PartnerReply :text="msg.text" />
                  </div>
                  <PartnerReply v-else-if="msg.text && msg.status !== 'failed'" :text="msg.text" />

                  <p v-if="msg.status === 'failed'" class="vp-inline-callout error" role="alert">{{ msg.text || '本轮回复失败，请重试。' }}</p>
                  <p v-else-if="msg.status === 'cancelled'" class="vp-inline-callout">已停止本轮生成。</p>
                </div>
              </template>
            </article>

            <article v-if="streaming" class="vp-msg assistant reply">
              <div class="vp-assistant-turn">
                <div class="vp-assistant-head">
                  <PartnerAvatar
                    class="vp-avatar-xs"
                    :name="identity.name"
                    :src="identity.avatar"
                    :fallback="fallbackAvatar"
                    @unavailable="emit('avatarError', $event)"
                  />
                  <span class="vp-msg-sender">{{ identity.name }}</span>
                  <span class="vp-thinking-pill" role="status">
                    <span class="vp-pulse-dot" aria-hidden="true"></span>
                    {{ activeReply?.status === 'cancelling' ? '正在停止…' : (activeReply?.text ? '回复中…' : '正在思考…') }}
                  </span>
                </div>
                <PartnerReply v-if="activeReply?.text" :text="activeReply.text" />
              </div>
            </article>
          </div>
        </div>

        <footer class="vp-composer-wrap">
          <div class="vp-composer">
            <div v-if="focusEpisode" class="vp-focus-pill">
              <span>正在围绕《{{ focusEpisode.title }}》提问</span>
              <button type="button" class="vp-icon-btn" aria-label="移除引用" @click="emit('clearFocusEpisode')">
                <X :size="13" />
              </button>
            </div>
            <textarea
              ref="inputEl"
              v-model="draft"
              rows="2"
              maxlength="4000"
              aria-label="给伙伴写消息"
              :placeholder="'给 ' + identity.name + ' 写消息…（输入 记住：…… 可直接置顶保存记忆）'"
              @keydown="onKeydown"
            />
            <div class="vp-composer-foot">
              <div v-if="sharedApiMode" class="vp-inline-model">
                <select
                  :value="customModelOpen ? '__custom__' : connection.model"
                  aria-label="选择通用 AI 模型"
                  :disabled="streaming || modelsLoading"
                  @change="onSharedModelChange"
                >
                  <option value="" disabled>{{ modelsLoading ? '正在拉取模型列表…' : '请选择要使用的模型' }}</option>
                  <option v-for="m in sharedModelOptions" :key="m" :value="m">{{ m }}</option>
                  <option value="__custom__">手动输入模型 ID…</option>
                </select>
                <button
                  type="button"
                  class="vp-icon-btn"
                  title="从服务商拉取可用模型列表"
                  aria-label="拉取模型列表"
                  :disabled="modelsLoading"
                  @click="fetchSharedModels"
                ><RefreshCw :size="13" :class="{ 'vp-spin': modelsLoading }" /></button>
                <template v-if="customModelOpen">
                  <input v-model="customModelDraft" type="text" placeholder="输入模型 ID" aria-label="手动输入模型 ID" @keydown.enter.prevent="selectSharedModel(customModelDraft)" />
                  <button type="button" class="vp-btn-outline vp-btn-xs" :disabled="!customModelDraft.trim()" @click="selectSharedModel(customModelDraft)">应用</button>
                </template>
                <span v-if="modelError" class="vp-error-inline">{{ modelError }}</span>
              </div>
              <span v-else class="vp-muted vp-conn-hint">
                <template v-if="connectionReady">
                  {{ connection.source === 'shared' ? '通用 AI · ' : (connection.inferenceMode === 'dsh' ? 'DSH · ' : '') }}{{ connection.model }}
                </template>
                <template v-else>未连接模型 · 可输入「记住：……」离线保存记忆</template>
              </span>
              <button
                v-if="streaming"
                type="button"
                class="vp-send-btn"
                aria-label="停止回复"
                :disabled="activeReply?.status === 'cancelling'"
                @click="emit('cancel')"
              ><Square :size="14" /></button>
              <button
                v-else
                type="button"
                class="vp-send-btn"
                aria-label="发送消息"
                :disabled="!draft.trim()"
                @click="submit"
              ><ArrowUp :size="17" /></button>
            </div>
          </div>
        </footer>
      </div>

      <!-- Draggable Splitter + Dedicated Column for Non-Direct Feed -->
      <div
        v-if="splitFeed"
        class="vp-splitter"
        :class="{ active: draggingFeed }"
        role="separator"
        aria-orientation="vertical"
        aria-label="左右拖动调整伙伴动态栏宽度（双击复位）"
        title="左右拖动调整宽度（双击复位）"
        @pointerdown.prevent="startFeedResize"
        @dblclick="resetFeedWidth"
      />
      <aside
        v-if="splitFeed"
        class="vp-feed-column"
        :style="{ flexBasis: feedWidth + 'px' }"
        aria-label="伙伴动态独立栏目"
      >
        <header class="vp-feed-head">
          <div class="vp-feed-head-top">
            <strong>伙伴动态（{{ proactiveMessages.length }}）</strong>
            <div class="vp-layout-switch" role="group" aria-label="切换动态卡片排布">
              <button
                type="button"
                class="vp-layout-btn"
                :aria-pressed="feedView === 'grid'"
                title="方案 1：B 站自适应封面网格"
                aria-label="封面网格视图"
                @click="setFeedView('grid')"
              >
                <LayoutGrid :size="13" aria-hidden="true" /><span>网格</span>
              </button>
              <button
                type="button"
                class="vp-layout-btn"
                :aria-pressed="feedView === 'row'"
                title="方案 2：B 站历史记录单列横卡"
                aria-label="单列横卡视图"
                @click="setFeedView('row')"
              >
                <List :size="13" aria-hidden="true" /><span>单列</span>
              </button>
            </div>
          </div>
          <div class="vp-filter-pills">
            <button type="button" class="vp-pill-btn" :aria-pressed="feedFilter === 'all'" @click="feedFilter = 'all'">全部</button>
            <button type="button" class="vp-pill-btn" :aria-pressed="feedFilter === 'content'" @click="feedFilter = 'content'">视频/专栏</button>
            <button type="button" class="vp-pill-btn" :aria-pressed="feedFilter === 'inbox'" @click="feedFilter = 'inbox'">消息回复</button>
            <button type="button" class="vp-pill-btn" :aria-pressed="feedFilter === 'other'" @click="feedFilter = 'other'">其他</button>
          </div>
        </header>

        <div ref="feedScrollEl" class="vp-feed-scroll" @scroll="onFeedScroll">
          <p v-if="!filteredProactiveMessages.length && !liveBehavior" class="vp-muted vp-feed-empty">
            暂无符合条件的非直接动态。外出逛 B 站、回复评论与 @ 或反思日记都会集中显示在这里。
          </p>

          <div class="vp-feed-list" :class="'vp-feed-' + feedView">
            <div
              v-for="msg in filteredProactiveMessages"
              :key="msg.id"
              class="vp-feed-item"
              :class="{ 'vp-feed-span': expandedCardId === msg.id }"
            >
              <BilibiliBooklet
                v-if="isBookletMessage(msg) && msg.episode"
                :host="host"
                :episode="msg.episode"
                :account="bilibiliAccount"
                :acfun-account="acfunAccount"
                :share-text="msg.text"
                :timestamp="msg.createdAt"
                :display-mode="feedView"
                :expanded="expandedCardId === msg.id"
                :removable="true"
                @toggle="toggleCard(msg.id)"
                @dismiss="emit('dismissProactive', msg.id)"
                @updated="emit('episodeUpdated', $event)"
                @acfun-account-updated="emit('acfunAccountUpdated', $event)"
                @discuss="emit('discussEpisode', $event)"
                @open-memory="emit('openMemory')"
                @open-settings="emit('openSettings', $event)"
              />
              <section v-else class="vp-booklet" :class="['vp-booklet-' + feedView, { open: expandedCardId === msg.id }]">
                <!-- Uniform Grid Card for Reflections / Check-ins / Other Proactive Feed -->
                <div v-if="feedView === 'grid' && expandedCardId !== msg.id" class="vp-bgrid-card">
                  <button
                    type="button"
                    class="vp-bgrid-hit"
                    :aria-expanded="false"
                    :aria-label="'展开动态：' + proactiveSummary(msg)"
                    @click="toggleCard(msg.id)"
                  >
                    <div class="vp-bgrid-cover vp-cover-other">
                      <div class="vp-cover-visual">
                        <Sparkles :size="24" aria-hidden="true" />
                        <strong>{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态' }}</strong>
                      </div>
                      <span class="vp-cover-kind">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '动态' }}</span>
                    </div>
                    <div class="vp-bgrid-info">
                      <strong class="vp-bgrid-title" :title="proactiveSummary(msg)">{{ proactiveSummary(msg) }}</strong>
                      <div class="vp-bgrid-meta">
                        <span class="vp-bgrid-author">{{ identity.name }}</span>
                        <span v-if="msg.createdAt" class="vp-msg-time" :title="'推送时间：' + formatMsgTimeFull(msg.createdAt)">{{ formatMsgTime(msg.createdAt) }}</span>
                      </div>
                      <div class="vp-bgrid-stats">
                        <span class="vp-source-badge" :class="'src-' + messageSourceBadge(msg).tone"><i class="vp-source-dot" aria-hidden="true"></i>{{ messageSourceBadge(msg).label }}</span>
                        <span class="vp-chip accent">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态' }}</span>
                      </div>
                    </div>
                  </button>
                  <div class="vp-bgrid-float">
                    <button
                      type="button"
                      class="vp-bgrid-icon"
                      title="移除这条动态"
                      aria-label="移除这条动态"
                      @click.stop="emit('dismissProactive', msg.id)"
                    >
                      <X :size="12" aria-hidden="true" />
                    </button>
                  </div>
                </div>

                <!-- Uniform Row Card for Reflections / Check-ins / Other Proactive Feed -->
                <div v-else-if="feedView === 'row'" class="vp-brow-head">
                  <button
                    type="button"
                    class="vp-brow-hit"
                    :aria-expanded="expandedCardId === msg.id"
                    :aria-label="(expandedCardId === msg.id ? '收起动态：' : '展开动态：') + proactiveSummary(msg)"
                    @click="toggleCard(msg.id)"
                  >
                    <div class="vp-brow-thumb vp-cover-other">
                      <div class="vp-cover-visual vp-cover-visual-sm">
                        <Sparkles :size="18" aria-hidden="true" />
                        <span>{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '动态' }}</span>
                      </div>
                      <span class="vp-cover-kind">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '动态' }}</span>
                    </div>
                    <div class="vp-brow-info">
                      <strong class="vp-brow-title" :title="proactiveSummary(msg)">{{ proactiveSummary(msg) }}</strong>
                      <div class="vp-bgrid-meta">
                        <span class="vp-bgrid-author">{{ identity.name }}</span>
                        <span v-if="msg.createdAt" class="vp-msg-time" :title="'推送时间：' + formatMsgTimeFull(msg.createdAt)">{{ formatMsgTime(msg.createdAt) }}</span>
                      </div>
                      <div class="vp-bgrid-stats">
                        <span class="vp-source-badge" :class="'src-' + messageSourceBadge(msg).tone"><i class="vp-source-dot" aria-hidden="true"></i>{{ messageSourceBadge(msg).label }}</span>
                        <span class="vp-chip accent">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态' }}</span>
                        <span class="vp-booklet-caret">
                          <span>{{ expandedCardId === msg.id ? '收起' : '展开' }}</span>
                          <component :is="expandedCardId === msg.id ? ChevronUp : ChevronDown" :size="12" aria-hidden="true" />
                        </span>
                      </div>
                    </div>
                  </button>
                  <div class="vp-booklet-tail">
                    <button
                      type="button"
                      class="vp-booklet-del"
                      title="移除这条动态"
                      aria-label="移除这条动态"
                      @click="emit('dismissProactive', msg.id)"
                    >
                      <X :size="13" aria-hidden="true" />
                    </button>
                  </div>
                </div>

                <!-- Expanded Grid Header -->
                <div v-else class="vp-booklet-bar">
                  <button
                    type="button"
                    class="vp-booklet-strip"
                    :aria-expanded="true"
                    @click="toggleCard(msg.id)"
                  >
                    <span class="vp-chip accent vp-booklet-kind">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态' }}</span>
                    <strong class="vp-booklet-title">{{ proactiveSummary(msg) }}</strong>
                    <span v-if="msg.createdAt" class="vp-msg-time vp-booklet-pushed" :title="'推送时间：' + formatMsgTimeFull(msg.createdAt)">{{ formatMsgTime(msg.createdAt) }}</span>
                    <span class="vp-booklet-caret">
                      <span>收起</span>
                      <ChevronUp :size="13" aria-hidden="true" />
                    </span>
                  </button>
                  <div class="vp-booklet-tail">
                    <button
                      type="button"
                      class="vp-booklet-del"
                      title="移除这条动态"
                      aria-label="移除这条动态"
                      @click="emit('dismissProactive', msg.id)"
                    >
                      <X :size="13" aria-hidden="true" />
                    </button>
                  </div>
                </div>

                <div v-if="expandedCardId === msg.id" class="vp-booklet-body">
                  <div class="vp-exp-box">
                    <div class="vp-exp-meta-row">
                      <strong class="vp-exp-heading">{{ proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态' }}</strong>
                      <span v-if="msg.createdAt" class="vp-muted vp-booklet-ts">推送于 {{ formatMsgTimeFull(msg.createdAt) }}</span>
                    </div>
                    <PartnerReply :text="msg.text" />
                  </div>
                  <div class="vp-booklet-foot">
                    <button type="button" class="vp-ghost-sm vp-ml-auto" @click="toggleCard(msg.id)">
                      <ChevronUp :size="12" aria-hidden="true" />收起
                    </button>
                  </div>
                </div>
              </section>
            </div>
          </div>

          <div v-if="liveBehavior" class="vp-live-card vp-live-in-feed" role="status" aria-label="伙伴正在执行实时动态">
            <div class="vp-live-head">
              <span class="vp-live-dot" aria-hidden="true"></span>
              <strong>{{ identity.name }}正在执行…</strong>
              <span class="vp-muted vp-ml-auto">{{ liveElapsedText }}</span>
            </div>
            <div v-if="liveBehavior.itemTitle" class="vp-live-item">
              <strong>《{{ liveBehavior.itemTitle }}》</strong>
              <span v-if="liveBehavior.durationText" class="vp-muted">{{ liveBehavior.durationText }}</span>
            </div>
            <p class="vp-live-action">{{ liveBehavior.currentAction }}</p>
          </div>
        </div>
      </aside>
    </div>
  </section>
</template>
