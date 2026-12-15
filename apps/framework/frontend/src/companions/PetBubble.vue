<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import {
  ArrowUp, ArrowUpRight, ChevronDown, ChevronLeft, ChevronRight, ChevronUp,
  Compass, CornerUpLeft, Footprints, Hand, Laptop, MessageCircle, Utensils, X,
} from '@lucide/vue';
import type { CompanionTransientAction } from './contracts';
import { clampChatOpacity, type BubbleLayout, type SmartAction, type SmartPet } from './smart';
import BubbleShape from './BubbleShape.vue';
import { horizontalSpace, placeBubble, tailX, type BubbleSide } from './bubble-position';

const props = defineProps<{
  smart: SmartPet; active: boolean; greeting: string; canPlay: boolean; dragging?: boolean;
  actions: { action: CompanionTransientAction; label: string }[];
}>();
const emit = defineEmits<{
  smartAction: [action: SmartAction]; play: [action: CompanionTransientAction]; dismiss: [];
}>();

type Mode = 'chat' | 'feed' | 'interact';
const mode = ref<Mode | null>(null);
const quick = computed(() => props.smart.quick);
const notice = computed(() => props.smart.bubble);
const layout = computed<BubbleLayout>(() => props.smart.bubbleLayout ?? 'expanded');
const chatOpacity = computed(() => clampChatOpacity(props.smart.chatOpacity));
const chatFrosted = computed(() => Boolean(props.smart.chatFrosted));
const effectiveBubbleOpacity = computed(() => {
  const base = chatOpacity.value;
  if ((hovered.value || focused.value) && base < 88) {
    return Math.min(96, base + 10);
  }
  return base;
});
const heading = computed(() => {
  if (mode.value === 'feed') return '外出见闻';
  if (mode.value === 'interact') return '互动';
  if (mode.value === 'chat') return quick.value?.name || '聊天';
  return notice.value?.chat && quick.value?.name ? quick.value.name + ' · ' + notice.value.title : notice.value?.title;
});
const display = computed(() => {
  if (!props.active) return null;
  if (mode.value) return mode.value;
  if (notice.value) return 'preview';
  if (props.smart.count || props.smart.status) return 'status';
  return props.greeting ? 'greeting' : null;
});
const editor = ref<HTMLTextAreaElement | null>(null);
const surface = ref<HTMLElement | null>(null);
const contentRef = ref<HTMLElement | null>(null);
const side = ref<BubbleSide>('center');
const origin = computed(() => tailX[side.value] / 3 + '%');
const expandedInPlace = ref(false);
const measured = ref(false);
const measuredOverflow = ref(false);
let positionedId = '';
let previous: BubbleSide | undefined;
let contentObserver: ResizeObserver | undefined;

function reposition() {
  const el = surface.value;
  const parent = el?.offsetParent;
  if (!el || !parent || display.value === 'status' || display.value === 'greeting') {
    side.value = 'center';
    return;
  }
  const bounds = parent.getBoundingClientRect();
  const room = horizontalSpace(bounds.left + bounds.width / 2);
  const id = display.value === 'preview' ? notice.value?.id : undefined;
  // Draw once per new notification. Streaming text, the stages of one outing
  // and the follow-up editor all stay anchored to the same side.
  const fresh = id && id !== positionedId;
  side.value = placeBubble(el.offsetWidth, room.left, room.right, fresh ? undefined : side.value, previous);
  if (fresh) { positionedId = id; previous = side.value; }
}
watch([display, () => notice.value?.id, () => props.dragging, layout, expandedInPlace], reposition, { flush: 'post' });
onMounted(() => {
  reposition();
  window.addEventListener('resize', reposition);
});
onBeforeUnmount(() => {
  window.removeEventListener('resize', reposition);
  contentObserver?.disconnect();
});
const shape = computed(() => {
  const style = props.smart.bubbleStyle;
  if (style && style !== 'auto') return style;
  if (display.value === 'interact' || display.value === 'status') return 'round';
  if (display.value === 'preview' && notice.value?.kind === 'receipt') return 'round';
  if (display.value === 'feed' || (display.value === 'preview' && !notice.value?.chat)) return 'cloud';
  return 'dialogue';
});
const icons = { wave: Hand, walk: Footprints, thinking: Laptop, eat: Utensils };
const feed = computed(() => quick.value?.feed ?? []);
const selected = ref('');
const index = computed(() => Math.max(0, feed.value.findIndex(entry => entry.id === selected.value)));
const entry = computed(() => feed.value[index.value]);
const topic = computed(() => quick.value?.topicId || '');

