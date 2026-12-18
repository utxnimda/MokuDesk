<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import { Compass, MessageCircle, Plus, Send, Square, Sparkles } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import { renderPartnerMarkdown } from './markdown';
import type { ActiveReplyState, BootstrapSnapshot, Episode, MemoryOverview } from './types';

const props = defineProps<{ host: LimitedHost }>();

const view = ref<'chat' | 'feed'>('chat');
const snapshot = ref<BootstrapSnapshot | null>(null);
const episodes = ref<Episode[]>([]);
const draft = ref('');
const sending = ref(false);
const loading = ref(true);
const error = ref('');
const focusEpisode = ref<Episode | null>(null);
const listEl = ref<HTMLElement | null>(null);

let disposed = false;
let pollTimer: ReturnType<typeof setTimeout> | null = null;
let requestSeq = 0;

function makeRequestId(): string {
  return `m-${Date.now().toString(36)}-${++requestSeq}`;
}

const activeReply = computed(() => snapshot.value?.activeReply ?? null);
const chatBusy = computed(() =>
  sending.value || activeReply.value?.status === 'running' || activeReply.value?.status === 'cancelling',
);
const partnerName = computed(() => snapshot.value?.identity.name || '虚拟伙伴');

function scrollToBottom() {
  void nextTick(() => {
    if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight;
  });
}

async function loadBootstrap(topicId?: string) {
  try {
    const params: Record<string, unknown> = {};
    if (topicId) params.topicId = topicId;
    const data = await props.host.callWorker<BootstrapSnapshot>('partner.bootstrap', params);
    if (disposed) return;
    snapshot.value = data;
    error.value = '';
    loading.value = false;
    scrollToBottom();
    if (data.activeReply && (data.activeReply.status === 'running' || data.activeReply.status === 'cancelling')) {
      schedulePoll(data.activeReply.id);
    }
  } catch (e) {
    if (!disposed) {
      error.value = errorMessage(e);
      loading.value = false;
    }
  }
}

async function loadEpisodes() {
  try {
    const overview = await props.host.callWorker<MemoryOverview>('partner.memory.overview', {});
    if (!disposed) episodes.value = overview.episodes ?? [];
  } catch (e) {
    if (!disposed) error.value = errorMessage(e);
  }
}

function schedulePoll(replyId: string) {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = setTimeout(() => void pollReply(replyId), 280);
}

async function pollReply(replyId: string) {
  if (disposed || !snapshot.value) return;
  try {
    const res = await props.host.callWorker<ActiveReplyState>('partner.chat.poll', { id: replyId });
    if (disposed || !snapshot.value) return;
    snapshot.value = { ...snapshot.value, activeReply: res };
    scrollToBottom();
    if (res.status === 'running' || res.status === 'cancelling') {
      schedulePoll(replyId);
    } else {
      await loadBootstrap(snapshot.value.currentTopicId);
      if (!disposed && res.status === 'failed' && res.error) error.value = res.error;
    }
  } catch (e) {
    if (!disposed) error.value = errorMessage(e);
  }
}

async function send() {
  const text = draft.value.trim();
  if (!text || !snapshot.value || chatBusy.value) return;
  const topicId = snapshot.value.currentTopicId;
  const requestId = makeRequestId();
  sending.value = true;
  error.value = '';
  const params: Record<string, unknown> = { topicId, text, requestId };
  if (focusEpisode.value) params.focusEpisodeId = focusEpisode.value.id;
  try {
    const res = await props.host.callWorker<{ id: string; status: string }>('partner.chat.send', params);
    if (disposed) return;
    if (!res?.id || !['running', 'existing', 'completed'].includes(res.status)) {
      throw new Error('未收到有效发送确认，草稿已保留，请刷新核对记录。');
    }
    // Only clear draft after authoritative backend acceptance (P05).
    draft.value = '';
    focusEpisode.value = null;
    await loadBootstrap(topicId);
    if (!disposed && res.status === 'running') schedulePoll(res.id);
  } catch (e) {
    if (!disposed) error.value = errorMessage(e);
  } finally {
    if (!disposed) sending.value = false;
  }
}

async function cancel() {
  const id = activeReply.value?.id;
  if (!id || !snapshot.value) return;
  try {
    const res = await props.host.callWorker<ActiveReplyState>('partner.chat.cancel', { id });
    if (!disposed && snapshot.value) {
      snapshot.value = { ...snapshot.value, activeReply: res };
      if (res.status === 'running' || res.status === 'cancelling') schedulePoll(res.id);
      else await loadBootstrap(snapshot.value.currentTopicId);
    }
  } catch (e) {
    if (!disposed) error.value = errorMessage(e);
  }
}

async function switchTopic(topicId: string) {
  if (!topicId) return;
  try {
    const next = await props.host.callWorker<BootstrapSnapshot>('partner.topic.switch', { topicId });
    if (!disposed) {
      snapshot.value = next;
      scrollToBottom();
    }
  } catch (e) {
    if (!disposed) error.value = errorMessage(e);
  }
}

