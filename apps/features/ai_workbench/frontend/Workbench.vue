<script setup lang="ts">
import { computed, nextTick, onMounted, onScopeDispose, ref } from 'vue';
import { ArrowUp, MessageSquare, PanelLeft, RefreshCw, Search, Square, SquarePen } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import MessageBody from './MessageBody.vue';

interface Line { id: string; role: 'user' | 'assistant'; text: string; status?: string }
interface Chat { id: string; title: string; messages: Line[]; before: number; legacy: boolean }
interface Run { id: string; chatId: string; status: string; error: string | null; text: string }
interface State {
  chats: {id: string; title: string}[]; chat: Chat | null; activeId: string | null; run: Run | null;
  connection: {provider: 'api' | 'codex' | 'cursor'; model: string; configured: boolean};
  models?: string[];
}
const props = defineProps<{host: LimitedHost}>();
const state = ref<State>();
const run = ref<Run | null>(null);
const draft = ref('');
const search = ref('');
const side = ref(true);
const transcript = ref<HTMLElement>();
const busy = ref(false);
const stale = ref(false);
const error = ref('');
const modelsLoading = ref(false);
const modelError = ref('');
const customModelOpen = ref(false);
const customModelDraft = ref('');
const active = computed(() => run.value?.status === 'running' || run.value?.status === 'cancelling');
const chats = computed(() => state.value?.chats.filter(chat => chat.title.toLocaleLowerCase().includes(search.value.trim().toLocaleLowerCase())) ?? []);
const apiConfigured = computed(() => state.value?.connection.provider === 'api' && Boolean(state.value?.connection.configured));
const modelOptions = computed(() => {
  const list = state.value?.models ?? [];
  const current = state.value?.connection.model ?? '';
  return current && !list.includes(current) ? [current, ...list] : list;
});
const connectionReady = computed(() => {
  const value = state.value?.connection;
  if (!value?.configured) return false;
  return value.provider === 'api' ? Boolean(value.model) : true;
});
const currentModel = computed(() => {
  const value = state.value?.connection;
  if (!value?.configured) return '请在「设置 → 通用 AI」配置连接';
  return value.provider === 'api' ? (value.model || '请拉取并选择模型') : value.provider === 'codex' ? 'Codex' : 'Cursor ACP';
});
const enabled = computed(() => !stale.value && !busy.value && !active.value && !!draft.value.trim() && connectionReady.value);
const drafts = new Map<string, string>();
let mounted = true;
let timer: ReturnType<typeof setTimeout> | undefined;
let request: {chatId: string | null; text: string; requestId: string} | undefined;
function atEnd() {
  const el = transcript.value;
  return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 72;
}
function toEnd() { void nextTick(() => { if (transcript.value) transcript.value.scrollTop = transcript.value.scrollHeight; }); }