// Keep unsent text local to the topic. Never cache incoming private previews.
type Draft = { text: string; reference?: { id: string; chat: boolean } };
const drafts = reactive(new Map<string, Draft>());
watch(topic, (key, previous) => {
  if (!drafts.has(key)) drafts.set(key, { text: '' });
  // A snapshot may briefly be missing. Keep the local bubble open, but hide
  // text while unavailable and only restore focus if the user stayed here.
  if (mode.value !== 'chat') return;
  if (!key && editor.value === document.activeElement) surface.value?.focus({ preventScroll: true });
  if (key && !previous) void nextTick(() => {
    if (document.hasFocus() && document.activeElement === surface.value) editor.value?.focus({ preventScroll: true });
  });
}, { immediate: true });
const draft = computed(() => drafts.get(topic.value)!);
const reference = computed(() => draft.value.reference);
const quoted = computed(() => {
  const ref = reference.value;
  if (!ref) return '';
  if (notice.value?.id === ref.id && notice.value.chat) return notice.value.text;
  return ref.chat ? '回复这条消息' : feed.value.find(e => e.id === ref.id)?.title || '围绕这条见闻聊';
});
const openId = computed(() => {
  if (mode.value === 'chat') return reference.value?.id;
  if (mode.value === 'feed') return entry.value?.id;
  return notice.value?.id;
});
let syncRetry: ReturnType<typeof setTimeout> | undefined;
function requestSync() {
  emit('smartAction', { type: 'sync' });
}
function open(view: Mode, id?: string) {
  if (!props.active) return;
  mode.value = view;
  if (view === 'chat') void nextTick(() => (editor.value ?? surface.value)?.focus({ preventScroll: true }));
  if (view === 'feed') selected.value = id || feed.value[0]?.id || '';
  if ((view === 'chat' || view === 'feed') && !quick.value) {
    requestSync();
    clearTimeout(syncRetry);
    syncRetry = setTimeout(() => {
      if ((mode.value === 'chat' || mode.value === 'feed') && !quick.value) requestSync();
    }, 1500);
  }
}
defineExpose({ open, mode });
function respond(id: string, chat: boolean) {
  draft.value.reference = { id, chat };
  open('chat');
}
function expand() {
  const id = openId.value;
  emit('smartAction', id ? { type: 'open', id } : { type: mode.value === 'feed' ? 'feed' : 'chat' });
  mode.value = null;
}
function dismiss() {
  if (!mode.value && notice.value) emit('smartAction', { type: 'later', id: notice.value.id });
  if (!draft.value.text) delete draft.value.reference;
  expandedInPlace.value = false;
  mode.value = null;
  emit('dismiss');
}
watch(() => props.active, active => { if (!active) { mode.value = null; expandedInPlace.value = false; } });

// Opening a chat, browsing activities or choosing an action takes precedence
// over transient notifications. A new alert cannot interrupt typing.
const hovered = ref(false);
const focused = ref(false);
let timeout: ReturnType<typeof setTimeout> | undefined;
watch([display, () => notice.value?.id, hovered, focused, expandedInPlace], () => {
  clearTimeout(timeout);
  const n = notice.value;
  if (n && display.value === 'preview' && !hovered.value && !focused.value && !expandedInPlace.value) {
    timeout = setTimeout(() => emit('smartAction', { type: 'later', id: n.id }), n.seconds * 1000);
  }
}, { immediate: true });
watch(display, value => { if (!value) hovered.value = focused.value = false; });

