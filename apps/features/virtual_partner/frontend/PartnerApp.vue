<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { Brain, Columns2, LayoutPanelTop, MessageCircle, Settings2, Sparkles, Zap } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import PartnerAvatar from './PartnerAvatar.vue';
import BehaviorClock from './BehaviorClock.vue';
import ChatWorkspace from './ChatWorkspace.vue';
import MindSidePanel from './MindSidePanel.vue';
import MemoryWorkspace from './MemoryWorkspace.vue';
import BehaviorWorkspace from './BehaviorWorkspace.vue';
import SettingsWorkspace from './SettingsWorkspace.vue';
import { usePetPortraits } from './usePetPortraits';
import type { ActiveReplyState, BehaviorsState, BootstrapSnapshot, Episode, LiveBehaviorProgress } from './types';

type NavTab = 'chat' | 'memory' | 'behaviors' | 'settings';
type LayoutMode = 'topbar' | 'companion';
type CompanionTab = 'now' | 'memory' | 'behaviors' | 'settings';

const LAYOUT_KEY = 'opendesk.virtual-partner.layout';
const COMPANION_WIDTH_KEY = 'opendesk.virtual-partner.companionWidth';

function readSavedLayout(): LayoutMode {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(LAYOUT_KEY) : null;
    return raw === 'companion' ? 'companion' : 'topbar';
  } catch {
    return 'topbar';
  }
}

function writeSavedLayout(mode: LayoutMode) {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(LAYOUT_KEY, mode);
  } catch {
    // Ignore storage quota / privacy errors
  }
}

function readCompanionWidth(): number {
  try {
    const n = Number(typeof localStorage !== 'undefined' ? localStorage.getItem(COMPANION_WIDTH_KEY) : 0);
    return Number.isFinite(n) && n >= 260 && n <= 860 ? Math.round(n) : 360;
  } catch {
    return 360;
  }
}

const props = defineProps<{ host: LimitedHost }>();

const snapshot = ref<BootstrapSnapshot | null>(null);
const layoutMode = ref<LayoutMode>(readSavedLayout());
const activeTab = ref<NavTab>('chat');
const companionTab = ref<CompanionTab>('now');
const sidePanelOpen = ref(false);
const companionWidth = ref<number>(readCompanionWidth());
const draggingRail = ref(false);
const shellEl = ref<HTMLElement>();
let railDragStartX = 0;
let railDragStartWidth = 360;

function onRailResizeMove(event: PointerEvent) {
  if (!draggingRail.value) return;
  const hostWidth = shellEl.value?.clientWidth || 1080;
  const maxWidth = Math.max(320, Math.floor(hostWidth * 0.65));
  companionWidth.value = Math.min(maxWidth, Math.max(260, Math.round(railDragStartWidth + (railDragStartX - event.clientX))));
}

function stopRailResize() {
  if (!draggingRail.value) return;
  draggingRail.value = false;
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onRailResizeMove);
    window.removeEventListener('pointerup', stopRailResize);
    window.removeEventListener('pointercancel', stopRailResize);
  }
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(COMPANION_WIDTH_KEY, String(companionWidth.value));
  } catch {
    // Ignore
  }
}

function startRailResize(event: PointerEvent) {
  draggingRail.value = true;
  railDragStartX = event.clientX;
  railDragStartWidth = companionWidth.value;
  if (typeof window !== 'undefined') {
    window.addEventListener('pointermove', onRailResizeMove);
    window.addEventListener('pointerup', stopRailResize);
    window.addEventListener('pointercancel', stopRailResize);
  }
}