async function createTopic() {
  try {
    const created = await props.host.callWorker<{ id: string }>('partner.topic.create', { title: '手机新话题' });
    if (!disposed && created?.id) await loadBootstrap(created.id);
  } catch (e) {
    if (!disposed) error.value = errorMessage(e);
  }
}

function askAboutEpisode(ep: Episode) {
  focusEpisode.value = ep;
  view.value = 'chat';
}

function openFeed() {
  view.value = 'feed';
  void loadEpisodes();
}

onMounted(() => {
  void loadBootstrap();
});
onBeforeUnmount(() => {
  disposed = true;
  if (pollTimer) clearTimeout(pollTimer);
});
</script>

<template>
  <div class="mp-root">
    <header class="mp-header">
      <div class="mp-title">
        <Sparkles :size="16" />
        <strong>{{ partnerName }}</strong>
      </div>
      <div class="mp-seg" role="tablist">
        <button type="button" role="tab" :aria-selected="view === 'chat'" :class="{ active: view === 'chat' }" @click="view = 'chat'">
          <MessageCircle :size="14" />对话
        </button>
        <button type="button" role="tab" :aria-selected="view === 'feed'" :class="{ active: view === 'feed' }" @click="openFeed">
          <Compass :size="14" />见闻
        </button>
      </div>
    </header>

    <div v-if="view === 'chat' && snapshot" class="mp-topic-bar">
      <select
        class="mp-topic-select"
        aria-label="选择话题"
        :value="snapshot.currentTopicId"
        @change="switchTopic(($event.target as HTMLSelectElement).value)"
      >
        <option v-for="t in snapshot.topics" :key="t.id" :value="t.id">{{ t.title }}</option>
      </select>
      <button type="button" class="mp-icon-btn" title="新建话题" @click="createTopic">
        <Plus :size="16" />
      </button>
    </div>

    <div v-if="error" class="mp-error" role="alert">{{ error }}</div>

    <!-- Chat Stream -->
    <template v-if="view === 'chat'">
      <div ref="listEl" class="mp-messages">
        <p v-if="loading" class="mp-empty">正在读取桌面记忆与对话记录…</p>
        <p v-else-if="!snapshot?.messages.length && !activeReply" class="mp-empty">
          和 {{ partnerName }} 说句话吧，AI 推理与三层记忆都在你的电脑上安全执行。
        </p>
        <article
          v-for="msg in snapshot?.messages ?? []"
          :key="msg.id"
          class="mp-bubble"
          :class="msg.role"
        >
          <div v-if="msg.role === 'assistant'" class="mp-md" v-html="renderPartnerMarkdown(msg.text || '…')" />
          <div v-else class="mp-plain">{{ msg.text }}</div>
        </article>

        <article v-if="activeReply && (activeReply.status === 'running' || activeReply.status === 'cancelling')" class="mp-bubble assistant streaming">
          <div class="mp-md" v-html="renderPartnerMarkdown(activeReply.text || '思考中…')" />
          <small class="mp-stream-tag">{{ activeReply.status === 'cancelling' ? '正在停止…' : '正在生成…' }}</small>
        </article>
      </div>

      <div class="mp-composer-wrap">
        <div v-if="focusEpisode" class="mp-focus-chip">
          <span>追问见闻：{{ focusEpisode.title }}</span>
          <button type="button" @click="focusEpisode = null">×</button>
        </div>
        <div class="mp-composer">
          <textarea
            v-model="draft"
            rows="1"
            class="mp-textarea"
            placeholder="发消息给电脑上的伙伴…"
            :disabled="sending"
            @keydown.enter.exact.prevent="send"
          />
          <button v-if="activeReply && activeReply.status === 'running'" type="button" class="mp-send-btn stop" aria-label="停止回复" @click="cancel">
            <Square :size="16" />
          </button>
          <button v-else type="button" class="mp-send-btn" aria-label="发送" :disabled="!draft.trim() || chatBusy" @click="send">
            <Send :size="16" />
          </button>
        </div>
      </div>
    </template>

    <!-- Feed / Episodes Stream -->
    <div v-else class="mp-feed">
      <p v-if="!episodes.length" class="mp-empty">暂无外出见闻记录。</p>
      <article v-for="ep in episodes" :key="ep.id" class="mp-feed-card">
        <div class="mp-feed-head">
          <strong>{{ ep.title }}</strong>
          <span class="mp-feed-kind">{{ ep.kind }}</span>
        </div>
        <p>{{ ep.summary }}</p>
        <div class="mp-feed-actions">
          <button type="button" class="mp-pill-btn" @click="askAboutEpisode(ep)">追问这条见闻</button>
        </div>
      </article>
    </div>
  </div>
</template>

