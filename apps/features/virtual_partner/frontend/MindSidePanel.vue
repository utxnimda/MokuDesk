<script setup lang="ts">
import { computed, ref } from 'vue';
import { Brain, Compass, MessagesSquare, Play, RefreshCw, SearchCheck, SlidersHorizontal, Sparkles, UserCheck, X, Zap } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import type { AcfunAccountState, BehaviorPlan, BehaviorsState, BilibiliAccountState, PartnerIdentity, SemanticFact } from './types';

const props = defineProps<{
  host: LimitedHost;
  identity: PartnerIdentity;
  behaviors: BehaviorsState;
  recentFacts: SemanticFact[];
  bilibiliAccount?: BilibiliAccountState | null;
  acfunAccount?: AcfunAccountState | null;
  chatBusy: boolean;
  embedded?: boolean;
}>();

const emit = defineEmits<{
  behaviorsUpdated: [BehaviorsState];
  behaviorTriggered: [];
  openFullBehaviors: [];
  openMemory: [];
  openSettings: [tab?: 'all' | 'profile' | 'bilibili' | 'acfun'];
  close: [];
}>();

const savingId = ref('');
const runningId = ref('');
const error = ref('');
const notice = ref('');

const dateFmt = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const activeAutoCount = computed(() => props.behaviors.activeAutoCount);

function iconFor(id: string) {
  if (id === 'bilibili_explore' || id === 'acfun_explore') return Compass;
  if (id === 'bilibili_inbox') return MessagesSquare;
  if (id === 'bilibili_followup') return SearchCheck;
  if (id === 'memory_consolidate') return Brain;
  return Sparkles;
}

function triggerBadge(item: BehaviorPlan): string {
  if (item.triggerMode === 'daily') return `定时 ${item.dailyTimes.join(' / ')}`;
  if (item.triggerMode === 'random') return `随机 ${item.randomMinMinutes}-${item.randomMaxMinutes}分`;
  return `每 ${item.intervalMinutes} 分钟`;
}

async function quickConfigure(item: BehaviorPlan, patch: Partial<Pick<BehaviorPlan, 'enabled' | 'autoEnabled' | 'postToChat'>>) {
  if (savingId.value) return;
  savingId.value = item.id;
  error.value = '';
  notice.value = '';
  try {
    const next = await props.host.callWorker<BehaviorsState>('partner.behaviors.configure', {
      id: item.id,
      enabled: patch.enabled ?? item.enabled,
      autoEnabled: patch.autoEnabled ?? item.autoEnabled,
      postToChat: patch.postToChat ?? item.postToChat,
      triggerMode: item.triggerMode,
      intervalMinutes: item.intervalMinutes,
      randomMinMinutes: item.randomMinMinutes,
      randomMaxMinutes: item.randomMaxMinutes,
      dailyTimes: [...item.dailyTimes],
      dailyLimit: item.dailyLimit,
    });
    emit('behaviorsUpdated', next);
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    savingId.value = '';
  }
}

async function runNow(item: BehaviorPlan) {
  if (runningId.value || !item.enabled) return;
  runningId.value = item.id;
  error.value = '';
  notice.value = '';
  try {
    const reqId = (typeof crypto !== 'undefined' && crypto.randomUUID)
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    const res = await props.host.callWorker<{ startedId: string | null; message: string; behaviors: BehaviorsState }>(
      'partner.behaviors.run',
      { id: item.id, requestId: reqId },
    );
    emit('behaviorsUpdated', res.behaviors);
    notice.value = `${item.title}：${res.message}`;
    if (res.startedId) emit('behaviorTriggered');
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    runningId.value = '';
  }
}