function monitor(next: Run | null) {
  clearTimeout(timer);
  run.value = next;
  if (mounted && next && active.value) timer = setTimeout(() => { void poll(next.id); }, 350);
}
async function snapshot(chatId: string | null) {
  const result = await props.host.callWorker<State>('ai.chat.state', {chatId});
  if (!mounted) return;
  // Reopening the tab attaches to a turn already owned by this worker.
  if (result.activeId && result.activeId !== result.run?.id) {
    const ongoing = await props.host.callWorker<Run>('ai.chat.run', {id: result.activeId});
    if (mounted && ongoing.chatId !== chatId) return snapshot(ongoing.chatId);
  }
  state.value = result;
  stale.value = false;
  monitor(result.run);
  if (result.connection.provider === 'api' && result.connection.configured && !(result.models?.length) && !modelsLoading.value) {
    void fetchModels();
  }
}
async function fetchModels() {
  if (!apiConfigured.value || modelsLoading.value) return;
  modelsLoading.value = true;
  modelError.value = '';
  try {
    const res = await props.host.callWorker<{models: string[]; connection: State['connection']}>('ai.chat.models', {});
    if (mounted && state.value) {
      state.value = {...state.value, models: res.models, connection: res.connection};
    }
  } catch (cause) {
    if (mounted) modelError.value = errorMessage(cause);
  } finally {
    modelsLoading.value = false;
  }
}
async function pickModel(modelId: string) {
  const clean = modelId.trim();
  if (!clean || active.value) return;
  modelError.value = '';
  try {
    const res = await props.host.callWorker<{connection: State['connection']}>('ai.chat.model', {model: clean});
    if (mounted && state.value) {
      state.value = {...state.value, connection: res.connection};
    }
    customModelOpen.value = false;
    customModelDraft.value = '';
  } catch (cause) {
    if (mounted) modelError.value = errorMessage(cause);
  }
}
function onModelChange(event: Event) {
  const value = (event.target as HTMLSelectElement).value;
  if (value === '__custom__') {
    customModelOpen.value = true;
    customModelDraft.value = state.value?.connection.model ?? '';
  } else if (value) {
    void pickModel(value);
  }
}
async function open(chatId: string | null) {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  clearTimeout(timer);
  const prior = state.value?.chat?.id ?? '';
  drafts.set(prior, draft.value);
  try {
    await snapshot(chatId);
    draft.value = drafts.get(state.value?.chat?.id ?? '') ?? '';
    toEnd();
  } catch (cause) { stale.value = true; error.value = errorMessage(cause); }
  finally { busy.value = false; }
}
async function poll(id: string) {
  try {
    const item = await props.host.callWorker<Run>('ai.chat.run', {id});
    if (!mounted || run.value?.id !== id) return;
    const scroll = atEnd();
    if (item.status === 'running' || item.status === 'cancelling') monitor(item);
    else await snapshot(item.chatId);
    if (scroll) toEnd();
  } catch (cause) { if (mounted) { stale.value = true; error.value = errorMessage(cause); } }
}
async function earlier() {
  const chat = state.value?.chat;
  if (!chat?.before || busy.value) return;
  busy.value = true;
  const el = transcript.value;
  const offset = el ? el.scrollHeight - el.scrollTop : 0;
  try {
    const previous = await props.host.callWorker<State>('ai.chat.state', {chatId: chat.id, before: chat.before});
    if (mounted && previous.chat && state.value?.chat === chat) {
      chat.messages.unshift(...previous.chat.messages);
      chat.before = previous.chat.before;
      await nextTick();
      if (el) el.scrollTop = el.scrollHeight - offset;
    }
  } catch (cause) { error.value = errorMessage(cause); }
  finally { busy.value = false; }
}
async function send() {
  if (!enabled.value) return;
  const chatId = state.value?.chat?.id ?? null;
  const text = draft.value.trim();
  if (!request || request.chatId !== chatId || request.text !== text) {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    request = {chatId, text, requestId: Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('')};
  }
  busy.value = true;
  error.value = '';
  try {
    const receipt = await props.host.callWorker<Run>('ai.chat.send', request);
    draft.value = '';
    drafts.delete(chatId ?? '');
    request = undefined;
    await snapshot(receipt.chatId);
    toEnd();
  } catch (cause) { error.value = errorMessage(cause); }
  finally { busy.value = false; }
}
async function cancel() {
  if (!run.value || busy.value || !active.value) return;
  busy.value = true;
  clearTimeout(timer);
  try {
    const receipt = await props.host.callWorker<Run>('ai.chat.cancel', {id: run.value.id});
    if (mounted) await snapshot(receipt.chatId);
  } catch (cause) { error.value = errorMessage(cause); stale.value = true; }
  finally { busy.value = false; }
}
function onKey(event: KeyboardEvent) {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault(); void send();
  }
}
onMounted(() => { void open(null); });
onScopeDispose(() => { mounted = false; clearTimeout(timer); });
</script>

