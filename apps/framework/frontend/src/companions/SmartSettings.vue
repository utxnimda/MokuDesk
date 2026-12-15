<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { BellRing, Eye, EyeOff, Layers, MessageCircleHeart, Moon, Pause, Play, ShieldCheck, SlidersHorizontal } from '@lucide/vue';
import {
  CHAT_OPACITY_MAX, CHAT_OPACITY_MIN, clampChatOpacity, smartKinds, smartPreset,
  type SmartKind, type SmartLevel, type SmartMode, type SmartSettings as Preferences,
} from './smart';
import BubbleShape from './BubbleShape.vue';
import LumenSelect from '../components/LumenSelect.vue';

const props = defineProps<{ settings: Preferences; summary: string; busy: boolean; failure: string }>();
const emit = defineEmits<{ save: [settings: Preferences]; preview: [] }>();
const modes = [
  { id: 'quiet', label: '安静', hint: '只留必要角标，方便专心工作。' },
  { id: 'daily', label: '日常', hint: '有消息再弹气泡，浏览时只显示状态。' },
  { id: 'bubbles', label: '头像气泡', hint: '对话、互动回执和外出都在头像旁冒泡，独立小窗手动展开。' },
  { id: 'active', label: '活跃', hint: '新对话直接展开小窗，见闻和进展也更醒目。' },
] as const;
const shapes = [
  { id: 'auto', label: '随内容切换' },
  { id: 'dialogue', label: '弯尾对白' },
  { id: 'cloud', label: '云朵心语' },
  { id: 'round', label: '短尾圆泡' },
] as const;
const layouts = [
  { id: 'expanded', label: '大泡直读', hint: '宽幅不规则大泡一次显示约 9 行正文，配极细悬浮滚动条。' },
  { id: 'expandable', label: '双态展开', hint: '默认 3 行轻巧气泡无滚动条，内容较长时可原地点击「展开全部」。' },
  { id: 'summary', label: '摘要跳小窗', hint: '固定 3 行摘要不滚动，点正文或「查看全文」直接弹出独立对话小窗。' },
] as const;
const levels: Record<SmartLevel, string> = {
  record: '仅记录', status: '动作 / 状态', badge: '角标', bubble: '气泡', panel: '小窗',
};
const levelOptions = Object.entries(levels).map(([value, label]) => ({ value, label }));
const muteOptions = [
  { value: '30', label: '30 分钟' },
  { value: '60', label: '1 小时' },
  { value: '-1', label: '至明天' },
];
const kinds: Record<SmartKind, string> = {
  proactive: '主动搭话', reply: '对话回答', assigned: '交办结果', outing: '外出与浏览', share: '带回见闻',
  receipt: '消息与互动回执', draft: '待处理草稿', thought: '追查念头', memory: '整理记忆', error: '需要处理的异常',
};
const sources = { bilibili: 'B 站', acfun: 'AcFun' };
const mode = computed(() => modes.find(({ id }) => {
  const preset = smartPreset(id);
  return smartKinds.every(kind => preset[kind] === props.settings.levels[kind]);
}));
const layout = computed(() => layouts.find(({ id }) => id === (props.settings.bubbleLayout ?? 'expanded')) ?? layouts[0]);
const confirming = ref(false);
const now = ref(Date.now());
let clock: ReturnType<typeof setInterval>;

const draggingChatOpacity = ref(false);
const draftChatOpacity = ref(clampChatOpacity(props.settings.chatOpacity));
watch(() => props.settings.chatOpacity, value => {
  if (!draggingChatOpacity.value) draftChatOpacity.value = clampChatOpacity(value);
});
const chatFrosted = computed(() => Boolean(props.settings.chatFrosted));
const chatOpacityPct = computed(() =>
  ((draftChatOpacity.value - CHAT_OPACITY_MIN) / (CHAT_OPACITY_MAX - CHAT_OPACITY_MIN)) * 100,
);
let opacityTimer: ReturnType<typeof setTimeout> | undefined;

