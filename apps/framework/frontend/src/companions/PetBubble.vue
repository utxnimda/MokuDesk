<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { ArrowUp, ArrowUpRight, ChevronLeft, ChevronRight, Compass, CornerUpLeft, Footprints, Hand, Laptop, MessageCircle, Utensils, X } from '@lucide/vue';
import type { CompanionTransientAction } from './contracts';
import type { SmartAction, SmartPet } from './smart';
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
const side = ref<BubbleSide>('center');
const origin = computed(() => tailX[side.value] / 3 + '%');
let positionedId = '';
let previous: BubbleSide | undefined;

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
watch([display, () => notice.value?.id, () => props.dragging], reposition, { flush: 'post' });
onMounted(() => {
  reposition();
  window.addEventListener('resize', reposition);
});
onBeforeUnmount(() => window.removeEventListener('resize', reposition));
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
function open(view: Mode, id?: string) {
  if (!props.active) return;
  mode.value = view;
  if (view === 'chat') void nextTick(() => (editor.value ?? surface.value)?.focus({ preventScroll: true }));
  if (view === 'feed') selected.value = id || feed.value[0]?.id || '';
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
  mode.value = null;
  emit('dismiss');
}
watch(() => props.active, active => { if (!active) mode.value = null; });

// Opening a chat, browsing activities or choosing an action takes precedence
// over transient notifications. A new alert cannot interrupt typing.
const hovered = ref(false);
const focused = ref(false);
let timeout: ReturnType<typeof setTimeout> | undefined;
watch([display, () => notice.value?.id, hovered, focused], () => {
  clearTimeout(timeout);
  const n = notice.value;
  if (n && display.value === 'preview' && !hovered.value && !focused.value) {
    timeout = setTimeout(() => emit('smartAction', { type: 'later', id: n.id }), n.seconds * 1000);
  }
}, { immediate: true });
watch(display, value => { if (!value) hovered.value = focused.value = false; });

const pending = ref<{ id: string; topic: string; text: string; reference?: string }>();
const transportError = ref('');
const failure = computed(() => transportError.value || quick.value?.failure);
const busy = computed(() => !!pending.value || !!quick.value?.busy);
const canSend = computed(() => !busy.value && !!topic.value && !!draft.value.text.trim());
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
onBeforeUnmount(() => { clearTimeout(ackTimer); clearTimeout(timeout); });
</script>

<template>
  <section v-if="display" ref="surface" class="companion-bubble pet-speech" :data-mode="display" :data-shape="shape"
    :data-side="side" :style="{ '--tail-x': origin }" aria-label="伙伴气泡" tabindex="-1"
    @pointerenter="hovered = true" @pointerleave="hovered = false" @focusin="focused = true" @focusout="focused = false"
    @keydown.stop="onKey" @contextmenu.stop>
    <BubbleShape class="silhouette" :shape="shape" :side="side" />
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
      <p v-if="(display === 'chat' || display === 'feed') && !quick" class="content" role="status">
        正在同步伙伴… 若长时间未恢复，请检查智能陪伴设置。
      </p>
      <template v-else-if="display === 'chat' && quick">
        <p v-if="failure" class="content error" role="alert">{{ failure }}
          <button v-if="reference" aria-label="取消引用" @click="delete draft.reference">取消引用</button>
        </p>
        <div v-else-if="reference" class="quote">
          <CornerUpLeft :size="13" /><span class="truncate">{{ quoted }}</span>
          <button aria-label="取消引用" @click="delete draft.reference"><X :size="13" /></button>
        </div>
        <p v-else-if="quick.reply || busy" class="content" role="status">{{ quick.reply || (pending ? '发送中…' : '正在思考…') }}</p>
        <div class="composer">
          <textarea ref="editor" v-model="draft.text" aria-label="给伙伴发消息" rows="2" maxlength="4000"
            :placeholder="reference ? '回一句…' : '想聊点什么？'" title="Enter 发送，Shift + Enter 换行"></textarea>
          <button class="primary send" :disabled="!canSend" title="发送消息" aria-label="发送消息" @click="send"><ArrowUp :size="18" /></button>
        </div>
      </template>
      <template v-else-if="display === 'preview' && notice">
        <p class="content" role="status">{{ notice.text }}</p>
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
          <p class="content" aria-live="polite"><b>{{ entry.title }}</b>{{ entry.text }}</p>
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
  width: min(320px, calc(100% - 12px)); box-sizing: border-box; padding: 14px 26px 16px;
  pointer-events: auto; text-align: left; font-size: 13px; line-height: 19px;
  color: var(--text); border: 0; border-radius: 0; isolation: isolate;
  background: transparent; backdrop-filter: none; box-shadow: none;
  animation: rise .18s ease-out;
}
.silhouette {
  position: absolute; inset: 0; width: 100%; height: calc(100% * 170 / 146); z-index: -1;
  filter: drop-shadow(0 3px 4px color-mix(in srgb, var(--text) 13%, transparent));
}
.pet-speech[data-shape='cloud'] { padding-block: 18px 19px; }
.pet-speech[data-mode='status'], .pet-speech[data-mode='greeting'] {
  width: max-content; padding: 9px 16px; bottom: calc(var(--pet-size) + 43px);
}
.pet-speech[data-mode='greeting'] { pointer-events: none; }
header, footer, .activity, .quote, .actions, .composer, button {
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
header { gap: 3px; color: var(--accent); margin: 0 8px 5px 12px; }
header strong { margin: 0 auto 0 3px; color: var(--text); }
small, .quote { color: var(--muted); font-size: 12px; }
.content {
  max-height: 57px; overflow: auto; overscroll-behavior: contain; white-space: pre-wrap;
  overflow-wrap: anywhere; user-select: text; scrollbar-width: thin;
}
[data-mode='chat'] .content { max-height: 38px; }
.content.error { color: var(--error-text); }
.content b { display: block; }
.quote span { flex: 1; }
.quote svg { flex-shrink: 0; }
.composer { gap: 8px; border-top: 1px solid var(--border); margin: 7px 10px 0; padding-top: 7px; }
.composer:focus-within { border-color: var(--accent); }
textarea {
  flex: 1; border: 0; padding: 0; background: transparent; font: inherit; line-height: 18px; height: 36px;
  min-width: 0; resize: none; outline: none; color: var(--text); caret-color: var(--accent);
  user-select: text; scrollbar-width: thin;
}
textarea::placeholder { color: var(--muted); }
footer { justify-content: center; margin-top: 8px; font-size: 12px; }
footer button { padding: 1px 10px; }
.primary { color: var(--on-accent); background: var(--accent-gradient); box-shadow: 0 2px 7px var(--accent-glow); }
.primary:enabled:hover { color: var(--on-accent); background: var(--accent); }
.send { width: 30px; height: 30px; border-radius: 50%; }
.activity button { padding-inline: 5px; font-size: 12px; }
.activity button:first-child { min-width: 0; }
.activity button.primary { flex: none; }
.actions { gap: 6px; flex-wrap: wrap; margin-inline: 11px; }
.actions button { flex: 1; min-width: 0; padding: 7px 2px; border-radius: 50%; flex-direction: column; font-size: 12px; }
.actions span { max-width: 100%; }
.actions svg { color: var(--accent); }
.actions p { width: 100%; text-align: center; font-size: 12px; color: var(--muted); }
@keyframes rise { from { opacity: 0; translate: 0 4px; } to { opacity: 1; translate: 0; } }
@media (prefers-reduced-motion: reduce) { .pet-speech { animation: none; } }
</style>
