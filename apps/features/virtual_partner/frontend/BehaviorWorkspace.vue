<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import {
  Activity,
  Brain,
  Check,
  ChevronDown,
  Clock,
  Compass,
  LogIn,
  MessagesSquare,
  Moon,
  Play,
  Plus,
  RefreshCw,
  SearchCheck,
  ShieldCheck,
  Shuffle,
  SlidersHorizontal,
  Sparkles,
  Timer,
  Trash2,
  Zap,
} from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import BilibiliAccountPanel from './BilibiliAccountPanel.vue';
import AcfunAccountPanel from './AcfunAccountPanel.vue';
import type {
  AcfunAccountState,
  BehaviorPlan,
  BehaviorsState,
  BehaviorTriggerMode,
  BilibiliAccountState,
  PartnerIdentity,
} from './types';

interface Draft {
  enabled: boolean;
  autoEnabled: boolean;
  postToChat: boolean;
  triggerMode: BehaviorTriggerMode;
  intervalMinutes: number;
  randomMinMinutes: number;
  randomMaxMinutes: number;
  dailyTimes: string[];
  dailyLimit: number;
  timeInput: string;
}

const props = defineProps<{
  host: LimitedHost;
  identity: PartnerIdentity;
  behaviors: BehaviorsState;
  bilibiliAccount?: BilibiliAccountState | null;
  acfunAccount?: AcfunAccountState | null;
  chatBusy: boolean;
}>();

const emit = defineEmits<{
  behaviorsUpdated: [BehaviorsState];
  identityUpdated: [PartnerIdentity];
  bilibiliAccountUpdated: [BilibiliAccountState];
  acfunAccountUpdated: [AcfunAccountState];
  acfunPosted: [];
  behaviorTriggered: [];
  openSettings: [tab?: 'all' | 'profile' | 'bilibili' | 'acfun'];
}>();

const defaultBiliAccount: BilibiliAccountState = {
  loggedIn: false, mid: null, uname: '', defaultFavId: null, favFolderName: '', favFolders: [],
  autoActions: { autoLike: false, autoFav: false, autoComment: false, autoReply: false, autoInboxReply: false, replyQuota: 2, minScore: 4 },
};
const defaultAcfunAccount: AcfunAccountState = {
  loggedIn: false, uid: null, uname: '', level: 0, banana: 0, bananaGold: 0,
  autoActions: { autoBanana: false, bananaCount: 1, autoComment: false, autoReply: false, autoPost: false, replyQuota: 2, minScore: 4 },
};

const bili = computed(() => props.bilibiliAccount ?? defaultBiliAccount);
const acfun = computed(() => props.acfunAccount ?? defaultAcfunAccount);

// Inline platform login / interaction panel expansion
const expandedPlatform = ref<'bilibili' | 'acfun' | null>(null);
const platformHubEl = ref<HTMLElement | null>(null);

function togglePlatformPanel(target: 'bilibili' | 'acfun') {
  expandedPlatform.value = expandedPlatform.value === target ? null : target;
}

function focusPlatformLogin(target: 'bilibili' | 'acfun') {
  expandedPlatform.value = target;
  platformHubEl.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

const biliAutoSummary = computed(() => {
  const a = bili.value.autoActions;
  const tags: string[] = [];
  if (a.autoLike) tags.push('自动点赞');
  if (a.autoFav) tags.push('自动收藏');
  if (a.autoComment) tags.push('自动评论');
  if (a.autoReply) tags.push('热评回复');
  if (a.autoInboxReply) tags.push('收件箱回复');
  return tags;
});

const acfunAutoSummary = computed(() => {
  const a = acfun.value.autoActions;
  const tags: string[] = [];
  if (a.autoBanana) tags.push(`自动送 ${a.bananaCount} 蕉`);
  if (a.autoComment) tags.push('自动评论');
  if (a.autoReply) tags.push('自动回复');
  if (a.autoPost) tags.push('自动发帖');
  return tags;
});

// Behavior filter, accordion & global settings collapse
const filterGroup = ref<'all' | 'outing' | 'companion'>('all');
const globalOpen = ref(false);
const openConfigId = ref<string | null>(null);

const drafts = reactive<Record<string, Draft>>({});
const cardErrors = reactive<Record<string, string>>({});
const savingId = ref('');
const runningId = ref('');
const globalSaving = ref(false);
const error = ref('');
const notice = ref('');

const quietStart = ref(props.identity.quietStart);
const quietEnd = ref(props.identity.quietEnd);
const interests = ref<string[]>([...props.identity.interests]);
const customInterest = ref('');
const interestPresets = ['游戏', '动画', '音乐', '科技', '绘画', '美食', '摄影', '手作'];
const triggerModes: { mode: BehaviorTriggerMode; label: string; icon: typeof Timer }[] = [
  { mode: 'interval', label: '定时间隔', icon: Timer },
  { mode: 'daily', label: '定时时刻', icon: Clock },
  { mode: 'random', label: '随机触发', icon: Shuffle },
];
const dateFmt = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });

