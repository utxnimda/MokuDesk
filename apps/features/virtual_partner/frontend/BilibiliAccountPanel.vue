<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { KeyRound, LogOut, QrCode, RefreshCw, ShieldCheck } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import { qrSvgPath } from './qrcode';
import type { BilibiliAccountState } from './types';

const props = defineProps<{
  host: LimitedHost;
  account: BilibiliAccountState;
}>();

const emit = defineEmits<{ updated: [BilibiliAccountState] }>();

const authTab = ref<'qr' | 'cookie'>('qr');
const busy = ref(false);
const error = ref('');
const notice = ref('');

// QR login state
const qrKey = ref('');
const qrUrl = ref('');
const qrStatus = ref('');
let pollTimer: ReturnType<typeof setInterval> | undefined;

const qrSvg = computed(() => {
  if (!qrUrl.value) return null;
  try {
    return qrSvgPath(qrUrl.value);
  } catch {
    return null;
  }
});

// Cookie fallback state
const cookieInput = ref('');

// Auto-action controls
const autoLike = ref(props.account.autoActions.autoLike);
const autoFav = ref(props.account.autoActions.autoFav);
const autoComment = ref(props.account.autoActions.autoComment);
const autoReply = ref(Boolean(props.account.autoActions.autoReply));
const autoInboxReply = ref(Boolean(props.account.autoActions.autoInboxReply));
const replyQuota = ref(props.account.autoActions.replyQuota ?? 2);
const minScore = ref(props.account.autoActions.minScore);
const defaultFavId = ref<number | ''>(props.account.defaultFavId ?? '');
const favFolderName = ref(props.account.favFolderName ?? '');

watch(() => props.account, next => {
  autoLike.value = next.autoActions.autoLike;
  autoFav.value = next.autoActions.autoFav;
  autoComment.value = next.autoActions.autoComment;
  autoReply.value = Boolean(next.autoActions.autoReply);
  autoInboxReply.value = Boolean(next.autoActions.autoInboxReply);
  replyQuota.value = next.autoActions.replyQuota ?? 2;
  minScore.value = next.autoActions.minScore;
  defaultFavId.value = next.defaultFavId ?? '';
  favFolderName.value = next.favFolderName ?? '';
}, { deep: true });

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = undefined;
  }
}

async function startQr() {
  stopPolling();
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ qrcodeKey: string; url: string }>('partner.bilibili.qr.start', {});
    qrKey.value = res.qrcodeKey;
    qrUrl.value = res.url;
    qrStatus.value = '请打开手机 B 站 App 扫一扫二维码登录…';
    pollTimer = setInterval(() => void pollQr(), 2200);
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

