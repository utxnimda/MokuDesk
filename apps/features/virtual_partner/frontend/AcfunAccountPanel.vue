<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue';
import { KeyRound, LogOut, QrCode, RefreshCw, Send, ShieldCheck, Sparkles } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import type { AcfunAccountState } from './types';

const props = defineProps<{
  host: LimitedHost;
  account: AcfunAccountState;
}>();

const emit = defineEmits<{
  updated: [AcfunAccountState];
  posted: [];
}>();

const authTab = ref<'qr' | 'cookie'>('qr');
const busy = ref(false);
const error = ref('');
const notice = ref('');

// QR login state (AcFun two-stage scan -> accept)
const qrToken = ref('');
const qrSig = ref('');
const qrStage = ref<'scan' | 'accept'>('scan');
const qrImage = ref('');
const qrStatus = ref('');
let pollTimer: ReturnType<typeof setTimeout> | undefined;
let polling = false;

// Cookie fallback
const cookieInput = ref('');

// Quick moment post composer
const postHint = ref('');
const postContent = ref('');
const draftingPost = ref(false);
const postingMoment = ref(false);

// Auto-action controls
const autoBanana = ref(props.account.autoActions.autoBanana);
const bananaCount = ref(props.account.autoActions.bananaCount);
const autoComment = ref(props.account.autoActions.autoComment);
const autoReply = ref(props.account.autoActions.autoReply);
const autoPost = ref(props.account.autoActions.autoPost);
const replyQuota = ref(props.account.autoActions.replyQuota);
const minScore = ref(props.account.autoActions.minScore);

watch(() => props.account, next => {
  autoBanana.value = next.autoActions.autoBanana;
  bananaCount.value = next.autoActions.bananaCount;
  autoComment.value = next.autoActions.autoComment;
  autoReply.value = next.autoActions.autoReply;
  autoPost.value = next.autoActions.autoPost;
  replyQuota.value = next.autoActions.replyQuota;
  minScore.value = next.autoActions.minScore;
}, { deep: true });

function stopPolling() {
  polling = false;
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = undefined;
  }
}

async function startQr() {
  stopPolling();
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ qrLoginToken: string; qrLoginSignature: string; qrImageDataUrl: string }>(
      'partner.acfun.qr.start',
      {},
    );
    qrToken.value = res.qrLoginToken;
    qrSig.value = res.qrLoginSignature;
    qrStage.value = 'scan';
    qrImage.value = res.qrImageDataUrl;
    qrStatus.value = '请打开手机 AcFun App 扫描二维码…';
    polling = true;
    schedulePoll();
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

function schedulePoll() {
  if (!polling) return;
  pollTimer = setTimeout(() => void pollQr(), 600);
}

async function pollQr() {
  if (!polling || !qrToken.value) return;
  try {
    const res = await props.host.callWorker<{
      status: string; stage: 'scan' | 'accept' | 'done'; qrLoginSignature?: string; message: string; account?: AcfunAccountState;
    }>('partner.acfun.qr.poll', {
      qrLoginToken: qrToken.value,
      qrLoginSignature: qrSig.value,
      stage: qrStage.value,
    });
    if (!polling) return;
    qrStatus.value = res.message;
    if (res.qrLoginSignature) qrSig.value = res.qrLoginSignature;
    if (res.status === 'confirmed' && res.account) {
      stopPolling();
      qrToken.value = '';
      qrSig.value = '';
      qrImage.value = '';
      emit('updated', res.account);
      notice.value = res.message;
    } else if (res.status === 'expired') {
      stopPolling();
    } else {
      if (res.stage === 'accept') qrStage.value = 'accept';
      schedulePoll();
    }
  } catch (cause) {
    stopPolling();
    error.value = errorMessage(cause);
  }
}