async function refreshState() {
  try {
    const next = await props.host.callWorker<BehaviorsState>('partner.behaviors.state', {});
    emit('behaviorsUpdated', next);
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}
</script>

<template>
  <aside class="vp-side-panel" :class="{ embedded }" aria-label="自主行为与实时心智面板">
    <header v-if="!embedded" class="vp-side-head">
      <div class="vp-side-title">
        <Zap :size="15" aria-hidden="true" />
        <h3>自主行为 & 心智</h3>
        <span class="vp-chip" :class="{ accent: activeAutoCount > 0 }">{{ activeAutoCount }} 自动</span>
      </div>
      <div class="vp-side-tools">
        <button type="button" class="vp-icon-btn" title="刷新行为状态" aria-label="刷新行为状态" @click="refreshState">
          <RefreshCw :size="14" />
        </button>
        <button type="button" class="vp-icon-btn" title="进入完整行为引擎设置" aria-label="进入完整行为引擎设置" @click="emit('openFullBehaviors')">
          <SlidersHorizontal :size="14" />
        </button>
        <button type="button" class="vp-icon-btn" title="收起右侧分栏" aria-label="收起右侧分栏" @click="emit('close')">
          <X :size="15" />
        </button>
      </div>
    </header>

    <div class="vp-side-body">
      <section class="vp-mind-card" aria-label="伙伴当前心智状态">
        <div class="vp-mind-row">
          <span class="vp-mind-label">心情</span>
          <strong>{{ identity.mood }}</strong>
          <span class="vp-mind-label vp-mind-gap">精力</span>
          <div class="vp-energy-bar" :title="'精力 ' + identity.energy + '/100'">
            <span class="vp-energy-fill" :style="{ width: identity.energy + '%' }"></span>
          </div>
          <small class="vp-muted">{{ identity.energy }}</small>
        </div>
        <p v-if="identity.focus" class="vp-mind-focus">近期惦记：{{ identity.focus }}</p>
        <p v-if="behaviors.quietHoursActive" class="vp-muted">当前处于免打扰时段（{{ behaviors.quietStart }}–{{ behaviors.quietEnd }}）</p>
      </section>

      <p v-if="error" class="vp-error-inline" role="alert">{{ error }}</p>
      <p v-else-if="notice" class="vp-notice-inline" role="status">{{ notice }}</p>

      <section class="vp-side-section" aria-label="自主行为快捷开关">
        <div class="vp-side-section-head">
          <h4>行为勾选项</h4>
          <button type="button" class="vp-ghost-sm" @click="emit('openFullBehaviors')">配置定时/随机</button>
        </div>
        <div class="vp-mini-behaviors">
          <article
            v-for="item in behaviors.items"
            :key="item.id"
            class="vp-mini-behavior"
            :class="{ active: item.enabled && item.autoEnabled, off: !item.enabled }"
          >
            <div class="vp-mini-behavior-top">
              <label class="vp-check-label">
                <input
                  type="checkbox"
                  :aria-label="'允许行为：' + item.title"
                  :checked="item.enabled"
                  :disabled="savingId === item.id"
                  @change="quickConfigure(item, { enabled: ($event.currentTarget as HTMLInputElement).checked })"
                />
                <component :is="iconFor(item.id)" :size="14" class="vp-accent-ico" aria-hidden="true" />
                <strong>{{ item.title }}</strong>
              </label>
              <button
                type="button"
                class="vp-btn-outline vp-btn-xs"
                :disabled="!item.enabled || runningId === item.id || item.lastStatus === 'running' || chatBusy"
                @click="runNow(item)"
              >
                <Play :size="11" />{{ runningId === item.id || item.lastStatus === 'running' ? '运行中' : '执行' }}
              </button>
            </div>
            <div class="vp-mini-behavior-sub">
              <label class="vp-check-sub">
                <input
                  type="checkbox"
                  :aria-label="'自动触发：' + item.title"
                  :checked="item.autoEnabled"
                  :disabled="!item.enabled || savingId === item.id"
                  @change="quickConfigure(item, { autoEnabled: ($event.currentTarget as HTMLInputElement).checked, enabled: ($event.currentTarget as HTMLInputElement).checked ? true : item.enabled })"
                />
                <span>自动</span>
              </label>
              <span class="vp-muted">{{ triggerBadge(item) }}</span>
              <span class="vp-muted vp-ml-auto">{{ item.attemptsToday }}/{{ item.dailyLimit }}</span>
            </div>
            <div v-if="item.id === 'acfun_explore'" class="vp-mini-account-row">
              <button
                type="button"
                :class="acfunAccount?.loggedIn ? 'vp-ghost-sm' : 'vp-btn-primary vp-btn-xs'"
                @click="emit('openSettings', 'acfun')"
              >
                <UserCheck :size="11" aria-hidden="true" />
                {{ acfunAccount?.loggedIn ? `AcFun: ${acfunAccount.uname} (${acfunAccount.banana}蕉)` : '登录 AcFun 账号' }}
              </button>
            </div>
            <div v-else-if="item.id === 'bilibili_explore'" class="vp-mini-account-row">
              <button
                type="button"
                :class="bilibiliAccount?.loggedIn ? 'vp-ghost-sm' : 'vp-btn-outline vp-btn-xs'"
                @click="emit('openSettings', 'bilibili')"
              >
                <UserCheck :size="11" aria-hidden="true" />
                {{ bilibiliAccount?.loggedIn ? `B站: ${bilibiliAccount.uname}` : '登录 B 站账号' }}
              </button>
            </div>
            <p v-if="item.enabled && item.autoEnabled && item.nextAt" class="vp-muted vp-mini-next">
              下次：{{ dateFmt.format(new Date(item.nextAt)) }}
            </p>
            <p v-if="item.lastMessage" class="vp-muted vp-mini-last">{{ item.lastMessage }}</p>
          </article>
        </div>
      </section>

      <section class="vp-side-section" aria-label="近期记住的事实">
        <div class="vp-side-section-head">
          <h4>近期记忆</h4>
          <button type="button" class="vp-ghost-sm" @click="emit('openMemory')">打开记忆体</button>
        </div>
        <ul v-if="recentFacts.length" class="vp-side-facts">
          <li v-for="fact in recentFacts.slice(0, 5)" :key="fact.id">
            <span class="vp-fact-dot" aria-hidden="true"></span>
            <span>{{ fact.content }}</span>
          </li>
        </ul>
        <p v-else class="vp-muted">聊天输入「记住：……」或运行「记忆整理」后会在这里出现。</p>
      </section>
    </div>
  </aside>
</template>