const items = computed(() => props.behaviors.items);
const choices = computed(() => [...new Set([...interestPresets, ...interests.value])]);

function isOutingBehavior(id: string): boolean {
  return id === 'bilibili_explore' || id === 'bilibili_inbox' || id === 'bilibili_followup' || id === 'acfun_explore';
}

function platformFor(id: string): 'bilibili' | 'acfun' | null {
  if (id === 'acfun_explore') return 'acfun';
  if (id === 'bilibili_explore' || id === 'bilibili_inbox' || id === 'bilibili_followup') return 'bilibili';
  return null;
}

const outingCount = computed(() => items.value.filter(i => isOutingBehavior(i.id)).length);
const companionCount = computed(() => items.value.filter(i => !isOutingBehavior(i.id)).length);
const filteredItems = computed(() => {
  if (filterGroup.value === 'outing') return items.value.filter(i => isOutingBehavior(i.id));
  if (filterGroup.value === 'companion') return items.value.filter(i => !isOutingBehavior(i.id));
  return items.value;
});

function toDraft(item: BehaviorPlan): Draft {
  return {
    enabled: item.enabled,
    autoEnabled: item.autoEnabled,
    postToChat: item.postToChat,
    triggerMode: item.triggerMode,
    intervalMinutes: item.intervalMinutes,
    randomMinMinutes: item.randomMinMinutes,
    randomMaxMinutes: item.randomMaxMinutes,
    dailyTimes: [...item.dailyTimes],
    dailyLimit: item.dailyLimit,
    timeInput: '',
  };
}

function isDirty(item: BehaviorPlan): boolean {
  const d = drafts[item.id];
  if (!d) return false;
  return (
    d.enabled !== item.enabled
    || d.autoEnabled !== item.autoEnabled
    || d.postToChat !== item.postToChat
    || d.triggerMode !== item.triggerMode
    || Number(d.intervalMinutes) !== item.intervalMinutes
    || Number(d.randomMinMinutes) !== item.randomMinMinutes
    || Number(d.randomMaxMinutes) !== item.randomMaxMinutes
    || Number(d.dailyLimit) !== item.dailyLimit
    || JSON.stringify(d.dailyTimes) !== JSON.stringify(item.dailyTimes)
  );
}

function scheduleLabel(item: BehaviorPlan): string {
  if (item.triggerMode === 'daily') return `定时 ${item.dailyTimes.join(' / ')}`;
  if (item.triggerMode === 'random') return `随机 ${item.randomMinMinutes}–${item.randomMaxMinutes} 分钟`;
  return `每 ${item.intervalMinutes} 分钟`;
}

watch(items, list => {
  for (const item of list) {
    if (!drafts[item.id] || !isDirty(item)) drafts[item.id] = toDraft(item);
  }
}, { immediate: true });

watch(() => props.identity, next => {
  quietStart.value = next.quietStart;
  quietEnd.value = next.quietEnd;
  interests.value = [...next.interests];
});

function iconFor(id: string) {
  if (id === 'bilibili_explore' || id === 'acfun_explore') return Compass;
  if (id === 'bilibili_inbox') return MessagesSquare;
  if (id === 'bilibili_followup') return SearchCheck;
  if (id === 'memory_consolidate') return Brain;
  return Sparkles;
}