function resetRailWidth() {
  companionWidth.value = 360;
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(COMPANION_WIDTH_KEY, '360');
  } catch {
    // Ignore
  }
}
const focusEpisode = ref<Episode | null>(null);
const loading = ref(false);
const loadingEarlier = ref(false);
const error = ref('');
const failedAvatar = ref('');
const chatRef = ref<InstanceType<typeof ChatWorkspace>>();
// Keep drafts across topic and layout changes. Each edit makes a new revision,
// even when the user retypes the same text while an acknowledgement is pending.
const drafts = reactive(new Map<string, { text: string }>());
const pendingSends = new Map<string, string>();
const topicDraft = computed({
  get: () => drafts.get(snapshot.value?.currentTopicId ?? '')?.text ?? '',
  set(text: string) {
    if (snapshot.value) drafts.set(snapshot.value.currentTopicId, { text });
  },
});

let pollTimer: ReturnType<typeof setTimeout> | undefined;
let liveTimer: ReturnType<typeof setTimeout> | undefined;
let presenceTimer: ReturnType<typeof setTimeout> | undefined;
let tabVisible = false;
let presenceRequest = 0;
let disposed = false;
let bootstrapRequest = 0;

const needsDefaultAvatar = computed(() => {
  const id = snapshot.value?.identity;
  return Boolean(id && (!id.avatar?.startsWith('data:image/png;base64,') || id.avatar === failedAvatar.value));
});
const { catalog, catalogError, fallback, fallbackError, refresh: refreshPets } = usePetPortraits(
  props.host.petPortraits, needsDefaultAvatar,
);

const chatBusy = computed(() =>
  Boolean(snapshot.value?.activeReply && ['running', 'cancelling'].includes(snapshot.value.activeReply.status)),
);
const connectionReady = computed(() => snapshot.value?.connection.ready ?? snapshot.value?.connection.hasKey ?? false);