const pending = ref<{ id: string; topic: string; text: string; reference?: string }>();
const transportError = ref('');
const failure = computed(() => transportError.value || quick.value?.failure);
const busy = computed(() => !!pending.value || !!quick.value?.busy);
const canSend = computed(() => !busy.value && !!topic.value && !!draft.value.text.trim());

const bodyText = computed(() => {
  if (display.value === 'preview') return notice.value?.text ?? '';
  if (display.value === 'feed') return entry.value ? `${entry.value.title}\n${entry.value.text}` : '';
  if (display.value === 'chat' && !failure.value && !reference.value) return quick.value?.reply ?? '';
  return '';
});
watch([display, () => notice.value?.id, () => entry.value?.id, () => quick.value?.replyId, layout], () => {
  expandedInPlace.value = false;
});
function measureOverflow() {
  const el = contentRef.value;
  if (!el) {
    measured.value = false;
    measuredOverflow.value = false;
    return;
  }
  if (layout.value === 'expanded' || expandedInPlace.value) return;
  measured.value = true;
  measuredOverflow.value = el.scrollHeight > el.clientHeight + 3;
}
watch(contentRef, el => {
  contentObserver?.disconnect();
  if (el && typeof ResizeObserver !== 'undefined') {
    contentObserver = new ResizeObserver(() => measureOverflow());
    contentObserver.observe(el);
  }
  void nextTick(measureOverflow);
}, { flush: 'post' });
watch([display, bodyText, layout, expandedInPlace], () => {
  void nextTick(measureOverflow);
}, { flush: 'post' });

const textExceedsCompact = computed(() => {
  const text = bodyText.value;
  if (!text) return false;
  return text.length > 68 || (text.match(/\n/g)?.length ?? 0) >= 3;
});
const hasMore = computed(() => {
  if (layout.value === 'expanded' || expandedInPlace.value || !bodyText.value) return false;
  return measured.value ? measuredOverflow.value : textExceedsCompact.value;
});
const canToggleExpand = computed(() => layout.value === 'expandable' && (hasMore.value || expandedInPlace.value));
const canSummaryOpen = computed(() => layout.value === 'summary' && hasMore.value);
const isClamped = computed(() => (layout.value === 'summary' || (layout.value === 'expandable' && !expandedInPlace.value)) && hasMore.value);
function toggleExpand() {
  expandedInPlace.value = !expandedInPlace.value;
}

// Only acknowledge what actually appeared. A quote, failure, or private view
// can obscure the latest message while the user is typing.
watch(() => {
  if (!props.smart.count) return;
  if (display.value === 'feed') return entry.value?.id;
  if (display.value === 'chat' && !reference.value && !busy.value && !failure.value && quick.value?.reply) {
    return quick.value.replyId;
  }
}, id => { if (id) emit('smartAction', { type: 'read', id }); }, { flush: 'post' });
let ackTimer: ReturnType<typeof setTimeout> | undefined;
function send() {
  if (!canSend.value) return;
  const request = { id: crypto.randomUUID(), topic: topic.value, text: draft.value.text, reference: reference.value?.id };
  transportError.value = '';
  pending.value = request;
  ackTimer = setTimeout(() => {
    pending.value = undefined;
    transportError.value = '未收到发送确认，请在独立对话窗核对。';
  }, 30_000);
  emit('smartAction', {
    type: 'quickSend', id: request.reference,
    message: { topicId: request.topic, requestId: request.id, text: request.text },
  });
}
function onKey(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === 'Escape') dismiss();
  if (event.target === editor.value && event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    send();
  }
}
watch(() => [quick.value?.sentRequestId, quick.value?.failure, quick.value?.busy], () => {
  const req = pending.value;
  const result = quick.value;
  if (!req || !result) return;
  if (req.id === result.sentRequestId) {
    const original = drafts.get(req.topic);
    if (original?.text === req.text && original.reference?.id === req.reference) {
      drafts.set(req.topic, { text: '' });
    }
  } else if (!result.failure || result.busy) return;
  pending.value = undefined;
  clearTimeout(ackTimer);
});
onBeforeUnmount(() => { clearTimeout(ackTimer); clearTimeout(timeout); clearTimeout(syncRetry); });
</script>