onMounted(() => { clock = setInterval(() => { now.value = Date.now(); }, 30_000); });
onUnmounted(() => {
  clearInterval(clock);
  if (opacityTimer) clearTimeout(opacityTimer);
});
const muted = computed(() => props.settings.muteUntil > now.value);
const mutedUntil = computed(() => new Date(props.settings.muteUntil).toLocaleString('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
}));
watch(() => props.settings.enabled, () => { confirming.value = false; });

function change(patch: Partial<Preferences>) {
  if (!props.busy) emit('save', { ...props.settings, ...patch });
}
function toggle() {
  if (props.settings.enabled) change({ enabled: false });
  else {
    confirming.value = true;
    emit('preview');
  }
}
function applyPreset(mode: SmartMode) {
  change({ levels: smartPreset(mode) });
}
function setLevel(kind: SmartKind, value: string) {
  if (Object.hasOwn(levels, value)) change({ levels: { ...props.settings.levels, [kind]: value as SmartLevel } });
}
function setNumber(key: 'bubbleSeconds' | 'intervalMinutes', event: Event) {
  const input = event.target as HTMLInputElement;
  if (input.validity.valid && Number.isInteger(input.valueAsNumber)) change({ [key]: input.valueAsNumber });
  input.value = String(props.settings[key]);
}
function mute(minutes: number) {
  now.value = Date.now();
  const until = minutes < 0 ? new Date().setHours(24, 0, 0, 0) : minutes > 0 ? now.value + minutes * 60_000 : 0;
  change({ muteUntil: until });
}
function toggleSource(id: string) {
  const excluded = props.settings.mutedSources;
  change({ mutedSources: excluded.includes(id) ? excluded.filter(key => key !== id) : [...excluded, id] });
}
function onChatOpacityInput(event: Event) {
  draggingChatOpacity.value = true;
  const next = clampChatOpacity(Number((event.target as HTMLInputElement).value));
  draftChatOpacity.value = next;
  if (opacityTimer) return;
  opacityTimer = setTimeout(() => {
    opacityTimer = undefined;
    change({ chatOpacity: draftChatOpacity.value });
  }, 110);
}
function onChatOpacityCommit(event: Event) {
  draggingChatOpacity.value = false;
  if (opacityTimer) { clearTimeout(opacityTimer); opacityTimer = undefined; }
  const next = clampChatOpacity(Number((event.target as HTMLInputElement).value));
  draftChatOpacity.value = next;
  change({ chatOpacity: next });
}
function toggleChatFrosted(event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  change({ chatFrosted: checked });
}
</script>