<template>
  <main class="ai-workbench" :class="{'sidebar-collapsed': !side}">
    <aside v-if="side" class="conversation-sidebar" aria-label="会话列表">
      <div class="brand-row"><MessageSquare/><strong>AI 工作台</strong><button class="icon-button" aria-label="收起会话列表" @click="side = false"><PanelLeft/></button></div>
      <button class="new-chat-button" :disabled="active || busy" @click="open(null)"><SquarePen/>新对话</button>
      <label class="conversation-search"><Search/><input v-model="search" aria-label="搜索会话" placeholder="搜索会话" type="search" /></label>
      <div class="conversation-list">
        <button v-for="item in chats" :key="item.id" class="conversation-item" :class="{selected: state?.chat?.id === item.id}" :disabled="busy || active" @click="open(item.id)"><span class="conversation-name">{{ item.title }}</span></button>
        <p v-if="!chats.length" class="sidebar-empty">{{ search ? '没有匹配的会话' : '暂无对话' }}</p>
      </div>
    </aside>
    <section class="chat-panel">
      <header class="chat-header"><div class="chat-heading"><button v-if="!side" class="icon-button" aria-label="展开会话列表" @click="side = true"><PanelLeft/></button><h1>{{ state?.chat?.title || '新对话' }}</h1></div>
        <button class="icon-button" aria-label="刷新对话和连接" title="刷新对话和连接" :disabled="busy" @click="open(state?.chat?.id ?? null)"><RefreshCw/></button>
      </header>
      <div v-if="error" class="banner error-banner" role="alert">{{ error }}</div>
      <div ref="transcript" class="message-scroll">
        <section v-if="!state?.chat" class="welcome"><h2>有什么可以帮你？</h2><p>{{ state?.connection.configured ? '提出问题，开启一段新对话。' : currentModel }}</p></section>
        <div v-else class="message-list">
          <button v-if="state.chat.before" class="history-button" :disabled="busy || active" @click="earlier">查看更早的消息</button>
          <article v-for="item in state.chat.messages" :key="item.id" class="message" :class="item.role === 'user' ? 'user-message' : 'assistant-message'">
            <div class="message-content"><div class="message-label">{{ item.role === 'user' ? '你' : 'AI' }}<span v-if="['failed','cancelled','interrupted'].includes(item.status || '')">{{ item.status === 'cancelled' ? '已停止' : item.status === 'interrupted' ? '已中断' : '回复失败' }}</span></div>
              <MessageBody :text="item.text" /></div>
          </article>
          <article v-if="active" class="message assistant-message"><div class="message-label">{{ run?.status === 'cancelling' ? '正在停止…' : 'AI 正在回复…' }}</div><MessageBody v-if="run?.text" :text="run.text"/></article>
          <p v-if="run?.error" class="run-error" role="status">{{ run.error }}</p>
        </div>
      </div>
      <div class="composer-area">
        <p v-if="state?.chat?.legacy" class="legacy-hint">发送后会使用通用 AI 新建续聊，原会话保留。</p>
        <div class="composer"><textarea v-model="draft" :disabled="busy" rows="3" maxlength="12000" placeholder="描述任务，或提出问题" aria-label="发送给 AI 的消息" @keydown="onKey"/>
          <div class="composer-bottom">
            <div v-if="apiConfigured" class="model-picker">
              <select
                :value="customModelOpen ? '__custom__' : (state?.connection.model ?? '')"
                aria-label="选择要使用的模型"
                :disabled="active || modelsLoading"
                @change="onModelChange"
              >
                <option value="" disabled>{{ modelsLoading ? '正在拉取模型列表…' : '请选择模型' }}</option>
                <option v-for="m in modelOptions" :key="m" :value="m">{{ m }}</option>
                <option value="__custom__">手动输入模型 ID…</option>
              </select>
              <button class="icon-button model-refresh" type="button" title="拉取可用模型列表" aria-label="拉取可用模型列表" :disabled="modelsLoading" @click="fetchModels">
                <RefreshCw :class="{spin: modelsLoading}"/>
              </button>
              <template v-if="customModelOpen">
                <input v-model="customModelDraft" class="model-custom-input" type="text" placeholder="输入模型 ID" aria-label="手动输入模型 ID" @keydown.enter.prevent="pickModel(customModelDraft)" />
                <button class="model-apply-button" type="button" :disabled="!customModelDraft.trim()" @click="pickModel(customModelDraft)">应用</button>
              </template>
              <span v-if="modelError" class="model-error">{{ modelError }}</span>
            </div>
            <span v-else class="connection-caption">{{ currentModel }}</span>
            <button v-if="active" class="send-button stop-button" title="停止回复" aria-label="停止回复" :disabled="busy || run?.status === 'cancelling'" @click="cancel"><Square/></button>
            <button v-else class="send-button" title="发送" aria-label="发送" :disabled="!enabled" @click="send"><ArrowUp/></button>
          </div>
        </div><div class="composer-footer"><span class="keyboard-hint">Ctrl + Enter 发送</span></div>
      </div>
    </section>
  </main>
</template>