<style scoped>
.mp-root {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100dvh;
  overflow: hidden;
  background: transparent;
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif;
}
.mp-header {
  flex: 0 0 auto;
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  background: color-mix(in srgb, var(--surface) 82%, transparent);
}
.mp-title { display: flex; align-items: center; gap: 6px; font-size: 14.5px; }
.mp-seg {
  display: inline-flex;
  padding: 3px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--surface-soft);
}
.mp-seg button {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 5px 11px; border: 0; border-radius: 7px; background: transparent;
  color: var(--muted); font-size: 12.5px; font-weight: 550; cursor: pointer;
}
.mp-seg button.active {
  background: var(--accent-soft); color: var(--text);
}
.mp-topic-bar {
  flex: 0 0 auto;
  display: flex; gap: 8px; padding: 8px 14px;
  border-bottom: 1px solid var(--border); background: var(--surface-soft);
}
.mp-topic-select {
  flex: 1 1 auto; min-height: 36px; padding: 4px 10px; border-radius: 10px;
  border: 1px solid var(--border); background: var(--surface); color: var(--text); font-size: 14px;
}
.mp-icon-btn {
  width: 36px; height: 36px; border-radius: 10px; border: 1px solid var(--border);
  background: var(--surface); color: var(--text); display: grid; place-items: center; cursor: pointer;
}
.mp-error {
  flex: 0 0 auto; padding: 8px 14px; font-size: 12.5px; color: #ef4444;
  background: color-mix(in srgb, #ef4444 10%, var(--surface)); border-bottom: 1px solid var(--border);
}
.mp-messages, .mp-feed {
  flex: 1 1 auto; min-height: 0; overflow-y: auto; -webkit-overflow-scrolling: touch;
  padding: 12px 14px; display: flex; flex-direction: column; gap: 10px;
}
.mp-empty { margin: 28px auto; font-size: 13.5px; color: var(--muted); text-align: center; max-width: 280px; line-height: 1.6; }
.mp-bubble {
  max-width: 88%; padding: 10px 13px; border-radius: 16px; font-size: 14.5px; line-height: 1.55;
  border: 1px solid var(--border); word-break: break-word;
}
.mp-bubble.user {
  align-self: flex-end; background: var(--accent-gradient, var(--accent)); color: var(--on-accent); border-color: transparent;
}
.mp-bubble.assistant {
  align-self: flex-start; background: color-mix(in srgb, var(--surface) 90%, transparent); color: var(--text);
}
.mp-plain { white-space: pre-wrap; }
.mp-md :deep(p) { margin: 0 0 6px; }
.mp-md :deep(p:last-child) { margin-bottom: 0; }
.mp-stream-tag { display: block; margin-top: 6px; font-size: 11px; color: var(--muted); }
.mp-composer-wrap {
  flex: 0 0 auto; padding: 8px 12px calc(env(safe-area-inset-bottom, 0px) + 8px);
  border-top: 1px solid var(--border); background: color-mix(in srgb, var(--surface) 88%, transparent);
}
.mp-focus-chip {
  display: flex; justify-content: space-between; align-items: center; gap: 8px;
  margin-bottom: 6px; padding: 5px 10px; border-radius: 8px;
  background: var(--accent-soft); color: var(--text); font-size: 12px;
}
.mp-focus-chip button { border: 0; background: transparent; color: var(--text); font-size: 16px; cursor: pointer; }
.mp-composer { display: flex; gap: 8px; align-items: flex-end; }
.mp-textarea {
  flex: 1 1 auto; min-height: 44px; max-height: 120px; padding: 10px 12px; resize: none;
  border-radius: 14px; border: 1px solid var(--control-border, var(--border));
  background: var(--surface-soft); color: var(--text); font-size: 16px; line-height: 1.4;
}
.mp-send-btn {
  flex: 0 0 44px; height: 44px; border-radius: 14px; border: 0;
  background: var(--accent-gradient, var(--accent)); color: var(--on-accent);
  display: grid; place-items: center; cursor: pointer;
}
.mp-send-btn.stop { background: #ef4444; color: #ffffff; }
.mp-send-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.mp-feed-card {
  padding: 14px; border-radius: 16px; border: 1px solid var(--border);
  background: color-mix(in srgb, var(--surface) 90%, transparent);
  display: flex; flex-direction: column; gap: 8px;
}
.mp-feed-head { display: flex; justify-content: space-between; gap: 8px; align-items: flex-start; }
.mp-feed-head strong { font-size: 14.5px; color: var(--text); }
.mp-feed-kind {
  font-size: 11px; padding: 2px 8px; border-radius: 999px;
  border: 1px solid var(--border); background: var(--surface-soft); color: var(--muted);
}
.mp-feed-card p { margin: 0; font-size: 13.5px; color: var(--muted); line-height: 1.55; }
.mp-feed-actions { display: flex; justify-content: flex-end; }
.mp-pill-btn {
  min-height: 36px; padding: 0 14px; border-radius: 10px;
  border: 1px solid var(--accent); background: var(--accent-soft); color: var(--text); font-size: 13px; cursor: pointer;
}
</style>