<template>
  <section class="panel smart-settings" aria-label="智能陪伴" :aria-busy="busy">
    <div class="panel-heading">
      <div class="panel-title">
        <MessageCircleHeart :size="17" /><h3>智能陪伴</h3>
        <span class="chip">{{ settings.enabled ? (settings.paused ? '自动行为已暂停' : '已开启') : '由虚拟伙伴提供' }}</span>
      </div>
      <input class="switch" type="checkbox" aria-label="智能陪伴" :checked="settings.enabled"
        :disabled="busy || confirming" @click.prevent="toggle" />
    </div>
    <p class="panel-description">
      伙伴会按已有配置在后台活动。开启独立桌面悬浮宠物后，点头像就能在气泡里聊天，悬停可选互动或查看外出见闻。右键可打开独立小窗。
    </p>
    <div v-if="failure" class="alert alert-error" role="alert">{{ failure }}</div>
    <slot />
    <div v-if="confirming && !settings.enabled" class="preview">
      <strong><ShieldCheck :size="16" />开启前，先看看伙伴会做什么</strong>
      <p role="status">{{ busy ? '正在读取自动行为…' : summary || '暂时无法读取活动概要，请重试。' }}</p>
      <p>自动活动可能使用网络和模型额度。原有账号授权、互动权限、免打扰时段和每日限额继续生效。</p>
      <div class="button-row">
        <button v-if="failure || !summary" type="button" class="button button-secondary" :disabled="busy" @click="emit('preview')">重新读取</button>
        <button v-else type="button" class="button button-primary" :disabled="busy" @click="change({ enabled: true })">确认开启</button>
        <button type="button" class="button button-quiet" @click="confirming = false">取消</button>
      </div>
    </div>
    <fieldset v-if="settings.enabled" :disabled="busy">
      <div class="quick-actions">
        <span>{{ muted ? '已静音至 ' + mutedUntil : '静音期间，自动活动照常进行' }}</span>
        <div class="button-row">
          <button type="button" class="button button-secondary button-small" @click="change({ paused: !settings.paused })">
            <Play v-if="settings.paused" :size="13" /><Pause v-else :size="13" />
            {{ settings.paused ? '继续自动行为' : '暂停自动行为' }}
          </button>
          <button v-if="muted" type="button" class="button button-secondary button-small" @click="mute(0)">恢复提醒</button>
          <LumenSelect
            v-else
            size="sm"
            align="right"
            model-value=""
            placeholder="暂时静音"
            aria-label="暂时静音"
            :options="muteOptions"
            :disabled="busy"
            @update:model-value="mute(Number($event))"
          />
        </div>
      </div>
      <div class="modes" role="group" aria-label="陪伴模式">
        <button v-for="item in modes" :key="item.id" type="button" :aria-pressed="item.id === mode?.id" @click="applyPreset(item.id)">
          {{ item.label }}
        </button>
        <span v-if="!mode" class="chip">自定义</span>
        <small>{{ mode?.hint || '已自定义提醒。选择预设会替换下面的十项反馈方式。' }}</small>
      </div>
      <div class="shapes" role="group" aria-label="气泡外观">
        <strong>气泡外观</strong>
        <button v-for="shape in shapes" :key="shape.id" type="button"
          :aria-pressed="(settings.bubbleStyle ?? 'auto') === shape.id" @click="change({ bubbleStyle: shape.id })">
          <MessageCircleHeart v-if="shape.id === 'auto'" :size="19" />
          <BubbleShape v-else :shape="shape.id" :opacity="draftChatOpacity" :frosted="chatFrosted" />
          {{ shape.label }}
        </button>
      </div>
      <div class="layouts" role="group" aria-label="气泡阅读方式">
        <strong>气泡阅读</strong>
        <button v-for="item in layouts" :key="item.id" type="button"
          :aria-pressed="(settings.bubbleLayout ?? 'expanded') === item.id" @click="change({ bubbleLayout: item.id })">
          {{ item.label }}
        </button>
        <small>{{ layout.hint }}</small>
      </div>

      <!-- Desktop Chat Bar Transparency & Frosted Glass (Non-Mutually-Exclusive) -->
      <div class="chat-surface-card" role="group" aria-label="桌面聊天栏透明与磨砂">
        <div class="chat-surface-head">
          <div class="chat-surface-title">
            <strong><Layers :size="14" />桌面聊天栏透明与磨砂</strong>
            <span class="chip">气泡 + 独立小窗同步 · 不互斥</span>
          </div>
        </div>

        <label class="chat-frost-row">
          <span>
            <strong>启用磨砂玻璃质感</strong>
            <small>独立桌面小窗启用 Windows 原生毛玻璃实时模糊底层桌面，冒泡气泡叠加晶透磨砂高光；可与任意不透明度自由叠加。</small>
          </span>
          <input
            type="checkbox"
            class="switch"
            aria-label="聊天栏磨砂玻璃"
            :checked="chatFrosted"
            :disabled="busy"
            @change="toggleChatFrosted"
          />
        </label>

        <div class="chat-opacity-row">
          <div class="chat-opacity-label">
            <strong><Eye :size="13" />聊天栏不透明度</strong>
            <span class="opacity-badge">{{ draftChatOpacity }}%</span>
          </div>
          <div class="chat-opacity-slider-wrap">
            <span class="opacity-bound" aria-hidden="true">{{ CHAT_OPACITY_MIN }}%</span>
            <input
              type="range"
              class="chat-opacity-range"
              aria-label="聊天栏不透明度"
              :min="CHAT_OPACITY_MIN"
              :max="CHAT_OPACITY_MAX"
              step="1"
              :value="draftChatOpacity"
              :disabled="busy"
              :style="{ '--slider-pct': chatOpacityPct + '%' }"
              @input="onChatOpacityInput"
              @change="onChatOpacityCommit"
            />
            <span class="opacity-bound" aria-hidden="true">{{ CHAT_OPACITY_MAX }}%</span>
          </div>
          <small>仅调节背景底板透明度，正文与输入框保持高对比清晰可读；独立小窗支持拖曳四边/四角自由调整大小并自动记忆尺寸。</small>
        </div>
      </div>

      <details>
        <summary><SlidersHorizontal :size="15" />按活动调整反馈</summary>
        <div class="choices">
          <div v-for="key in smartKinds" :key="key" class="choice-row">
            <span>{{ kinds[key] }}</span>
            <LumenSelect
              size="sm"
              align="right"
              class="channel-select"
              :aria-label="kinds[key]"
              :model-value="settings.levels[key]"
              :options="levelOptions"
              :disabled="busy"
              @update:model-value="setLevel(key, $event)"
            />
          </div>
        </div>
        <label class="check">
          <input type="checkbox" :checked="settings.unshared" @change="change({ unshared: !settings.unshared })" />
          未分享到聊天的见闻，也在桌面提醒
        </label>
        <div class="sources" role="group" aria-label="按来源静音">
          <span>静音来源</span>
          <label v-for="(name, id) in sources" :key="id" class="check">
            <input type="checkbox" :checked="settings.mutedSources.includes(id)" @change="toggleSource(id)" />{{ name }}
          </label>
        </div>
      </details>
      <details>
        <summary><Moon :size="15" />打扰频率与隐私</summary>
        <div class="choices duration">
          <label><BellRing :size="14" />气泡停留
            <input type="number" min="3" max="60" required :value="settings.bubbleSeconds" aria-label="气泡停留秒数" @change="setNumber('bubbleSeconds', $event)" />秒
          </label>
          <label>自动提醒间隔
            <input type="number" min="0" max="120" required :value="settings.intervalMinutes" aria-label="自动提醒间隔分钟数" @change="setNumber('intervalMinutes', $event)" />分钟
          </label>
        </div>
        <small>气泡可停留 3 至 60 秒。自动提醒间隔可设为 0 至 120 分钟，设为 0 时不限频。</small>
        <label class="check">
          <input type="checkbox" :checked="settings.fullscreen" @change="change({ fullscreen: !settings.fullscreen })" />
          全屏游戏或应用中暂停桌面提醒
        </label>
        <label class="check">
          <input type="checkbox" :checked="settings.privacy" @change="change({ privacy: !settings.privacy })" />
          <EyeOff :size="14" />隐藏消息预览，自动小窗改为角标
        </label>
      </details>
    </fieldset>
  </section>