async function submitCookie() {
  const clean = cookieInput.value.trim();
  if (!clean || busy.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const next = await props.host.callWorker<AcfunAccountState>('partner.acfun.cookie.save', { cookie: clean });
    cookieInput.value = '';
    emit('updated', next);
    notice.value = `已绑定 AcFun 账号：${next.uname}（香蕉 ${next.banana} 根）`;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

async function refreshAccount() {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const next = await props.host.callWorker<AcfunAccountState>('partner.acfun.account', { refresh: true });
    emit('updated', next);
    notice.value = next.loggedIn ? `登录有效：${next.uname}（Lv.${next.level} · 香蕉 ${next.banana} 根）` : '当前未登录 AcFun。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

async function doLogout() {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    stopPolling();
    const next = await props.host.callWorker<AcfunAccountState>('partner.acfun.logout', {});
    emit('updated', next);
    notice.value = '已退出 AcFun 账号并清除本地加密凭据。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

async function saveAutoSettings() {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const next = await props.host.callWorker<AcfunAccountState>('partner.acfun.auto.save', {
      autoBanana: autoBanana.value,
      bananaCount: Number(bananaCount.value),
      autoComment: autoComment.value,
      autoReply: autoReply.value,
      autoPost: autoPost.value,
      replyQuota: Number(replyQuota.value),
      minScore: Number(minScore.value),
    });
    emit('updated', next);
    notice.value = 'AcFun 外出自动互动设置已保存。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

async function draftMomentPost() {
  if (draftingPost.value) return;
  draftingPost.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ draft: string }>('partner.acfun.post.draft', {
      topicHint: postHint.value.trim(),
    });
    postContent.value = res.draft || '';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    draftingPost.value = false;
  }
}

async function publishMomentPost() {
  const clean = postContent.value.trim();
  if (!clean || postingMoment.value) return;
  postingMoment.value = true;
  error.value = '';
  notice.value = '';
  try {
    await props.host.callWorker('partner.acfun.post', { content: clean });
    postContent.value = '';
    postHint.value = '';
    notice.value = 'AcFun 动态贴已发布，并已记录到动态卡片。';
    emit('posted');
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    postingMoment.value = false;
  }
}

onBeforeUnmount(stopPolling);
</script>

<template>
  <section class="vp-card vp-settings-col" aria-label="AcFun 账号与外出互动">
    <div class="vp-card-head">
      <div>
        <h3>AcFun（A 站）账号与外出互动</h3>
        <small class="vp-muted">支持 AcFun 扫码或 Cookie（DPAPI 本机加密托管），用于外出送香蕉、合规回复与发动态贴。</small>
      </div>
      <div v-if="account.loggedIn" class="vp-card-actions">
        <button type="button" class="vp-btn-outline vp-btn-xs" :disabled="busy" @click="refreshAccount">
          <RefreshCw :size="12" :class="{ 'vp-spin': busy }" />校验/查香蕉
        </button>
        <button type="button" class="vp-ghost-sm" :disabled="busy" @click="doLogout">
          <LogOut :size="12" />退出
        </button>
      </div>
    </div>

    <template v-if="account.loggedIn">
      <div class="vp-shared-box">
        <p>
          <ShieldCheck :size="14" class="vp-accent-ico" />
          <strong>已登录：{{ account.uname }}</strong>（UID {{ account.uid }} · Lv.{{ account.level }} · 剩余香蕉 {{ account.banana }} 根）
        </p>
        <p class="vp-muted">可在下方直接让伙伴拟帖并发布 AcFun 动态，或在行为引擎开启「逛 AcFun」定时外出。</p>
      </div>

      <!-- Quick AcFun Moment Composer -->
      <div class="vp-bili-auto-box">
        <strong>快速发一条 AcFun 动态贴（强制合规检测）</strong>
        <div class="vp-inline-form">
          <input
            v-model="postHint"
            type="text"
            maxlength="160"
            placeholder="可选主题提示（如：分享今天画画心得或刚看的番）"
            aria-label="AcFun 发帖主题提示"
            :disabled="draftingPost || postingMoment"
          />
          <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="draftingPost || postingMoment" @click="draftMomentPost">
            <Sparkles :size="12" aria-hidden="true" />{{ draftingPost ? '拟帖中…' : '伙伴拟帖' }}
          </button>
        </div>
        <textarea
          v-model="postContent"
          rows="2"
          maxlength="300"
          aria-label="AcFun 动态贴正文"
          placeholder="输入或编辑动态贴正文，点击发帖将提交到您的 AcFun 动态…"
          :disabled="postingMoment"
        />
        <button
          type="button"
          class="vp-btn-primary vp-btn-sm vp-self-start"
          :disabled="!postContent.trim() || postingMoment"
          @click="publishMomentPost"
        >
          <Send :size="12" aria-hidden="true" />{{ postingMoment ? '发布中…' : '发帖到 AcFun' }}
        </button>
      </div>

      <!-- Auto Outing Controls -->
      <div class="vp-bili-auto-box">
        <strong>外出 AcFun 自动互动（默认关闭，按需勾选）</strong>
        <label class="vp-check-label">
          <input v-model="autoBanana" type="checkbox" :disabled="busy" />
          <span>高分或伙伴喜欢时，自动给稿件送香蕉</span>
        </label>
        <label class="vp-check-label">
          <input v-model="autoComment" type="checkbox" :disabled="busy" />
          <span>高分且通过合规检测时，自动发表主评论并回查</span>
        </label>
        <label class="vp-check-label">
          <input v-model="autoReply" type="checkbox" :disabled="busy" />
          <span>自动挑选安全友善的评论回复（强制防诱导守卫）</span>
        </label>
        <label class="vp-check-label">
          <input v-model="autoPost" type="checkbox" :disabled="busy" />
          <span>高分且有观后感时，自动发一条 AcFun 随笔动态贴</span>
        </label>
        <div class="vp-rand-pair">
          <label class="vp-field-sm">
            <span>每次送香蕉数</span>
            <select v-model.number="bananaCount" aria-label="AcFun 每次投香蕉数量" :disabled="busy">
              <option :value="1">1 根</option>
              <option :value="2">2 根</option>
              <option :value="3">3 根</option>
              <option :value="5">5 根</option>
            </select>
          </label>
          <label class="vp-field-sm">
            <span>最低触发评分</span>
            <select v-model.number="minScore" aria-label="AcFun 自动互动最低评分" :disabled="busy">
              <option :value="3">3 星及以上</option>
              <option :value="4">4 星及以上（推荐）</option>
              <option :value="5">仅 5 星</option>
            </select>
          </label>
          <label class="vp-field-sm">
            <span>每轮最多回复</span>
            <select v-model.number="replyQuota" aria-label="AcFun 每轮最多回复条数" :disabled="busy">
              <option :value="1">1 条</option>
              <option :value="2">2 条</option>
              <option :value="3">3 条</option>
            </select>
          </label>
        </div>
        <button type="button" class="vp-btn-primary vp-btn-sm vp-self-start" :disabled="busy" @click="saveAutoSettings">
          保存 AcFun 互动设置
        </button>
      </div>
    </template>

    <template v-else>
      <div class="vp-filter-pills">
        <button type="button" class="vp-pill-btn" :aria-pressed="authTab === 'qr'" @click="authTab = 'qr'">
          <QrCode :size="13" />AcFun App 扫码登录（推荐）
        </button>
        <button type="button" class="vp-pill-btn" :aria-pressed="authTab === 'cookie'" @click="authTab = 'cookie'">
          <KeyRound :size="13" />粘贴 Cookie（备用）
        </button>
      </div>

      <div v-if="authTab === 'qr'" class="vp-qr-box">
        <div v-if="qrImage" class="vp-qr-stage">
          <img :src="qrImage" alt="AcFun 登录二维码" width="180" height="180" class="vp-qr-svg" />
          <p class="vp-muted" role="status">{{ qrStatus }}</p>
        </div>
        <p v-else class="vp-muted">点击生成二维码后，使用手机 AcFun App 扫码并确认即可加密绑定。</p>
        <button type="button" class="vp-btn-primary vp-btn-sm vp-self-start" :disabled="busy" @click="startQr">
          <QrCode :size="13" />{{ qrImage ? '刷新二维码' : '生成 AcFun 登录二维码' }}
        </button>
      </div>

      <div v-else class="vp-cookie-box">
        <label class="vp-field">
          <span>AcFun 浏览器 Cookie（需包含 acPasstoken 与 auth_key）</span>
          <input
            v-model="cookieInput"
            type="password"
            autocomplete="new-password"
            placeholder="acPasstoken=...; auth_key=..."
            aria-label="输入 AcFun Cookie"
            :disabled="busy"
          />
        </label>
        <p class="vp-muted">提交后会立即校验 AcFun 登录态并查询香蕉余额，凭据由本机 DPAPI 加密保护。</p>
        <button type="button" class="vp-btn-primary vp-btn-sm vp-self-start" :disabled="busy || !cookieInput.trim()" @click="submitCookie">
          校验并绑定 AcFun 账号
        </button>
      </div>
    </template>

    <p v-if="error" class="vp-error-inline" role="alert">{{ error }}</p>
    <p v-else-if="notice" class="vp-notice-inline" role="status">{{ notice }}</p>
  </section>
</template>