function makeReqId() {
  return (typeof crypto !== 'undefined' && crypto.randomUUID)
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

async function loadBootstrap(topicId?: string) {
  const request = ++bootstrapRequest;
  const previousTopicId = snapshot.value?.currentTopicId;
  loading.value = true;
  try {
    const next = await props.host.callWorker<BootstrapSnapshot>(
      'partner.bootstrap',
      topicId ? { topicId } : {},
    );
    if (disposed || request !== bootstrapRequest || snapshot.value?.currentTopicId !== previousTopicId) return;
    const prev = snapshot.value;
    if (
      prev
      && prev.currentTopicId === next.currentTopicId
      && prev.oldestSeq !== null
      && next.oldestSeq !== null
      && prev.oldestSeq < next.oldestSeq
    ) {
      const older = prev.messages.filter(m => m.seq < next.oldestSeq!);
      if (older.length) {
        next.messages = [...older, ...next.messages];
        next.oldestSeq = older[0].seq;
        next.hasOlder = prev.hasOlder;
      }
    }
    snapshot.value = next;
    error.value = '';
    if (next.activeReply && ['running', 'cancelling'].includes(next.activeReply.status)) {
      scheduleReplyPoll(next.activeReply.id);
    }
    if (next.liveBehavior) {
      scheduleLiveBehaviorPoll();
    }
  } catch (cause) {
    if (!disposed && request === bootstrapRequest) error.value = errorMessage(cause);
  } finally {
    if (!disposed && request === bootstrapRequest) loading.value = false;
  }
}

function scheduleReplyPoll(replyId: string) {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(() => void pollReply(replyId), 240);
}

async function pollReply(replyId: string) {
  if (disposed || !snapshot.value) return;
  try {
    const res = await props.host.callWorker<ActiveReplyState>('partner.chat.poll', { id: replyId });
    if (disposed || !snapshot.value) return;
    snapshot.value.activeReply = res;
    if (res.status === 'running' || res.status === 'cancelling') {
      scheduleReplyPoll(replyId);
    } else {
      snapshot.value.activeReply = null;
      await loadBootstrap(snapshot.value.currentTopicId);
      if (!disposed && res.status === 'failed' && res.error && snapshot.value?.currentTopicId === res.topicId)
        error.value = res.error;
    }
  } catch (cause) {
    if (!disposed) error.value = errorMessage(cause);
  }
}

async function sendMessage(text: string) {
  if (!snapshot.value || chatBusy.value) return;
  const topicId = snapshot.value.currentTopicId;
  if (pendingSends.has(topicId)) return;
  const draft = drafts.get(topicId);
  const requestId = makeReqId();
  pendingSends.set(topicId, requestId);
  error.value = '';
  const params: Record<string, unknown> = { topicId, text, requestId };
  if (focusEpisode.value) params.focusEpisodeId = focusEpisode.value.id;
  try {
    const res = await props.host.callWorker<{ id: string; status: string }>('partner.chat.send', params);
    if (disposed || pendingSends.get(topicId) !== requestId) return;
    if (!res?.id || !['running', 'existing', 'completed'].includes(res.status))
      throw new Error('未收到有效的发送确认，请先核对会话记录。');
    if (drafts.get(topicId) === draft) drafts.delete(topicId);
    if (snapshot.value?.currentTopicId !== topicId) return;
    if (focusEpisode.value?.id === params.focusEpisodeId) focusEpisode.value = null;
    await loadBootstrap(topicId);
    if (!disposed && snapshot.value?.currentTopicId === topicId && res.status === 'running') scheduleReplyPoll(res.id);
  } catch (cause) {
    if (!disposed && snapshot.value?.currentTopicId === topicId) error.value = errorMessage(cause);
  } finally {
    if (pendingSends.get(topicId) === requestId) pendingSends.delete(topicId);
  }
}

async function cancelReply() {
  const id = snapshot.value?.activeReply?.id;
  if (!id) return;
  try {
    snapshot.value!.activeReply = await props.host.callWorker<ActiveReplyState>('partner.chat.cancel', { id });
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function switchTopic(topicId: string) {
  if (!snapshot.value || chatBusy.value) return;
  try {
    snapshot.value = await props.host.callWorker<BootstrapSnapshot>('partner.topic.switch', { topicId });
    error.value = '';
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function createTopic(title: string) {
  if (!snapshot.value || chatBusy.value) return;
  try {
    const created = await props.host.callWorker<{ id: string }>('partner.topic.create', { title });
    await loadBootstrap(created.id);
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function loadEarlier() {
  if (!snapshot.value || !snapshot.value.oldestSeq || loadingEarlier.value) return;
  const { currentTopicId, oldestSeq } = snapshot.value;
  loadingEarlier.value = true;
  try {
    const page = await props.host.callWorker<{ messages: BootstrapSnapshot['messages']; hasOlder: boolean; oldestSeq: number | null }>(
      'partner.chat.earlier',
      { topicId: currentTopicId, beforeSeq: oldestSeq },
    );
    if (disposed || snapshot.value.currentTopicId !== currentTopicId || snapshot.value.oldestSeq !== oldestSeq) return;
    snapshot.value.messages = [...page.messages, ...snapshot.value.messages];
    snapshot.value.hasOlder = page.hasOlder;
    snapshot.value.oldestSeq = page.oldestSeq;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    loadingEarlier.value = false;
  }
}

async function dismissProactive(messageId: string) {
  if (!snapshot.value) return;
  try {
    await props.host.callWorker('partner.chat.dismiss', { id: messageId });
    snapshot.value.messages = snapshot.value.messages.filter(m => m.id !== messageId);
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

function onEpisodeUpdated(updated: Episode) {
  if (!snapshot.value) return;
  for (const msg of snapshot.value.messages) {
    if (msg.episodeId === updated.id) msg.episode = updated;
  }
}

function setLayoutMode(mode: LayoutMode) {
  layoutMode.value = mode;
  writeSavedLayout(mode);
}

const settingsTab = ref<'all' | 'profile' | 'bilibili' | 'acfun'>('all');

function openSection(section: 'memory' | 'behaviors' | 'settings', subTab?: 'all' | 'profile' | 'bilibili' | 'acfun') {
  if (section === 'settings') {
    settingsTab.value = subTab ?? 'all';
  }
  if (layoutMode.value === 'companion') {
    companionTab.value = section;
  } else {
    activeTab.value = section;
  }
}

function discussEpisode(ep: Episode) {
  focusEpisode.value = ep;
  if (layoutMode.value === 'topbar') activeTab.value = 'chat';
  chatRef.value?.focusInput();
}

function scheduleLiveBehaviorPoll() {
  clearTimeout(liveTimer);
  liveTimer = setTimeout(() => void pollLiveBehavior(), 850);
}

async function pollLiveBehavior() {
  if (disposed || !snapshot.value) return;
  try {
    const res = await props.host.callWorker<{ live: LiveBehaviorProgress | null; behaviors: BehaviorsState }>(
      'partner.behaviors.live',
      {},
    );
    if (disposed || !snapshot.value) return;
    snapshot.value.liveBehavior = res.live;
    snapshot.value.behaviors = res.behaviors;
    if (res.live) {
      scheduleLiveBehaviorPoll();
    } else {
      await loadBootstrap(snapshot.value.currentTopicId);
    }
  } catch (cause) {
    if (!disposed) error.value = errorMessage(cause);
  }
}

function schedulePostBehaviorRefresh() {
  void pollLiveBehavior();
}

interface DesktopPresence {
  enabled: boolean;
  messageId?: string | null;
  status?: string | null;
  logId?: string | null;
  runId?: string | null;
}

// The tab is an observer while the host drives the shared worker. Never replace drafts or switch topics.
async function syncPresence() {
  const snap = snapshot.value;
  if (disposed || !snap) return;
  clearTimeout(presenceTimer);
  const request = ++presenceRequest;
  const topicId = snap.currentTopicId;
  const reading = Boolean(tabVisible && document.hasFocus?.() && chatRef.value?.readingLatest());
  try {
    const state = await props.host.callWorker<DesktopPresence>('partner.desktop.presence', { topicId, reading });
    if (disposed || request !== presenceRequest || snapshot.value !== snap) return;
    const hadDesktop = snap.desktopEnabled;
    snap.desktopEnabled = state.enabled;
    if (!tabVisible || loading.value || chatBusy.value) return;
    if (!state.enabled) {
      if (hadDesktop) await loadBootstrap(topicId);
      return;
    }
    const last = snap.messages.at(-1);
    if (state.messageId !== (last?.id ?? null) || state.status !== (last?.status ?? null)
        || state.logId !== (snap.behaviors.logs[0]?.id ?? null)
        || (state.runId ?? null) !== (snap.liveBehavior?.runId ?? null)) {
      await loadBootstrap(topicId);
    }
  } catch (cause) {
    if (!disposed && request === presenceRequest) error.value = '同步桌面伙伴失败，稍后重试。' + errorMessage(cause);
  } finally {
    if (!disposed && request === presenceRequest && tabVisible) {
      presenceTimer = setTimeout(syncPresence, snapshot.value?.desktopEnabled ? 1800 : 7000);
    }
  }
}

function tabVisibility(visible: boolean) {
  tabVisible = visible;
  clearTimeout(presenceTimer);
  if (snapshot.value?.desktopEnabled) void syncPresence();
  else if (visible) presenceTimer = setTimeout(syncPresence, 7000);
}

function focusChanged() {
  if (tabVisible && snapshot.value?.desktopEnabled) void syncPresence();
}

watch(activeTab, () => { error.value = ''; });
watch([activeTab, layoutMode, () => snapshot.value?.currentTopicId], focusChanged, { flush: 'post' });
onMounted(() => {
  void loadBootstrap();
  if (typeof window !== 'undefined') {
    window.addEventListener('focus', focusChanged);
    window.addEventListener('blur', focusChanged);
  }
});
onBeforeUnmount(() => {
  disposed = true;
  clearTimeout(presenceTimer);
  if (typeof window !== 'undefined') {
    window.removeEventListener('focus', focusChanged);
    window.removeEventListener('blur', focusChanged);
  }
  stopRailResize();
  clearTimeout(pollTimer);
  clearTimeout(liveTimer);
});
</script>

<template>
  <div v-if="!snapshot" class="vp-boot">
    <p :role="error ? 'alert' : 'status'">{{ error || '正在唤醒虚拟伙伴…' }}</p>
    <button v-if="error" type="button" class="vp-btn-outline" @click="loadBootstrap()">重试</button>
  </div>

  <div v-else ref="shellEl" class="vp-shell" :class="['vp-layout-' + layoutMode, { 'is-resizing': draggingRail }]">
    <BehaviorClock
      :host="host"
      :behaviors="snapshot.behaviors"
      :desktop="snapshot.desktopEnabled"
      @visibility="tabVisibility"
      @update="snapshot.behaviors = $event"
      @started="schedulePostBehaviorRefresh"
      @failure="error = $event"
    />

    <!-- Mode A: Clean Topbar + Full-width Workspace -->
    <template v-if="layoutMode === 'topbar'">
      <header class="vp-headbar" aria-label="虚拟伙伴主导航">
        <div class="vp-head-identity">
          <PartnerAvatar
            class="vp-avatar-sm"
            :name="snapshot.identity.name"
            :src="snapshot.identity.avatar"
            :fallback="fallback"
            @unavailable="failedAvatar = $event"
          />
          <div class="vp-head-who">
            <h1>{{ snapshot.identity.name }}</h1>
            <span class="vp-mood-pill" :title="snapshot.identity.focus ? '惦记：' + snapshot.identity.focus : ''">
              <span class="vp-mood-dot" aria-hidden="true"></span>
              {{ snapshot.identity.mood }} · 精力 {{ snapshot.identity.energy }}
            </span>
          </div>
        </div>

        <nav class="vp-head-nav" aria-label="工作区切换">
          <button type="button" class="vp-head-tab" :aria-current="activeTab === 'chat' ? 'page' : undefined" @click="activeTab = 'chat'">
            <MessageCircle :size="15" aria-hidden="true" />
            <span>陪伴对话</span>
          </button>
          <button type="button" class="vp-head-tab" :aria-current="activeTab === 'memory' ? 'page' : undefined" @click="activeTab = 'memory'">
            <Brain :size="15" aria-hidden="true" />
            <span>记忆体</span>
            <small class="vp-tab-badge">{{ snapshot.memoryStats.factsCount + snapshot.memoryStats.episodesCount }}</small>
          </button>
          <button type="button" class="vp-head-tab" :aria-current="activeTab === 'behaviors' ? 'page' : undefined" @click="activeTab = 'behaviors'">
            <Zap :size="15" aria-hidden="true" />
            <span>行为引擎</span>
            <small v-if="snapshot.behaviors.activeAutoCount" class="vp-tab-badge accent">{{ snapshot.behaviors.activeAutoCount }}</small>
          </button>
          <button type="button" class="vp-head-tab" :aria-current="activeTab === 'settings' ? 'page' : undefined" @click="activeTab = 'settings'">
            <Settings2 :size="15" aria-hidden="true" />
            <span>设定与连接</span>
          </button>
        </nav>

        <div class="vp-head-right">
          <button type="button" class="vp-model-pill" :title="connectionReady ? snapshot.connection.model : '前往配置模型'" @click="activeTab = 'settings'">
            <span class="vp-conn-dot" :class="{ ready: connectionReady }" aria-hidden="true"></span>
            <span>{{ connectionReady ? snapshot.connection.model : '未选模型' }}</span>
          </button>
          <div class="vp-layout-switch" role="group" aria-label="切换面板布局">
            <button type="button" class="vp-layout-btn" :aria-pressed="true" title="方案 A：极简顶栏（当前）" aria-label="极简顶栏布局" @click="setLayoutMode('topbar')">
              <LayoutPanelTop :size="14" aria-hidden="true" /><span>顶栏</span>
            </button>
            <button type="button" class="vp-layout-btn" :aria-pressed="false" title="方案 B：右侧伴随栏" aria-label="右侧伴随栏布局" @click="setLayoutMode('companion')">
              <Columns2 :size="14" aria-hidden="true" /><span>伴随栏</span>
            </button>
          </div>
        </div>
      </header>

      <main class="vp-stage" :class="{ split: activeTab === 'chat' && sidePanelOpen }">
        <template v-if="activeTab === 'chat'">
          <ChatWorkspace
            ref="chatRef"
            v-model:draft="topicDraft"
            :host="host"
            :identity="snapshot.identity"
            :fallback-avatar="fallback"
            :topics="snapshot.topics"
            :current-topic-id="snapshot.currentTopicId"
            :messages="snapshot.messages"
            :has-older="snapshot.hasOlder"
            :active-reply="snapshot.activeReply"
            :live-behavior="snapshot.liveBehavior"
            :connection="snapshot.connection"
            :bilibili-account="snapshot.bilibiliAccount"
            :acfun-account="snapshot.acfunAccount"
            :behaviors="snapshot.behaviors"
            :side-panel-open="sidePanelOpen"
            :focus-episode="focusEpisode"
            :loading-earlier="loadingEarlier"
            :error="error"
            @send="sendMessage"
            @cancel="cancelReply"
            @switch-topic="switchTopic"
            @create-topic="createTopic"
            @load-earlier="loadEarlier"
            @dismiss-proactive="dismissProactive"
            @episode-updated="onEpisodeUpdated"
            @discuss-episode="discussEpisode"
            @clear-focus-episode="focusEpisode = null"
            @open-memory="openSection('memory')"
            @open-settings="openSection('settings', $event)"
            @connection-updated="snapshot.connection = $event"
            @acfun-account-updated="snapshot.acfunAccount = $event"
            @toggle-side-panel="sidePanelOpen = !sidePanelOpen"
            @avatar-error="failedAvatar = $event"
          />
          <div
            v-if="sidePanelOpen"
            class="vp-splitter"
            :class="{ active: draggingRail }"
            role="separator"
            aria-orientation="vertical"
            aria-label="左右拖动调整心智栏宽度（双击复位）"
            title="左右拖动调整宽度（双击复位）"
            @pointerdown.prevent="startRailResize"
            @dblclick="resetRailWidth"
          />
          <MindSidePanel
            v-if="sidePanelOpen"
            :style="{ flexBasis: companionWidth + 'px' }"
            :host="host"
            :identity="snapshot.identity"
            :behaviors="snapshot.behaviors"
            :recent-facts="snapshot.recentFacts"
            :bilibili-account="snapshot.bilibiliAccount"
            :acfun-account="snapshot.acfunAccount"
            :chat-busy="chatBusy"
            @behaviors-updated="snapshot.behaviors = $event"
            @behavior-triggered="schedulePostBehaviorRefresh"
            @open-full-behaviors="openSection('behaviors')"
            @open-memory="openSection('memory')"
            @open-settings="openSection('settings', $event)"
            @close="sidePanelOpen = false"
          />
        </template>

        <MemoryWorkspace
          v-else-if="activeTab === 'memory'"
          :host="host"
          :bilibili-account="snapshot.bilibiliAccount"
          :acfun-account="snapshot.acfunAccount"
          @discuss-episode="discussEpisode"
          @acfun-account-updated="snapshot.acfunAccount = $event"
          @memory-changed="loadBootstrap(snapshot.currentTopicId)"
          @behavior-triggered="schedulePostBehaviorRefresh"
          @open-settings="openSection('settings', $event)"
        />

        <BehaviorWorkspace
          v-else-if="activeTab === 'behaviors'"
          :host="host"
          :identity="snapshot.identity"
          :behaviors="snapshot.behaviors"
          :bilibili-account="snapshot.bilibiliAccount"
          :acfun-account="snapshot.acfunAccount"
          :chat-busy="chatBusy"
          @behaviors-updated="snapshot.behaviors = $event"
          @identity-updated="snapshot.identity = $event"
          @bilibili-account-updated="snapshot.bilibiliAccount = $event"
          @acfun-account-updated="snapshot.acfunAccount = $event"
          @acfun-posted="loadBootstrap(snapshot.currentTopicId)"
          @behavior-triggered="schedulePostBehaviorRefresh"
          @open-settings="openSection('settings', $event)"
        />

        <SettingsWorkspace
          v-else
          :host="host"
          :identity="snapshot.identity"
          :connection="snapshot.connection"
          :bilibili-account="snapshot.bilibiliAccount"
          :acfun-account="snapshot.acfunAccount"
          :initial-tab="settingsTab"
          :catalog="catalog"
          :fallback-avatar="fallback"
          :pet-error="catalogError || fallbackError"
          :busy="chatBusy"
          @identity-updated="(ident, blocks) => { snapshot!.identity = ident; snapshot!.coreBlocks = blocks; }"
          @connection-updated="snapshot.connection = $event"
          @bilibili-account-updated="snapshot.bilibiliAccount = $event"
          @acfun-account-updated="snapshot.acfunAccount = $event"
          @acfun-posted="loadBootstrap(snapshot.currentTopicId)"
          @refresh-pets="refreshPets"
        />
      </main>
    </template>

    <!-- Mode B: Focused Chat + Persistent Right Companion Rail -->
    <main v-else class="vp-companion-shell" aria-label="双栏陪伴工作台">
      <ChatWorkspace
        ref="chatRef"
        v-model:draft="topicDraft"
        :host="host"
        :identity="snapshot.identity"
        :fallback-avatar="fallback"
        :topics="snapshot.topics"
        :current-topic-id="snapshot.currentTopicId"
        :messages="snapshot.messages"
        :has-older="snapshot.hasOlder"
        :active-reply="snapshot.activeReply"
        :live-behavior="snapshot.liveBehavior"
        :connection="snapshot.connection"
        :bilibili-account="snapshot.bilibiliAccount"
        :acfun-account="snapshot.acfunAccount"
        :behaviors="snapshot.behaviors"
        :side-panel-open="false"
        :show-identity="true"
        :hide-side-toggle="true"
        :focus-episode="focusEpisode"
        :loading-earlier="loadingEarlier"
        :error="error"
        @send="sendMessage"
        @cancel="cancelReply"
        @switch-topic="switchTopic"
        @create-topic="createTopic"
        @load-earlier="loadEarlier"
        @dismiss-proactive="dismissProactive"
        @episode-updated="onEpisodeUpdated"
        @discuss-episode="discussEpisode"
        @clear-focus-episode="focusEpisode = null"
        @open-memory="openSection('memory')"
        @open-settings="openSection('settings', $event)"
        @connection-updated="snapshot.connection = $event"
        @acfun-account-updated="snapshot.acfunAccount = $event"
        @toggle-side-panel="companionTab = 'now'"
        @avatar-error="failedAvatar = $event"
      >
        <template #topbar-extra>
          <div class="vp-layout-switch" role="group" aria-label="切换面板布局">
            <button type="button" class="vp-layout-btn" :aria-pressed="false" title="方案 A：极简顶栏" aria-label="极简顶栏布局" @click="setLayoutMode('topbar')">
              <LayoutPanelTop :size="14" aria-hidden="true" /><span>顶栏</span>
            </button>
            <button type="button" class="vp-layout-btn" :aria-pressed="true" title="方案 B：右侧伴随栏（当前）" aria-label="右侧伴随栏布局" @click="setLayoutMode('companion')">
              <Columns2 :size="14" aria-hidden="true" /><span>伴随栏</span>
            </button>
          </div>
        </template>
      </ChatWorkspace>

      <div
        class="vp-splitter"
        :class="{ active: draggingRail }"
        role="separator"
        aria-orientation="vertical"
        aria-label="左右拖动调整伴随栏宽度（双击复位）"
        title="左右拖动调整宽度（双击复位）"
        @pointerdown.prevent="startRailResize"
        @dblclick="resetRailWidth"
      />

      <aside class="vp-companion-rail" :style="{ flexBasis: companionWidth + 'px' }" aria-label="右侧伴随栏">
        <nav class="vp-companion-tabs" aria-label="伴随栏分页">
          <button type="button" class="vp-ctab" :aria-current="companionTab === 'now' ? 'page' : undefined" @click="companionTab = 'now'">
            <Sparkles :size="14" aria-hidden="true" /><span>此刻</span>
          </button>
          <button type="button" class="vp-ctab" :aria-current="companionTab === 'memory' ? 'page' : undefined" @click="companionTab = 'memory'">
            <Brain :size="14" aria-hidden="true" /><span>记忆</span>
          </button>
          <button type="button" class="vp-ctab" :aria-current="companionTab === 'behaviors' ? 'page' : undefined" @click="companionTab = 'behaviors'">
            <Zap :size="14" aria-hidden="true" /><span>行为</span>
          </button>
          <button type="button" class="vp-ctab" :aria-current="companionTab === 'settings' ? 'page' : undefined" @click="companionTab = 'settings'">
            <Settings2 :size="14" aria-hidden="true" /><span>设定</span>
          </button>
        </nav>

        <div class="vp-companion-body vp-rail-compact">
          <MindSidePanel
            v-if="companionTab === 'now'"
            :host="host"
            :identity="snapshot.identity"
            :behaviors="snapshot.behaviors"
            :recent-facts="snapshot.recentFacts"
            :bilibili-account="snapshot.bilibiliAccount"
            :acfun-account="snapshot.acfunAccount"
            :chat-busy="chatBusy"
            :embedded="true"
            @behaviors-updated="snapshot.behaviors = $event"
            @behavior-triggered="schedulePostBehaviorRefresh"
            @open-full-behaviors="companionTab = 'behaviors'"
            @open-memory="companionTab = 'memory'"
            @open-settings="openSection('settings', $event)"
            @close="setLayoutMode('topbar')"
          />

          <MemoryWorkspace
            v-else-if="companionTab === 'memory'"
            :host="host"
            :bilibili-account="snapshot.bilibiliAccount"
            :acfun-account="snapshot.acfunAccount"
            @discuss-episode="discussEpisode"
            @acfun-account-updated="snapshot.acfunAccount = $event"
            @memory-changed="loadBootstrap(snapshot.currentTopicId)"
            @behavior-triggered="schedulePostBehaviorRefresh"
            @open-settings="openSection('settings', $event)"
          />

          <BehaviorWorkspace
            v-else-if="companionTab === 'behaviors'"
            :host="host"
            :identity="snapshot.identity"
            :behaviors="snapshot.behaviors"
            :bilibili-account="snapshot.bilibiliAccount"
            :acfun-account="snapshot.acfunAccount"
            :chat-busy="chatBusy"
            @behaviors-updated="snapshot.behaviors = $event"
            @identity-updated="snapshot.identity = $event"
            @bilibili-account-updated="snapshot.bilibiliAccount = $event"
            @acfun-account-updated="snapshot.acfunAccount = $event"
            @acfun-posted="loadBootstrap(snapshot.currentTopicId)"
            @behavior-triggered="schedulePostBehaviorRefresh"
            @open-settings="openSection('settings', $event)"
          />

          <SettingsWorkspace
            v-else
            :host="host"
            :identity="snapshot.identity"
            :connection="snapshot.connection"
            :bilibili-account="snapshot.bilibiliAccount"
            :acfun-account="snapshot.acfunAccount"
            :initial-tab="settingsTab"
            :catalog="catalog"
            :fallback-avatar="fallback"
            :pet-error="catalogError || fallbackError"
            :busy="chatBusy"
            @identity-updated="(ident, blocks) => { snapshot!.identity = ident; snapshot!.coreBlocks = blocks; }"
            @connection-updated="snapshot.connection = $event"
            @bilibili-account-updated="snapshot.bilibiliAccount = $event"
            @acfun-account-updated="snapshot.acfunAccount = $event"
            @acfun-posted="loadBootstrap(snapshot.currentTopicId)"
            @refresh-pets="refreshPets"
          />
        </div>
      </aside>
    </main>
  </div>
</template>