</template>

<style scoped>
.smart-settings { container-type: inline-size; font-size: 12px; line-height: 1.6; }
.panel-heading { margin-bottom: 9px; }
.panel-title { flex-wrap: wrap; }
.panel-description { margin-bottom: 0; }
.chip { color: var(--accent-hover); background: var(--accent-soft); padding: 2px 9px; font-size: 11px; border-radius: 12px; }
.preview { padding: 15px; margin-top: 16px; background: var(--surface-soft); border: 1px solid var(--control-border); border-radius: 12px; display: grid; gap: 10px; }
.preview strong, .check, .modes, .quick-actions, .sources, .choices label, .choice-row { display: flex; gap: 8px; align-items: center; }
.preview strong { font-size: 13px; }
.preview p { white-space: pre-line; overflow-wrap: anywhere; color: var(--muted); }
fieldset { border: 0; min-width: 0; padding: 0; margin: 16px 0 0; }
.quick-actions { justify-content: space-between; flex-wrap: wrap; color: var(--muted); }
.button-small { font-size: 12px; }
.modes { flex-wrap: wrap; padding: 11px; background: var(--surface-soft); border: 1px solid var(--border); border-radius: 12px; margin: 12px 0; }
.modes button { padding: 5px 14px; border-radius: 7px; border: 1px solid transparent; color: var(--muted); background: transparent; }
.modes button:hover { border-color: var(--control-border); }
.modes button[aria-pressed=true] { color: var(--on-accent); font-weight: 600; background: var(--accent-gradient); box-shadow: 0 4px 12px var(--accent-glow); }
small { color: var(--muted); font-size: 12px; }
.shapes { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; margin: 14px 0; }
.shapes strong, .layouts strong { margin-right: 5px; }
.shapes button, .layouts button {
  display: flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 12px;
  color: var(--text); background: var(--surface-soft); border: 1px solid var(--control-border);
}
.shapes button:hover, .shapes button[aria-pressed=true],
.layouts button:hover, .layouts button[aria-pressed=true] { border-color: var(--accent); background: var(--accent-soft); }
.shapes button[aria-pressed=true], .layouts button[aria-pressed=true] { font-weight: 600; }
.layouts { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; margin: 0 0 14px; }
.layouts small { flex-basis: 100%; margin-top: 2px; }
.shapes svg { width: 35px; height: 23px; color: var(--accent); }
.shapes svg:not(.lucide) { --edge: var(--accent); }