function toggleInterest(term: string) {
  interests.value = interests.value.includes(term)
    ? interests.value.filter(t => t !== term)
    : interests.value.length < 10 ? [...interests.value, term] : interests.value;
}

function addCustomInterest() {
  const v = customInterest.value.trim();
  if (!v) return;
  if (!interests.value.includes(v) && interests.value.length < 10) interests.value = [...interests.value, v];
  customInterest.value = '';
}

async function saveGlobalSettings() {
  if (globalSaving.value) return;
  globalSaving.value = true;
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ identity: PartnerIdentity; behaviors: BehaviorsState }>('partner.behaviors.settings', {
      interests: [...interests.value],
      quietStart: quietStart.value,
      quietEnd: quietEnd.value,
    });
    emit('identityUpdated', res.identity);
    emit('behaviorsUpdated', res.behaviors);
    notice.value = '已保存免打扰时段与探索兴趣。';
    globalOpen.value = false;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    globalSaving.value = false;
  }
}

async function quickToggle(item: BehaviorPlan, patch: Partial<Pick<BehaviorPlan, 'enabled' | 'autoEnabled'>>) {
  if (savingId.value) return;
  savingId.value = item.id;
  cardErrors[item.id] = '';
  notice.value = '';
  const d = drafts[item.id] ?? toDraft(item);
  const nextEnabled = patch.enabled ?? d.enabled;
  const nextAuto = patch.autoEnabled ?? d.autoEnabled;
  try {
    const next = await props.host.callWorker<BehaviorsState>('partner.behaviors.configure', {
      id: item.id,
      enabled: Boolean(nextEnabled),
      autoEnabled: Boolean(nextEnabled && nextAuto),
      postToChat: Boolean(d.postToChat),
      triggerMode: d.triggerMode,
      intervalMinutes: Math.trunc(Number(d.intervalMinutes)),
      randomMinMinutes: Math.trunc(Number(d.randomMinMinutes)),
      randomMaxMinutes: Math.trunc(Number(d.randomMaxMinutes)),
      dailyTimes: [...d.dailyTimes],
      dailyLimit: Math.trunc(Number(d.dailyLimit)),
    });
    emit('behaviorsUpdated', next);
    const updated = next.items.find(i => i.id === item.id);
    if (updated) drafts[item.id] = toDraft(updated);
  } catch (cause) {
    cardErrors[item.id] = errorMessage(cause);
  } finally {
    savingId.value = '';
  }
}

async function saveBehavior(item: BehaviorPlan) {
  if (savingId.value) return;
  const d = drafts[item.id];
  if (!d) return;
  savingId.value = item.id;
  cardErrors[item.id] = '';
  notice.value = '';
  try {
    const next = await props.host.callWorker<BehaviorsState>('partner.behaviors.configure', {
      id: item.id,
      enabled: Boolean(d.enabled),
      autoEnabled: Boolean(d.autoEnabled),
      postToChat: Boolean(d.postToChat),
      triggerMode: d.triggerMode,
      intervalMinutes: Math.trunc(Number(d.intervalMinutes)),
      randomMinMinutes: Math.trunc(Number(d.randomMinMinutes)),
      randomMaxMinutes: Math.trunc(Number(d.randomMaxMinutes)),
      dailyTimes: [...d.dailyTimes],
      dailyLimit: Math.trunc(Number(d.dailyLimit)),
    });
    emit('behaviorsUpdated', next);
    const updated = next.items.find(i => i.id === item.id);
    if (updated) drafts[item.id] = toDraft(updated);
    notice.value = `已保存「${item.title}」的触发配置。`;
  } catch (cause) {
    cardErrors[item.id] = errorMessage(cause);
  } finally {
    savingId.value = '';
  }
}

function addTime(id: string, raw?: string) {
  const d = drafts[id];
  if (!d) return;
  const val = (raw ?? d.timeInput).trim();
  cardErrors[id] = '';
  if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(val)) {
    cardErrors[id] = '请输入 24 小时制时刻（如 09:30、20:00）。';
    return;
  }
  if (d.dailyTimes.includes(val) || d.dailyTimes.length >= 6) return;
  d.dailyTimes = [...d.dailyTimes, val].sort();
  if (!raw) d.timeInput = '';
}