<template>
  <section v-if="display" ref="surface" class="companion-bubble pet-speech" :data-mode="display" :data-shape="shape"
    :data-side="side" :data-layout="layout" :data-expanded="expandedInPlace ? 'true' : 'false'"
    :data-frosted="chatFrosted ? 'true' : 'false'"
    :style="{ '--tail-x': origin }" aria-label="伙伴气泡" tabindex="-1"
    @pointerenter="hovered = true" @pointerleave="hovered = false" @focusin="focused = true" @focusout="focused = false"
    @keydown.stop="onKey" @contextmenu.stop>
    <BubbleShape class="silhouette" :shape="shape" :side="side" :opacity="effectiveBubbleOpacity" :frosted="chatFrosted" />
    <div v-if="display === 'status'" class="activity">
      <button v-if="smart.status" @click="open(smart.statusId ? 'feed' : 'chat', smart.statusId)">
        <Compass v-if="smart.statusId" :size="14" /><MessageCircle v-else :size="14" />
        <span class="truncate">{{ smart.status }}</span>
      </button>
      <button v-if="smart.count" class="primary" :aria-label="`在独立小窗查看 ${smart.count} 条未读`" title="在独立小窗查看未读"
        @click="emit('smartAction', {type: 'open', id: smart.latest})">{{ smart.count }}<ArrowUpRight :size="12" /></button>
    </div>
    <p v-else-if="display === 'greeting'" role="status">{{ greeting }}</p>
    <template v-else>
      <header>
        <Hand v-if="display === 'interact' || (display === 'preview' && notice?.kind === 'receipt')" :size="15" />
        <Compass v-else-if="display === 'feed' || (display === 'preview' && !notice?.chat)" :size="15" />
        <MessageCircle v-else :size="15" />
        <strong class="truncate">{{ heading }}</strong>
        <template v-if="display === 'feed' && feed.length > 1">
          <button :disabled="index === 0" aria-label="上一条见闻" @click="selected = feed[index - 1].id"><ChevronLeft :size="14" /></button>
          <small>{{ index + 1 }} / {{ feed.length }}</small>
          <button :disabled="index + 1 === feed.length" aria-label="下一条见闻" @click="selected = feed[index + 1].id"><ChevronRight :size="14" /></button>
        </template>
        <button v-if="display !== 'interact'" aria-label="展开独立小窗" title="展开独立小窗" @click="expand"><ArrowUpRight :size="16" /></button>
        <button aria-label="收起气泡" title="收起气泡" @click="dismiss"><X :size="15" /></button>
      </header>
      <template v-if="(display === 'chat' || display === 'feed') && !quick">
        <p class="content" role="status">
          {{ smart.syncHint || '正在同步伙伴… 若长时间未恢复，请检查智能陪伴设置。' }}
        </p>
        <footer>
          <button type="button" class="primary" @click="requestSync">重新同步</button>
          <button type="button" @click="expand"><ArrowUpRight :size="13" />独立小窗</button>
        </footer>
      </template>
      <template v-else-if="display === 'chat' && quick">
        <p v-if="failure" class="content error" role="alert">{{ failure }}
          <button v-if="reference" aria-label="取消引用" @click="delete draft.reference">取消引用</button>
        </p>
        <div v-else-if="reference" class="quote">
          <CornerUpLeft :size="13" /><span class="truncate">{{ quoted }}</span>
          <button aria-label="取消引用" @click="delete draft.reference"><X :size="13" /></button>
        </div>
        <template v-else-if="quick.reply || busy">
          <p ref="contentRef" class="content" :class="{ clamped: isClamped, clickable: canSummaryOpen }" role="status"
            :title="canSummaryOpen ? '点击打开独立小窗查看全文' : undefined" @click="canSummaryOpen && expand()">
            {{ quick.reply || (pending ? '发送中…' : '正在思考…') }}
          </p>
          <div v-if="canToggleExpand" class="more-row">
            <button type="button" class="more-toggle" :aria-expanded="expandedInPlace" @click="toggleExpand">
              <template v-if="expandedInPlace">收起<ChevronUp :size="13" /></template>
              <template v-else>展开全部<ChevronDown :size="13" /></template>
            </button>
          </div>
          <div v-else-if="canSummaryOpen" class="more-row">
            <button type="button" class="more-toggle" @click="expand">
              查看全文<ArrowUpRight :size="13" />
            </button>
          </div>
        </template>
        <div class="composer">
          <textarea ref="editor" v-model="draft.text" class="bubble-input" aria-label="给伙伴发消息" rows="2" maxlength="4000"
            :placeholder="reference ? '回一句…' : '想聊点什么？'" title="Enter 发送，Shift + Enter 换行"></textarea>
          <button class="primary send" :disabled="!canSend" title="发送消息" aria-label="发送消息" @click="send"><ArrowUp :size="18" /></button>
        </div>
      </template>
      <template v-else-if="display === 'preview' && notice">
        <p ref="contentRef" class="content" :class="{ clamped: isClamped, clickable: canSummaryOpen }" role="status"
          :title="canSummaryOpen ? '点击打开独立小窗查看全文' : undefined" @click="canSummaryOpen && expand()">
          {{ notice.text }}
        </p>
        <div v-if="canToggleExpand" class="more-row">
          <button type="button" class="more-toggle" :aria-expanded="expandedInPlace" @click="toggleExpand">
            <template v-if="expandedInPlace">收起<ChevronUp :size="13" /></template>
            <template v-else>展开全部<ChevronDown :size="13" /></template>
          </button>
        </div>
        <div v-else-if="canSummaryOpen" class="more-row">
          <button type="button" class="more-toggle" @click="expand">
            查看全文<ArrowUpRight :size="13" />
          </button>
        </div>
        <footer>
          <button v-if="quick && (notice.chat || notice.canAsk)" class="primary" @click="respond(notice.id, notice.chat)">
            <CornerUpLeft :size="13" />{{ notice.chat ? '回一句' : '聊这条' }}
          </button>
          <button v-else class="primary" @click="expand"><ArrowUpRight :size="13" />小窗查看详情</button>
          <button @click="dismiss">稍后</button>
        </footer>
      </template>
      <template v-else-if="display === 'feed'">
        <template v-if="entry">
          <p ref="contentRef" class="content" :class="{ clamped: isClamped, clickable: canSummaryOpen }" aria-live="polite"
            :title="canSummaryOpen ? '点击打开独立小窗查看全文' : undefined" @click="canSummaryOpen && expand()">
            <b>{{ entry.title }}</b>{{ entry.text }}
          </p>
          <div v-if="canToggleExpand" class="more-row">
            <button type="button" class="more-toggle" :aria-expanded="expandedInPlace" @click="toggleExpand">
              <template v-if="expandedInPlace">收起<ChevronUp :size="13" /></template>
              <template v-else>展开全部<ChevronDown :size="13" /></template>
            </button>
          </div>
          <div v-else-if="canSummaryOpen" class="more-row">
            <button type="button" class="more-toggle" @click="expand">
              查看全文<ArrowUpRight :size="13" />
            </button>
          </div>
          <footer>
            <button v-if="entry.canAsk" class="primary" @click="respond(entry.id, false)"><CornerUpLeft :size="13" />聊这条</button>
            <button @click="expand"><ArrowUpRight :size="13" />小窗查看详情</button>
          </footer>
        </template>
        <p v-else class="content">暂无可预览的见闻</p>
      </template>
      <div v-else-if="display === 'interact'" class="actions">
        <button v-for="item in actions" :key="item.action" :disabled="!canPlay" @click="emit('play', item.action)">
          <component :is="icons[item.action]" :size="19" /><span class="truncate">{{ item.label }}</span>
        </button>
        <p v-if="!canPlay">请先开启动画</p>
      </div>
    </template>
  </section>