.chat-surface-card {
  display: flex; flex-direction: column; gap: 12px;
  margin: 0 0 16px; padding: 13px 15px; border-radius: 12px;
  background: var(--surface-soft); border: 1px solid var(--border);
}
.chat-surface-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.chat-surface-title { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 7px; }
.chat-surface-title strong { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--text); }
.chat-surface-title strong svg { color: var(--accent); }
.chat-frost-row {
  display: flex; align-items: center; justify-content: space-between; gap: 14px;
  padding: 10px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--surface);
  cursor: pointer;
}
.chat-frost-row > span { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.chat-frost-row strong { font-size: 12.5px; color: var(--text); }
.chat-opacity-row { display: flex; flex-direction: column; gap: 6px; }
.chat-opacity-label { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.chat-opacity-label strong { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text); }
.chat-opacity-label strong svg { color: var(--accent); }
.opacity-badge {
  font-size: 11.5px; font-weight: 650; font-variant-numeric: tabular-nums;
  color: var(--accent); padding: 2px 8px; border-radius: 999px;
  background: var(--accent-soft); border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent);
}
.chat-opacity-slider-wrap { display: flex; align-items: center; gap: 10px; }
.opacity-bound { font-size: 11px; color: var(--muted); font-variant-numeric: tabular-nums; user-select: none; }
.chat-opacity-range {
  -webkit-appearance: none; appearance: none; flex: 1; min-width: 120px; height: 6px; border-radius: 999px; cursor: pointer; outline: none;
  background: linear-gradient(90deg, var(--accent) 0%, var(--accent) var(--slider-pct, 100%), var(--border) var(--slider-pct, 100%), var(--border) 100%);
}
.chat-opacity-range::-webkit-slider-thumb {
  -webkit-appearance: none; appearance: none; width: 16px; height: 16px; border-radius: 50%;
  background: #ffffff; border: 2.5px solid var(--accent); box-shadow: 0 2px 8px var(--accent-glow);
}

details { border-top: 1px solid var(--border); }
details[open] { padding-bottom: 15px; }
summary { display: flex; align-items: center; gap: 8px; padding: 12px 0; font-weight: 600; cursor: pointer; }
summary svg, .preview svg { color: var(--accent); }
summary::after { content: ''; width: 6px; height: 6px; margin-right: 5px; margin-left: auto; border: solid var(--muted); border-width: 0 1.5px 1.5px 0; transform: rotate(45deg); }
details[open] summary::after { transform: rotate(225deg); }
.choices { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 222px), 1fr)); gap: 8px 22px; margin-bottom: 10px; }
.choices label, .choice-row { justify-content: space-between; }
.channel-select { min-width: 118px; }
input[type=number] { padding: 5px 8px; background: var(--surface); color: var(--text); border: 1px solid var(--control-border); border-radius: 7px; min-height: 31px; }
input[type=number]:hover { border-color: var(--accent); }
.duration input { width: 68px; margin-left: auto; }
.sources { gap: 15px; margin-top: 12px; flex-wrap: wrap; }
.check { margin-top: 10px; cursor: pointer; }
.sources .check { margin-top: 0; }
.check input { margin: 0; width: 15px; height: 15px; accent-color: var(--accent); cursor: pointer; }
@container (width > 705px) { .choices { grid-template-columns: repeat(2, 1fr); } }
</style>