function removeTime(id: string, slot: string) {
  const d = drafts[id];
  if (!d || d.dailyTimes.length <= 1) return;
  d.dailyTimes = d.dailyTimes.filter(t => t !== slot);
}

async function runNow(item: BehaviorPlan) {
  if (runningId.value || !item.enabled) return;
  runningId.value = item.id;
  cardErrors[item.id] = '';
  notice.value = '';
  try {
    const reqId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : `run-${Date.now()}`;
    const res = await props.host.callWorker<{ startedId: string | null; message: string; behaviors: BehaviorsState }>(
      'partner.behaviors.run',
      { id: item.id, requestId: reqId },
    );
    emit('behaviorsUpdated', res.behaviors);
    notice.value = `${item.title}：${res.message}`;
    if (res.startedId) emit('behaviorTriggered');
  } catch (cause) {
    cardErrors[item.id] = errorMessage(cause);
  } finally {
    runningId.value = '';
  }
}

async function refresh() {
  try {
    emit('behaviorsUpdated', await props.host.callWorker<BehaviorsState>('partner.behaviors.state', {}));
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}
</script>

<template>
  <section class="vp-page-scroll" aria-label="行为引擎与心跳调度">
    <div class="vp-page-inner">
      <header class="vp-page-head">
        <div>
          <h2><Zap :size="19" aria-hidden="true" />行为与外出配置</h2>
          <p class="vp-muted">优先在此登录 B 站 / AcFun 验证账号，再按需开关或展开调整每个自主行为的触发规则。</p>
        </div>
        <button type="button" class="vp-btn-outline vp-btn-sm" @click="refresh">
          <RefreshCw :size="13" />刷新状态
        </button>
      </header>

      <p v-if="error" class="vp-banner-error" role="alert">{{ error }}</p>
      <p v-else-if="notice" class="vp-notice-inline" role="status">{{ notice }}</p>

      <!-- 1. Priority Outing Platform Auth & Interaction Hub -->
      <section ref="platformHubEl" class="vp-section" aria-label="外出平台账号与验证">
        <div class="vp-section-head">
          <h3><ShieldCheck :size="15" />外出平台账号与验证</h3>
          <span class="vp-muted">凭证仅经本机 Windows DPAPI 加密保存，可在此原地扫码或 Cookie 登录</span>
        </div>

        <div class="vp-platform-grid">
          <!-- Bilibili Auth Card -->
          <article class="vp-card vp-platform-card" :class="{ active: expandedPlatform === 'bilibili', logged: bili.loggedIn }">
            <div class="vp-platform-head">
              <div class="vp-platform-meta">
                <div class="vp-platform-title-row">
                  <strong>B 站（Bilibili）</strong>
                  <span class="vp-chip" :class="{ accent: bili.loggedIn }">
                    {{ bili.loggedIn ? `已登录 · ${bili.uname}` : '未登录 · 仅匿名浏览' }}
                  </span>
                </div>
                <div v-if="bili.loggedIn" class="vp-platform-tags">
                  <span v-for="t in biliAutoSummary" :key="t" class="vp-chip">{{ t }}</span>
                  <span v-if="!biliAutoSummary.length" class="vp-muted">自动互动未勾选，可在卡片手动点赞/收藏/评论</span>
                </div>
                <p v-else class="vp-muted vp-platform-hint">登录后支持外出点赞、收藏到指定收藏夹、发评论与回复收件箱。</p>
              </div>
              <button
                type="button"
                :class="bili.loggedIn ? 'vp-btn-outline vp-btn-xs' : 'vp-btn-primary vp-btn-xs'"
                @click="togglePlatformPanel('bilibili')"
              >
                <LogIn v-if="!bili.loggedIn" :size="12" aria-hidden="true" />
                <SlidersHorizontal v-else :size="12" aria-hidden="true" />
                {{ expandedPlatform === 'bilibili' ? '收起' : bili.loggedIn ? '管理 / 自动互动' : '立即登录 B 站' }}
              </button>
            </div>
            <div v-if="expandedPlatform === 'bilibili'" class="vp-platform-drawer">
              <BilibiliAccountPanel
                :host="host"
                :account="bili"
                @updated="emit('bilibiliAccountUpdated', $event)"
              />
            </div>
          </article>

          <!-- AcFun Auth Card -->
          <article class="vp-card vp-platform-card" :class="{ active: expandedPlatform === 'acfun', logged: acfun.loggedIn }">
            <div class="vp-platform-head">
              <div class="vp-platform-meta">
                <div class="vp-platform-title-row">
                  <strong>AcFun（A 站）</strong>
                  <span class="vp-chip" :class="{ accent: acfun.loggedIn }">
                    {{ acfun.loggedIn ? `已登录 · ${acfun.uname} · ${acfun.banana} 蕉` : '未登录 · 仅匿名浏览' }}
                  </span>
                </div>
                <div v-if="acfun.loggedIn" class="vp-platform-tags">
                  <span v-for="t in acfunAutoSummary" :key="t" class="vp-chip">{{ t }}</span>
                  <span v-if="!acfunAutoSummary.length" class="vp-muted">自动互动未勾选，可展开快速发帖或卡片送香蕉</span>
                </div>
                <p v-else class="vp-muted vp-platform-hint">登录后支持外出送香蕉、合规评论回复以及发 AcFun 动态贴。</p>
              </div>
              <button
                type="button"
                :class="acfun.loggedIn ? 'vp-btn-outline vp-btn-xs' : 'vp-btn-primary vp-btn-xs'"
                @click="togglePlatformPanel('acfun')"
              >
                <LogIn v-if="!acfun.loggedIn" :size="12" aria-hidden="true" />
                <SlidersHorizontal v-else :size="12" aria-hidden="true" />
                {{ expandedPlatform === 'acfun' ? '收起' : acfun.loggedIn ? '发帖 / 自动互动' : '立即登录 AcFun' }}
              </button>
            </div>
            <div v-if="expandedPlatform === 'acfun'" class="vp-platform-drawer">
              <AcfunAccountPanel
                :host="host"
                :account="acfun"
                @updated="emit('acfunAccountUpdated', $event)"
                @posted="emit('acfunPosted')"
              />
            </div>
          </article>
        </div>
      </section>

      <!-- 2. Compact Collapsible Global Quiet Hours & Interests -->
      <section class="vp-card vp-global-bar" aria-label="免打扰与探索兴趣">
        <div class="vp-global-bar-head">
          <div class="vp-global-summary">
            <span class="vp-global-pill"><Moon :size="13" />免打扰 {{ quietStart }}–{{ quietEnd }}</span>
            <span v-if="behaviors.quietHoursActive" class="vp-chip accent">免打扰中</span>
            <span class="vp-global-pill"><Compass :size="13" />探索兴趣（{{ interests.length }}/10）</span>
            <span v-for="term in interests.slice(0, 4)" :key="term" class="vp-chip">{{ term }}</span>
            <span v-if="interests.length > 4" class="vp-muted">+{{ interests.length - 4 }}</span>
          </div>
          <button type="button" class="vp-ghost-sm" @click="globalOpen = !globalOpen">
            <SlidersHorizontal :size="12" />{{ globalOpen ? '收起全局规则' : '编辑全局规则' }}
          </button>
        </div>

        <div v-if="globalOpen" class="vp-global-settings vp-global-body">
          <div class="vp-global-col">
            <h4><Moon :size="14" />免打扰时段</h4>
            <p class="vp-muted">该时段内暂停全部自动心跳触发，仍可手动执行。</p>
            <div class="vp-quiet-row">
              <label class="vp-field-sm"><span>开始</span><input v-model="quietStart" type="time" aria-label="免打扰开始时间" /></label>
              <label class="vp-field-sm"><span>结束</span><input v-model="quietEnd" type="time" aria-label="免打扰结束时间" /></label>
            </div>
          </div>
          <div class="vp-global-col">
            <h4><Compass :size="14" />外出探索兴趣（B 站 / AcFun 共用 · {{ interests.length }}/10）</h4>
            <div class="vp-interest-pills">
              <button
                v-for="term in choices"
                :key="term"
                type="button"
                class="vp-pill-btn"
                :aria-pressed="interests.includes(term)"
                @click="toggleInterest(term)"
              ><Check v-if="interests.includes(term)" :size="12" />{{ term }}</button>
            </div>
            <div class="vp-inline-form">
              <input v-model="customInterest" type="text" maxlength="32" placeholder="添加自定义兴趣…" aria-label="自定义兴趣" @keydown.enter.prevent="addCustomInterest" />
              <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="!customInterest.trim()" @click="addCustomInterest"><Plus :size="13" />添加</button>
              <button type="button" class="vp-btn-primary vp-btn-sm vp-ml-auto" :disabled="globalSaving" @click="saveGlobalSettings">
                {{ globalSaving ? '保存中…' : '保存全局设置' }}
              </button>
            </div>
          </div>
        </div>
      </section>

      <!-- 3. Streamlined Accordion Behavior List -->
      <section class="vp-section" aria-label="自主行为列表">
        <div class="vp-section-head">
          <h3><Zap :size="15" />自主行为清单</h3>
          <div class="vp-filter-pills" role="group" aria-label="按类型筛选行为">
            <button type="button" class="vp-pill-btn" :aria-pressed="filterGroup === 'all'" @click="filterGroup = 'all'">全部 ({{ items.length }})</button>
            <button type="button" class="vp-pill-btn" :aria-pressed="filterGroup === 'outing'" @click="filterGroup = 'outing'">外出探索 ({{ outingCount }})</button>
            <button type="button" class="vp-pill-btn" :aria-pressed="filterGroup === 'companion'" @click="filterGroup = 'companion'">自主陪伴 ({{ companionCount }})</button>
          </div>
        </div>

        <div class="vp-beh-list">
          <article
            v-for="item in filteredItems"
            :key="item.id"
            class="vp-card vp-beh-row-card"
            :class="{ auto: item.enabled && item.autoEnabled, off: !item.enabled, open: openConfigId === item.id }"
          >
            <!-- Compact Always-Visible Header -->
            <div class="vp-beh-row-top">
              <div class="vp-beh-row-left">
                <input
                  type="checkbox"
                  class="vp-toggle-switch"
                  :aria-label="'启用行为：' + item.title"
                  :checked="item.enabled"
                  :disabled="savingId === item.id"
                  @change="quickToggle(item, { enabled: ($event.currentTarget as HTMLInputElement).checked })"
                />
                <span class="vp-beh-ico"><component :is="iconFor(item.id)" :size="15" /></span>
                <div class="vp-beh-title-wrap">
                  <div class="vp-beh-title-line">
                    <strong>{{ item.title }}</strong>
                    <span class="vp-chip" :class="{ accent: item.enabled && item.autoEnabled }">
                      {{ item.lastStatus === 'running' ? '执行中' : item.enabled ? (item.autoEnabled ? '自动中' : '仅手动') : '已停用' }}
                    </span>
                    <button
                      v-if="platformFor(item.id) === 'acfun' && !acfun.loggedIn"
                      type="button"
                      class="vp-auth-pill"
                      @click="focusPlatformLogin('acfun')"
                    >
                      <LogIn :size="11" />先登录 AcFun
                    </button>
                    <button
                      v-else-if="platformFor(item.id) === 'bilibili' && !bili.loggedIn"
                      type="button"
                      class="vp-auth-pill"
                      @click="focusPlatformLogin('bilibili')"
                    >
                      <LogIn :size="11" />先登录 B 站
                    </button>
                  </div>
                  <p class="vp-muted vp-beh-subline">{{ item.summary }}</p>
                </div>
              </div>

              <div class="vp-beh-row-ops">
                <button
                  type="button"
                  class="vp-btn-outline vp-btn-xs"
                  :disabled="!item.enabled || runningId === item.id || item.lastStatus === 'running' || chatBusy"
                  @click="runNow(item)"
                >
                  <Play :size="11" />{{ item.lastStatus === 'running' ? '运行中' : '执行' }}
                </button>
                <button
                  type="button"
                  class="vp-ghost-sm vp-config-toggle"
                  :aria-expanded="openConfigId === item.id"
                  @click="openConfigId = openConfigId === item.id ? null : item.id"
                >
                  <SlidersHorizontal :size="12" />
                  <span>{{ openConfigId === item.id ? '收起' : '配置' }}</span>
                  <ChevronDown :size="12" :class="{ 'vp-rotated': openConfigId === item.id }" />
                </button>
              </div>
            </div>

            <!-- Compact Status & Quick Auto Strip -->
            <div class="vp-beh-meta-strip">
              <label class="vp-check-sub">
                <input
                  type="checkbox"
                  :aria-label="'自动开关：' + item.title"
                  :checked="item.autoEnabled"
                  :disabled="!item.enabled || savingId === item.id"
                  @change="quickToggle(item, { autoEnabled: ($event.currentTarget as HTMLInputElement).checked })"
                />
                <span>自动触发</span>
              </label>
              <span class="vp-meta-dot">·</span>
              <span>{{ scheduleLabel(item) }}</span>
              <span class="vp-meta-dot">·</span>
              <span>今日 {{ item.attemptsToday }}/{{ item.dailyLimit }} 次</span>
              <template v-if="item.enabled && item.autoEnabled && item.nextAt">
                <span class="vp-meta-dot">·</span>
                <span>下次 {{ dateFmt.format(new Date(item.nextAt)) }}</span>
              </template>
              <span v-if="isDirty(item)" class="vp-chip accent vp-ml-auto">有未保存修改</span>
            </div>

            <!-- Expandable Detailed Config Drawer -->
            <div v-if="openConfigId === item.id && drafts[item.id]" class="vp-beh-drawer">
              <div v-if="platformFor(item.id) === 'acfun' && !acfun.loggedIn" class="vp-beh-account-bar">
                <span class="vp-muted">尚未登录 AcFun，当前外出只能浏览视频/文章；登录后可送香蕉、评论回复与发动态贴。</span>
                <button type="button" class="vp-btn-primary vp-btn-xs" @click="focusPlatformLogin('acfun')">
                  <LogIn :size="12" />去上方登录 AcFun
                </button>
              </div>
              <div v-else-if="platformFor(item.id) === 'bilibili' && !bili.loggedIn" class="vp-beh-account-bar">
                <span class="vp-muted">尚未登录 B 站，登录后可开启自动点赞、收藏、发表评论与收件箱回复。</span>
                <button type="button" class="vp-btn-primary vp-btn-xs" @click="focusPlatformLogin('bilibili')">
                  <LogIn :size="12" />去上方登录 B 站
                </button>
              </div>

              <div class="vp-beh-toggles">
                <label class="vp-check-sub">
                  <input v-model="drafts[item.id].autoEnabled" type="checkbox" :disabled="!drafts[item.id].enabled" />
                  <span>开启自动触发</span>
                </label>
                <label class="vp-check-sub">
                  <input v-model="drafts[item.id].postToChat" type="checkbox" :disabled="!drafts[item.id].enabled" />
                  <span>完成后发到对话框分享</span>
                </label>
              </div>

              <div class="vp-trigger-seg" role="group" :aria-label="item.title + '触发方式'">
                <button
                  v-for="opt in triggerModes"
                  :key="opt.mode"
                  type="button"
                  class="vp-seg-btn"
                  :aria-pressed="drafts[item.id].triggerMode === opt.mode"
                  :disabled="!drafts[item.id].enabled"
                  @click="drafts[item.id].triggerMode = opt.mode"
                ><component :is="opt.icon" :size="13" />{{ opt.label }}</button>
              </div>

              <div v-if="drafts[item.id].triggerMode === 'interval'" class="vp-beh-params">
                <label class="vp-field-sm">
                  <span>每隔（分钟）</span>
                  <input v-model.number="drafts[item.id].intervalMinutes" type="number" min="5" max="720" :disabled="!drafts[item.id].enabled" />
                </label>
                <div class="vp-presets">
                  <button v-for="m in [15, 30, 45, 60, 120]" :key="m" type="button" class="vp-ghost-sm" :disabled="!drafts[item.id].enabled" @click="drafts[item.id].intervalMinutes = m">{{ m }}分</button>
                </div>
              </div>

              <div v-else-if="drafts[item.id].triggerMode === 'daily'" class="vp-beh-params">
                <div class="vp-chips-wrap">
                  <span v-for="slot in drafts[item.id].dailyTimes" :key="slot" class="vp-chip">
                    <Clock :size="11" />{{ slot }}
                    <button type="button" class="vp-chip-x" :disabled="drafts[item.id].dailyTimes.length <= 1" @click="removeTime(item.id, slot)"><Trash2 :size="10" /></button>
                  </span>
                </div>
                <div class="vp-inline-form">
                  <input v-model="drafts[item.id].timeInput" type="time" :disabled="!drafts[item.id].enabled" />
                  <button type="button" class="vp-btn-outline vp-btn-xs" :disabled="!drafts[item.id].timeInput.trim()" @click="addTime(item.id)"><Plus :size="12" />添加</button>
                  <button v-for="p in ['09:00', '12:30', '20:00']" :key="p" type="button" class="vp-ghost-sm" :disabled="drafts[item.id].dailyTimes.includes(p)" @click="addTime(item.id, p)">+{{ p }}</button>
                </div>
              </div>

              <div v-else class="vp-beh-params">
                <div class="vp-rand-pair">
                  <label class="vp-field-sm"><span>最短（分钟）</span><input v-model.number="drafts[item.id].randomMinMinutes" type="number" min="5" max="719" :disabled="!drafts[item.id].enabled" /></label>
                  <label class="vp-field-sm"><span>最长（分钟）</span><input v-model.number="drafts[item.id].randomMaxMinutes" type="number" min="6" max="720" :disabled="!drafts[item.id].enabled" /></label>
                </div>
                <div class="vp-presets">
                  <button v-for="[a, b] in [[15, 45], [30, 90], [60, 180]]" :key="a" type="button" class="vp-ghost-sm" @click="drafts[item.id].randomMinMinutes = a; drafts[item.id].randomMaxMinutes = b">{{ a }}-{{ b }}分</button>
                </div>
              </div>

              <div class="vp-beh-save-row">
                <div class="vp-limit-box">
                  <label class="vp-field-sm">
                    <span>每日上限（1–200 次）</span>
                    <input v-model.number="drafts[item.id].dailyLimit" type="number" min="1" max="200" :disabled="!drafts[item.id].enabled" />
                  </label>
                  <div class="vp-presets">
                    <button
                      v-for="n in [30, 60, 100, 200]"
                      :key="n"
                      type="button"
                      class="vp-pill-btn"
                      :aria-pressed="drafts[item.id].dailyLimit === n"
                      :disabled="!drafts[item.id].enabled"
                      @click="drafts[item.id].dailyLimit = n"
                    >{{ n }}</button>
                  </div>
                </div>
                <button
                  type="button"
                  class="vp-btn-primary vp-btn-sm vp-ml-auto"
                  :disabled="savingId === item.id || !isDirty(item)"
                  @click="saveBehavior(item)"
                >{{ savingId === item.id ? '保存中…' : '保存配置' }}</button>
              </div>
            </div>

            <p v-if="cardErrors[item.id]" class="vp-error-inline" role="alert">{{ cardErrors[item.id] }}</p>
            <p v-else-if="item.lastMessage" class="vp-muted vp-beh-last-note">上次：{{ item.lastMessage }}</p>
          </article>
        </div>
      </section>

      <!-- 4. Heartbeat Activity Log -->
      <section class="vp-section" aria-label="行为执行轨迹">
        <div class="vp-section-head">
          <h3><Activity :size="15" />最近行为轨迹（{{ behaviors.logs.length }}）</h3>
        </div>
        <ul v-if="behaviors.logs.length" class="vp-log-list">
          <li v-for="log in behaviors.logs.slice(0, 12)" :key="log.id" class="vp-log-item">
            <span class="vp-chip" :class="{ accent: log.status === 'completed' }">{{ log.status }}</span>
            <strong>{{ log.behaviorTitle }}</strong>
            <span class="vp-muted">({{ log.triggerSource === 'auto' ? '自动心跳' : log.triggerSource === 'target' ? '指定目标' : '手动' }})</span>
            <span class="vp-log-msg">{{ log.message }}</span>
            <span class="vp-muted vp-ml-auto">{{ dateFmt.format(new Date(log.createdAt)) }}</span>
          </li>
        </ul>
        <p v-else class="vp-muted">尚未产生行为执行记录。</p>
      </section>
    </div>
  </section>
</template>
