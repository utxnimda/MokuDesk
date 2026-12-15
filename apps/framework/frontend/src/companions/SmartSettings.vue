<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { BellRing, EyeOff, MessageCircleHeart, Moon, Pause, Play, ShieldCheck, SlidersHorizontal } from '@lucide/vue';
import { smartKinds, smartPreset, type SmartKind, type SmartLevel, type SmartMode, type SmartSettings as Preferences } from './smart';
import BubbleShape from './BubbleShape.vue';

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
onMounted(() => { clock = setInterval(() => { now.value = Date.now(); }, 30_000); });
onUnmounted(() => clearInterval(clock));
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
function setLevel(kind: SmartKind, event: Event) {
  const value = (event.target as HTMLSelectElement).value;
  if (Object.hasOwn(levels, value)) change({ levels: { ...props.settings.levels, [kind]: value } });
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
          <select v-else aria-label="暂时静音" @change="mute(Number(($event.target as HTMLSelectElement).value))">
            <option value="" disabled selected>暂时静音</option>
            <option value="30">30 分钟</option><option value="60">1 小时</option><option value="-1">至明天</option>
          </select>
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
          <BubbleShape v-else :shape="shape.id" />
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
      <details>
        <summary><SlidersHorizontal :size="15" />按活动调整反馈</summary>
        <div class="choices">
          <label v-for="key in smartKinds" :key="key">
            {{ kinds[key] }}
            <select :aria-label="kinds[key]" :value="settings.levels[key]" @change="setLevel(key, $event)">
              <option v-for="(label, level) in levels" :key="level" :value="level">{{ label }}</option>
            </select>
          </label>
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
.preview strong, .check, .modes, .quick-actions, .sources, .choices label { display: flex; gap: 8px; align-items: center; }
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
details { border-top: 1px solid var(--border); }
details[open] { padding-bottom: 15px; }
summary { display: flex; align-items: center; gap: 8px; padding: 12px 0; font-weight: 600; cursor: pointer; }
summary svg, .preview svg { color: var(--accent); }
summary::after { content: ''; width: 6px; height: 6px; margin-right: 5px; margin-left: auto; border: solid var(--muted); border-width: 0 1.5px 1.5px 0; transform: rotate(45deg); }
details[open] summary::after { transform: rotate(225deg); }
.choices { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 222px), 1fr)); gap: 8px 22px; margin-bottom: 10px; }
.choices label { justify-content: space-between; }
select, input[type=number] { padding: 5px 8px; background: var(--surface); color: var(--text); border: 1px solid var(--control-border); border-radius: 7px; min-height: 31px; }
select { min-width: 106px; cursor: pointer; }
option { color: var(--text); background: var(--bg); }
select:hover, input[type=number]:hover { border-color: var(--accent); }
.duration input { width: 68px; margin-left: auto; }
.sources { gap: 15px; margin-top: 12px; flex-wrap: wrap; }
.check { margin-top: 10px; cursor: pointer; }
.sources .check { margin-top: 0; }
.check input { margin: 0; width: 15px; height: 15px; accent-color: var(--accent); cursor: pointer; }
@container (width > 705px) { .choices { grid-template-columns: repeat(2, 1fr); } }
</style>