</template>

<style scoped>
.pet-speech {
  bottom: calc(var(--pet-size) + 56px);
  transform: translateX(calc(-1 * var(--tail-x))); transform-origin: var(--tail-x) 116%;
  width: min(396px, calc(100% - 12px)); box-sizing: border-box; padding: 16px 26px 18px;
  pointer-events: auto; text-align: left; font-size: 13px; line-height: 19px;
  color: var(--text); border: 0; border-radius: 0; isolation: isolate;
  background: transparent; backdrop-filter: none; box-shadow: none;
  animation: rise .18s ease-out;
  transition: width .18s ease;
}
.pet-speech[data-layout='summary'],
.pet-speech[data-layout='expandable'][data-expanded='false'] {
  width: min(344px, calc(100% - 12px));
}
.pet-speech[data-layout='expandable'][data-expanded='true'] {
  width: min(400px, calc(100% - 12px));
}
.silhouette {
  position: absolute; inset: 0; width: 100%; height: calc(100% * 170 / 146); z-index: -1;
  filter: drop-shadow(0 3px 6px color-mix(in srgb, var(--text) 14%, transparent));
  transition: filter .18s ease;
}
.pet-speech[data-frosted='true'] .silhouette {
  filter: drop-shadow(0 6px 16px color-mix(in srgb, var(--accent) 18%, rgba(0, 0, 0, 0.24)));
}
.pet-speech[data-frosted='true'] .composer {
  background: color-mix(in srgb, var(--surface) 44%, transparent);
  backdrop-filter: blur(10px) saturate(140%);
  border-color: color-mix(in srgb, var(--accent) 32%, var(--border));
}
.pet-speech[data-shape='cloud'] {
  width: min(416px, calc(100% - 12px));
  padding: 30px 42px 28px;
}
.pet-speech[data-shape='cloud'][data-layout='summary'],
.pet-speech[data-shape='cloud'][data-layout='expandable'][data-expanded='false'] {
  width: min(376px, calc(100% - 12px));
}
.pet-speech[data-shape='cloud'][data-layout='expandable'][data-expanded='true'] {
  width: min(420px, calc(100% - 12px));
}
.pet-speech[data-shape='round'] {
  width: min(410px, calc(100% - 12px));
  padding: 20px 38px 22px;
}
.pet-speech[data-shape='round'][data-layout='summary'],
.pet-speech[data-shape='round'][data-layout='expandable'][data-expanded='false'] {
  width: min(368px, calc(100% - 12px));
}
.pet-speech[data-shape='round'][data-layout='expandable'][data-expanded='true'] {
  width: min(414px, calc(100% - 12px));
}
.pet-speech[data-mode='status'], .pet-speech[data-mode='greeting'] {
  width: max-content; padding: 9px 16px; bottom: calc(var(--pet-size) + 43px);
}
.pet-speech[data-mode='greeting'] { pointer-events: none; }
header, footer, .activity, .quote, .actions, .composer, .more-row, button {
  display: flex; align-items: center; gap: 5px; min-width: 0;
}
button {
  color: var(--muted); border: none; background: none; font: inherit; cursor: pointer;
  justify-content: center; min-height: 24px; min-width: 24px; padding: 0; border-radius: 12px;
}
button:disabled { cursor: default; }
button:enabled:hover { color: var(--text); background: var(--accent-soft); }
button:focus-visible { outline-offset: 1px; outline-width: 2px; }
.truncate { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
header { gap: 4px; color: var(--accent); margin: 0 2px 8px; }
header strong { margin: 0 auto 0 3px; color: var(--text); }
small, .quote { color: var(--muted); font-size: 12px; }
.content {
  max-height: 172px; overflow-y: auto; overflow-x: hidden; overscroll-behavior: contain;
  white-space: pre-wrap; overflow-wrap: anywhere; user-select: text;
  padding: 0 2px; margin: 0; line-height: 20px;
  scrollbar-width: thin;
  scrollbar-color: transparent transparent;
}
.pet-speech:hover .content,
.content:focus-within {
  scrollbar-color: color-mix(in srgb, var(--accent) 40%, transparent) transparent;
}
.content::-webkit-scrollbar { width: 4px; }
.content::-webkit-scrollbar-track { background: transparent; }
.content::-webkit-scrollbar-button { display: none; width: 0; height: 0; }
.content::-webkit-scrollbar-thumb { border-radius: 999px; background: transparent; }
.pet-speech:hover .content::-webkit-scrollbar-thumb,
.content:focus-within::-webkit-scrollbar-thumb {
  background: color-mix(in srgb, var(--accent) 36%, transparent);
}
.content::-webkit-scrollbar-thumb:hover {
  background: color-mix(in srgb, var(--accent) 62%, transparent);
}
.pet-speech[data-layout='summary'] .content,
.pet-speech[data-layout='expandable'][data-expanded='false'] .content {
  max-height: 60px;
  overflow: hidden;
}
.pet-speech[data-layout='expandable'][data-expanded='true'] .content {
  max-height: 196px;
  overflow-y: auto;
}
.content.clamped {
  -webkit-mask-image: linear-gradient(to bottom, #000 62%, transparent 100%);
  mask-image: linear-gradient(to bottom, #000 62%, transparent 100%);
}
.content.clickable { cursor: pointer; }
.content.error { color: var(--error-text); }
.content b { display: block; margin-bottom: 5px; font-size: 13.5px; line-height: 1.45; }
.more-row { justify-content: flex-end; margin: 4px 2px 0; }
.more-toggle {
  font-size: 11.5px; line-height: 1; padding: 3px 9px; min-height: 22px; gap: 3px;
  color: var(--accent); border-radius: 999px;
  background: color-mix(in srgb, var(--accent) 10%, transparent);
}
.more-toggle:enabled:hover {
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 18%, transparent);
}
.quote { margin: 0 6px; }
.quote span { flex: 1; }
.quote svg { flex-shrink: 0; }
.composer {
  gap: 8px; margin: 8px 4px 0; padding: 6px 6px 6px 12px; border-radius: 15px;
  border: 1px solid color-mix(in srgb, var(--accent) 18%, var(--border));
  background: color-mix(in srgb, var(--accent) 6%, transparent);
  transition: border-color .16s ease, background .16s ease;
}
.composer:focus-within {
  border-color: color-mix(in srgb, var(--accent) 56%, var(--border));
  background: color-mix(in srgb, var(--accent) 9%, transparent);
}
.composer textarea {
  flex: 1; border: 0; padding: 2px 0; margin: 0;
  background: transparent; box-shadow: none;
  font: inherit; line-height: 18px; height: 36px;
  min-width: 0; resize: none; outline: none; color: var(--text); caret-color: var(--accent);
  user-select: text; scrollbar-width: none;
}
.composer textarea::-webkit-scrollbar { display: none; }
.composer textarea::placeholder { color: var(--muted); }
footer { justify-content: center; gap: 10px; margin-top: 10px; font-size: 12px; }
footer button { padding: 3px 13px; min-height: 27px; }
.primary { color: var(--on-accent); background: var(--accent-gradient); box-shadow: 0 2px 7px var(--accent-glow); }
.primary:enabled:hover { color: var(--on-accent); background: var(--accent); }
.send { width: 30px; height: 30px; border-radius: 50%; flex-shrink: 0; }
.activity button { padding-inline: 5px; font-size: 12px; }
.activity button:first-child { min-width: 0; }
.activity button.primary { flex: none; }
.actions { gap: 6px; flex-wrap: wrap; margin-inline: 8px; }
.actions button { flex: 1; min-width: 0; padding: 7px 2px; border-radius: 50%; flex-direction: column; font-size: 12px; }
.actions span { max-width: 100%; }
.actions svg { color: var(--accent); }
.actions p { width: 100%; text-align: center; font-size: 12px; color: var(--muted); }
@keyframes rise { from { opacity: 0; translate: 0 4px; } to { opacity: 1; translate: 0; } }
@media (prefers-reduced-motion: reduce) { .pet-speech { animation: none; transition: none; } }
</style>