async function pollQr() {
  if (!qrKey.value) return;
  try {
    const res = await props.host.callWorker<{ status: string; message: string; account?: BilibiliAccountState }>(
      'partner.bilibili.qr.poll',
      { qrcodeKey: qrKey.value },
    );
    qrStatus.value = res.message;
    if (res.status === 'confirmed' && res.account) {
      stopPolling();
      qrKey.value = '';
      qrUrl.value = '';
      emit('updated', res.account);
      notice.value = res.message;
    } else if (res.status === 'expired') {
      stopPolling();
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
    const next = await props.host.callWorker<BilibiliAccountState>('partner.bilibili.cookie.save', { cookie: clean });
    cookieInput.value = '';
    emit('updated', next);
    notice.value = `已绑定 B 站账号：${next.uname}`;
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
    const next = await props.host.callWorker<BilibiliAccountState>('partner.bilibili.account', { refresh: true });
    emit('updated', next);
    notice.value = next.loggedIn ? `登录有效：${next.uname}（已刷新 ${next.favFolders.length} 个收藏夹）` : '当前未登录。';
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
    const next = await props.host.callWorker<BilibiliAccountState>('partner.bilibili.logout', {});
    emit('updated', next);
    notice.value = '已退出 B 站账号并清除本地加密凭据。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

async function ensureNamedFolder() {
  const title = favFolderName.value.trim();
  if (!title || busy.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const next = await props.host.callWorker<BilibiliAccountState>('partner.bilibili.folder.ensure', { title });
    emit('updated', next);
    notice.value = `已绑定自动收藏夹：「${next.favFolderName || title}」（如不存在已自动创建）。`;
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
    const params: Record<string, unknown> = {
      autoLike: autoLike.value,
      autoFav: autoFav.value,
      autoComment: autoComment.value,
      autoReply: autoReply.value,
      autoInboxReply: autoInboxReply.value,
      replyQuota: Number(replyQuota.value),
      minScore: Number(minScore.value),
    };
    if (favFolderName.value.trim()) {
      params.favFolderName = favFolderName.value.trim();
    } else if (defaultFavId.value) {
      params.defaultFavId = Number(defaultFavId.value);
    }
    const next = await props.host.callWorker<BilibiliAccountState>('partner.bilibili.auto.save', params);
    emit('updated', next);
    notice.value = 'B 站收藏夹与自动互动设置已保存。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

onBeforeUnmount(stopPolling);
</script>

<template>
  <section class="vp-card vp-settings-col" aria-label="B 站账号与互动权限">
    <div class="vp-card-head">
      <div>
        <h3>B 站账号与互动权限</h3>
        <small class="vp-muted">凭据通过本机 Windows DPAPI 加密托管，直连 B 站官方接口，绝不外泄。</small>
      </div>
      <div v-if="account.loggedIn" class="vp-card-actions">
        <button type="button" class="vp-btn-outline vp-btn-xs" :disabled="busy" @click="refreshAccount">
          <RefreshCw :size="12" :class="{ 'vp-spin': busy }" />校验/刷新
        </button>
        <button type="button" class="vp-ghost-sm" :disabled="busy" @click="doLogout">
          <LogOut :size="12" />退出
        </button>
      </div>
    </div>

    <template v-if="account.loggedIn">
      <div class="vp-shared-box">
        <p><ShieldCheck :size="14" class="vp-accent-ico" /> <strong>已登录：{{ account.uname }}</strong>（UID {{ account.mid }}）</p>
        <p class="vp-muted">现在可以在对话卡片或记忆体中直接点赞、收藏、发表评论或回复热评。</p>
      </div>

      <label v-if="account.favFolders.length" class="vp-field">
        <span>选择已有默认收藏夹</span>
        <select v-model="defaultFavId" aria-label="默认 B 站收藏夹" :disabled="busy" @change="favFolderName = ''">
          <option v-for="f in account.favFolders" :key="f.id" :value="f.id">
            {{ f.title }}（{{ f.mediaCount }}）
          </option>
        </select>
      </label>

      <div class="vp-field">
        <span>或指定自动收藏夹名字（若账号下没有，自动创建）</span>
        <div class="vp-inline-form">
          <input
            v-model="favFolderName"
            type="text"
            maxlength="20"
            placeholder="例如：伙伴收藏 / 绘画参考"
            aria-label="指定自动收藏夹名称"
            :disabled="busy"
          />
          <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="busy || !favFolderName.trim()" @click="ensureNamedFolder">
            查找 / 创建收藏夹
          </button>
        </div>
      </div>

      <div class="vp-bili-auto-box">
        <strong>1. 逛 B 站（视频与专栏）自动互动</strong>
        <label class="vp-check-label">
          <input v-model="autoLike" type="checkbox" :disabled="busy" />
          <span>高分或伙伴想点赞时，自动向 B 站点赞（支持视频与专栏）</span>
        </label>
        <label class="vp-check-label">
          <input v-model="autoFav" type="checkbox" :disabled="busy" />
          <span>高分内容自动收藏至上方指定收藏夹</span>
        </label>
        <label class="vp-check-label">
          <input v-model="autoComment" type="checkbox" :disabled="busy" />
          <span>高分且通过合规检测时，自动发表主评论并回读核验</span>
        </label>
        <label class="vp-check-label">
          <input v-model="autoReply" type="checkbox" :disabled="busy" />
          <span>逛完后自动挑选安全友善的热评回复（并回读核验可见性）</span>
        </label>

        <strong class="vp-mt-6">2. B 站消息（回复我的评论 &amp; @ 我的）</strong>
        <label class="vp-check-label">
          <input v-model="autoInboxReply" type="checkbox" :disabled="busy" />
          <span>自动回复别人给你的评论或 @（强制启用防提示词注入、防复读、防涉敏合规守卫）</span>
        </label>

        <div class="vp-rand-pair">
          <label class="vp-field-sm">
            <span>最低触发评分（1–5 星）</span>
            <select v-model.number="minScore" aria-label="自动互动最低评分" :disabled="busy">
              <option :value="3">3 星及以上</option>
              <option :value="4">4 星及以上（推荐）</option>
              <option :value="5">仅 5 星</option>
            </select>
          </label>
          <label class="vp-field-sm">
            <span>每轮最多回复条数</span>
            <select v-model.number="replyQuota" aria-label="每轮最多回复条数" :disabled="busy">
              <option :value="1">1 条</option>
              <option :value="2">2 条（推荐）</option>
              <option :value="3">3 条（高频）</option>
            </select>
          </label>
        </div>
        <p class="vp-muted">合规保护：所有评论与回复发送前均经过输入防诱导筛查、模型安全评估与输出违禁/外链/防复读硬闸门；命中风险一律跳过并记入小册子拦截日志。每笔操作均自动向 B 站回查确认生效与公开状态。</p>
        <button type="button" class="vp-btn-primary vp-btn-sm vp-self-start" :disabled="busy" @click="saveAutoSettings">
          保存互动设置
        </button>
      </div>
    </template>

    <template v-else>
      <div class="vp-filter-pills">
        <button type="button" class="vp-pill-btn" :aria-pressed="authTab === 'qr'" @click="authTab = 'qr'">
          <QrCode :size="13" />B 站 App 扫码登录（推荐）
        </button>
        <button type="button" class="vp-pill-btn" :aria-pressed="authTab === 'cookie'" @click="authTab = 'cookie'">
          <KeyRound :size="13" />粘贴 Cookie（备用）
        </button>
      </div>

      <div v-if="authTab === 'qr'" class="vp-qr-box">
        <div v-if="qrSvg" class="vp-qr-stage">
          <svg :viewBox="qrSvg.viewBox" class="vp-qr-svg" role="img" aria-label="B 站登录二维码">
            <rect width="100%" height="100%" fill="#ffffff" />
            <path :d="qrSvg.path" fill="#111111" />
          </svg>
          <p class="vp-muted" role="status">{{ qrStatus }}</p>
        </div>
        <p v-else class="vp-muted">点击生成二维码后，打开手机 B 站 App 扫码即可完成安全绑定，无需手动复制 Cookie。</p>
        <button type="button" class="vp-btn-primary vp-btn-sm vp-self-start" :disabled="busy" @click="startQr">
          <QrCode :size="13" />{{ qrSvg ? '刷新二维码' : '生成登录二维码' }}
        </button>
      </div>

      <div v-else class="vp-cookie-box">
        <label class="vp-field">
          <span>浏览器 Cookie（需包含 SESSDATA 与 bili_jct）</span>
          <input
            v-model="cookieInput"
            type="password"
            autocomplete="new-password"
            placeholder="SESSDATA=...; bili_jct=...; DedeUserID=..."
            aria-label="输入 B 站 Cookie"
            :disabled="busy"
          />
        </label>
        <p class="vp-muted">提交后会立即校验 B 站登录态，仅加密保留必需字段，不回显明文。</p>
        <button type="button" class="vp-btn-primary vp-btn-sm vp-self-start" :disabled="busy || !cookieInput.trim()" @click="submitCookie">
          校验并绑定账号
        </button>
      </div>
    </template>

    <p v-if="error" class="vp-error-inline" role="alert">{{ error }}</p>
    <p v-else-if="notice" class="vp-notice-inline" role="status">{{ notice }}</p>
  </section>
</template>
