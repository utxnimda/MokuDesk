<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { ChevronDown, ChevronUp, Copy, ExternalLink, MessagesSquare, Play, ShieldAlert, X } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import PartnerReply from './PartnerReply.vue';
import EvaluationBar from './EvaluationBar.vue';
import BilibiliActionBar from './BilibiliActionBar.vue';
import AcfunActionBar from './AcfunActionBar.vue';
import FeedTagButton from './FeedTagButton.vue';
import { bookletContentType, bookletTag } from './feedTags';
import { resolveSourceBadge, type AcfunAccountState, type BilibiliAccountState, type Episode } from './types';

// Gentle serial queue for lazy-fetching legacy video/article thumbnails without bursting Bilibili
let coverQueue: Promise<void> = Promise.resolve();
function enqueueCoverFetch(task: () => Promise<void>) {
  coverQueue = coverQueue.then(task, task).then(() => new Promise(r => setTimeout(r, 80)));
}

const props = defineProps<{
  host: LimitedHost;
  episode: Episode;
  account?: BilibiliAccountState | null;
  acfunAccount?: AcfunAccountState | null;
  shareText?: string;
  timestamp?: number;
  expanded?: boolean;
  removable?: boolean;
  displayMode?: 'strip' | 'grid' | 'row';
  tagSelected: boolean;
}>();

const emit = defineEmits<{
  toggle: [];
  filterTag: [];
  dismiss: [];
  updated: [Episode];
  acfunAccountUpdated: [AcfunAccountState];
  discuss: [Episode];
  openMemory: [];
  openSettings: [tab?: 'all' | 'profile' | 'bilibili' | 'acfun'];
}>();

const localExpanded = ref(false);
const isExpanded = computed(() => (props.expanded !== undefined ? props.expanded : localExpanded.value));

const copied = ref(false);
const openingUrl = ref(false);
const openError = ref('');
const coverLoading = ref(false);
const coverUrl = ref(props.episode.meta?.coverDataUrl ?? '');

const playerActive = ref(false);
const playerLoading = ref(false);
const playerError = ref('');
const streamUrl = ref('');
const streamQuality = ref('');

const isAcfun = computed(() => props.episode.kind === 'acfun' || props.episode.meta?.platform === 'acfun');
const sourceBadge = computed(() => resolveSourceBadge(props.episode.meta?.platform, props.episode.kind, props.episode.sourceUrl));
const contentType = computed(() => bookletContentType(props.episode));
const isBiliVideo = computed(() => !isAcfun.value && contentType.value === 'video' && Boolean(props.episode.meta?.bvid || props.episode.sourceRef));
const isVideo = computed(() => contentType.value === 'video' && Boolean(props.episode.meta?.bvid || props.episode.meta?.acId || props.episode.sourceRef));
const isArticle = computed(() => contentType.value === 'article');
const isMoment = computed(() => contentType.value === 'moment');
const isInbox = computed(() => contentType.value === 'inbox');
const canOpenExternal = computed(() => isVideo.value || isArticle.value || (isAcfun.value && isMoment.value && Boolean(props.episode.meta?.momentId)));
const visualMode = computed(() => props.displayMode ?? 'strip');

const badgeLabel = computed(() => bookletTag(props.episode));

const remote = computed(() => props.episode.meta?.remoteActions ?? {});
const trace = computed(() => props.episode.meta?.outingTrace);
const mainCount = computed(() => (remote.value.comments ?? []).filter(c => !c.isReply).length);
const replyCount = computed(() => (remote.value.comments ?? []).filter(c => c.isReply).length);
const blockedList = computed(() => remote.value.blocked ?? []);
const elapsedLabel = computed(() => {
  const ms = trace.value?.elapsedMs ?? 0;
  if (!ms) return '';
  return `耗时 ${Math.max(1, Math.round(ms / 1000))}s`;
});
const timeFmt = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const shortTimeFmt = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
const mdTimeFmt = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const fullTimeFmt = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });

const pushedMs = computed(() => props.timestamp || props.episode.createdAt);
const pushedShort = computed(() => {
  const ms = pushedMs.value;
  if (!ms) return '';
  const d = new Date(ms);
  const now = new Date();
  if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) {
    return shortTimeFmt.format(d);
  }
  return mdTimeFmt.format(d);
});
const pushedFull = computed(() => (pushedMs.value ? fullTimeFmt.format(new Date(pushedMs.value)) : ''));

watch(() => props.episode.meta?.coverDataUrl, val => {
  if (val) coverUrl.value = val;
});

watch(isExpanded, open => {
  if (!open) {
    playerActive.value = false;
  } else if (canOpenExternal.value && !coverUrl.value && !coverLoading.value) {
    void ensureCover();
  }
});

onMounted(() => {
  if ((visualMode.value === 'grid' || visualMode.value === 'row') && canOpenExternal.value && !coverUrl.value) {
    enqueueCoverFetch(() => ensureCover());
  }
});

watch(visualMode, mode => {
  if ((mode === 'grid' || mode === 'row') && canOpenExternal.value && !coverUrl.value && !coverLoading.value) {
    enqueueCoverFetch(() => ensureCover());
  }
});

function handleToggle() {
  if (props.expanded !== undefined) {
    emit('toggle');
  } else {
    localExpanded.value = !localExpanded.value;
  }
}

function fmtClock(ms: number) {
  try {
    return timeFmt.format(new Date(ms));
  } catch {
    return '';
  }
}

async function ensureCover() {
  if (coverLoading.value || coverUrl.value) return;
  coverLoading.value = true;
  try {
    const res = await props.host.callWorker<{ episode: Episode; coverDataUrl: string }>('partner.bilibili.cover', {
      episodeId: props.episode.id,
    });
    if (res.coverDataUrl) coverUrl.value = res.coverDataUrl;
    if (res.episode) emit('updated', res.episode);
  } catch {
    // Fallback gracefully to placeholder preview when cover fetch fails
  } finally {
    coverLoading.value = false;
  }
}

async function startPlay() {
  playerActive.value = true;
  if (streamUrl.value) return;
  await loadStream();
}

async function loadStream() {
  if (playerLoading.value) return;
  playerLoading.value = true;
  playerError.value = '';
  try {
    const res = await props.host.callWorker<{ streamUrl: string; quality: string }>('partner.bilibili.stream', {
      episodeId: props.episode.id,
    });
    streamUrl.value = res.streamUrl;
    streamQuality.value = res.quality || '';
  } catch (cause) {
    playerError.value = errorMessage(cause);
  } finally {
    playerLoading.value = false;
  }
}

async function openOriginalPage() {
  if (!canOpenExternal.value || openingUrl.value) return;
  openingUrl.value = true;
  openError.value = '';
  try {
    await props.host.callWorker<{ opened: boolean; url: string }>(
      isAcfun.value ? 'partner.acfun.open' : 'partner.bilibili.open',
      { episodeId: props.episode.id },
    );
  } catch (cause) {
    openError.value = errorMessage(cause);
  } finally {
    openingUrl.value = false;
  }
}

async function copyUrl() {
  if (!props.episode.sourceUrl) return;
  try {
    await navigator.clipboard.writeText(props.episode.sourceUrl);
    copied.value = true;
    setTimeout(() => { copied.value = false; }, 1800);
  } catch {
    copied.value = false;
  }
}
</script>

<template>
  <section
    class="vp-booklet"
    :class="['vp-booklet-' + visualMode, { open: isExpanded }]"
    aria-label="B 站见闻小册子"
  >
    <!-- Plan 1: Bilibili-style Visual Grid Card (uniform folded geometry; expands full-row) -->
    <div v-if="visualMode === 'grid' && !isExpanded" class="vp-bgrid-card">
      <FeedTagButton :label="badgeLabel" :selected="tagSelected" @click="emit('filterTag')" />
      <button
        type="button"
        class="vp-bgrid-hit"
        :aria-expanded="false"
        :aria-label="'展开小册子：' + episode.title"
        @click="handleToggle"
      >
        <div class="vp-bgrid-cover" :class="{ 'vp-cover-inbox': isInbox }">
          <img v-if="coverUrl && !isInbox" :src="coverUrl" :alt="episode.title" class="vp-thumb-img" />
          <div v-else-if="isInbox" class="vp-cover-visual">
            <MessagesSquare :size="24" aria-hidden="true" />
            <strong>{{ replyCount ? replyCount + ' 条已回复' : (episode.meta?.replies?.length ? episode.meta.replies.length + ' 条草稿' : '收件箱巡检') }}</strong>
          </div>
          <div v-else class="vp-thumb-placeholder">
            <span>{{ coverLoading ? '加载封面…' : badgeLabel }}</span>
          </div>
          <span v-if="episode.meta?.durationText" class="vp-cover-dur">{{ episode.meta.durationText }}</span>
          <span v-else-if="isInbox" class="vp-cover-dur">{{ blockedList.length ? '拦截 ' + blockedList.length : '合规通过' }}</span>
        </div>
        <div class="vp-bgrid-info">
          <strong class="vp-bgrid-title" :title="episode.title">{{ episode.title }}</strong>
          <div class="vp-bgrid-meta">
            <span class="vp-bgrid-author">{{ isInbox ? 'B 站收件箱' : (episode.meta?.author || sourceBadge.label) }}</span>
            <span v-if="pushedShort" class="vp-msg-time" :title="'推送时间：' + pushedFull">{{ pushedShort }}</span>
          </div>
          <div class="vp-bgrid-stats">
            <span class="vp-source-badge" :class="'src-' + sourceBadge.tone"><i class="vp-source-dot" aria-hidden="true"></i>{{ sourceBadge.label }}</span>
            <span v-if="episode.evaluation?.partnerScore" class="vp-chip">评 {{ episode.evaluation.partnerScore }}/5</span>
            <span v-if="remote.bananas" class="vp-chip accent">蕉×{{ remote.bananas }}</span>
            <span v-if="remote.momentPost" class="vp-chip accent">已发帖</span>
            <span v-if="remote.liked" class="vp-chip accent">赞{{ remote.likeVerified === true ? '✓' : '' }}</span>
            <span v-if="remote.favorited" class="vp-chip accent">藏{{ remote.favVerified === true ? '✓' : '' }}</span>
            <span v-if="mainCount || replyCount" class="vp-chip">
              <template v-if="mainCount">{{ mainCount }}评</template>
              <template v-if="mainCount && replyCount">·</template>
              <template v-if="replyCount">{{ replyCount }}回</template>
            </span>
            <span v-if="blockedList.length" class="vp-chip">拦截 {{ blockedList.length }}</span>
          </div>
        </div>
      </button>
      <div class="vp-bgrid-float">
        <button
          v-if="canOpenExternal"
          type="button"
          class="vp-bgrid-icon"
          :disabled="openingUrl"
          :title="'打开 ' + sourceBadge.label + ' 原网页'"
          :aria-label="'打开原网页：' + episode.title"
          @click.stop="openOriginalPage"
        >
          <ExternalLink :size="12" aria-hidden="true" />
        </button>
        <button
          v-if="removable"
          type="button"
          class="vp-bgrid-icon"
          title="移除这条动态"
          aria-label="移除这条动态"
          @click.stop="emit('dismiss')"
        >
          <X :size="12" aria-hidden="true" />
        </button>
      </div>
    </div>

    <!-- Plan 2: Bilibili History-style Horizontal Row Card (uniform folded height) -->
    <div v-else-if="visualMode === 'row'" class="vp-brow-head">
      <FeedTagButton :label="badgeLabel" :selected="tagSelected" @click="emit('filterTag')" />
      <button
        type="button"
        class="vp-brow-hit"
        :aria-expanded="isExpanded"
        :aria-label="(isExpanded ? '收起小册子：' : '展开小册子：') + episode.title"
        @click="handleToggle"
      >
        <div class="vp-brow-thumb" :class="{ 'vp-cover-inbox': isInbox }">
          <img v-if="coverUrl && !isInbox" :src="coverUrl" :alt="episode.title" class="vp-thumb-img" />
          <div v-else-if="isInbox" class="vp-cover-visual vp-cover-visual-sm">
            <MessagesSquare :size="18" aria-hidden="true" />
            <span>{{ replyCount ? replyCount + ' 回' : '收件箱' }}</span>
          </div>
          <div v-else class="vp-thumb-placeholder">
            <span>{{ coverLoading ? '…' : badgeLabel }}</span>
          </div>
          <span v-if="episode.meta?.durationText" class="vp-cover-dur">{{ episode.meta.durationText }}</span>
          <span v-else-if="isInbox && blockedList.length" class="vp-cover-dur">拦{{ blockedList.length }}</span>
        </div>
        <div class="vp-brow-info">
          <strong class="vp-brow-title" :title="episode.title">{{ episode.title }}</strong>
          <div class="vp-bgrid-meta">
            <span class="vp-bgrid-author">{{ isInbox ? 'B 站收件箱' : (episode.meta?.author || sourceBadge.label) }}</span>
            <span v-if="pushedShort" class="vp-msg-time" :title="'推送时间：' + pushedFull">{{ pushedShort }}</span>
          </div>
          <div class="vp-bgrid-stats">
            <span class="vp-source-badge" :class="'src-' + sourceBadge.tone"><i class="vp-source-dot" aria-hidden="true"></i>{{ sourceBadge.label }}</span>
            <span v-if="episode.evaluation?.partnerScore" class="vp-chip">评 {{ episode.evaluation.partnerScore }}/5</span>
            <span v-if="remote.bananas" class="vp-chip accent">蕉×{{ remote.bananas }}</span>
            <span v-if="remote.momentPost" class="vp-chip accent">已发帖</span>
            <span v-if="remote.liked" class="vp-chip accent">赞{{ remote.likeVerified === true ? '✓' : '' }}</span>
            <span v-if="remote.favorited" class="vp-chip accent">藏{{ remote.favVerified === true ? '✓' : '' }}</span>
            <span v-if="mainCount || replyCount" class="vp-chip">
              <template v-if="mainCount">{{ mainCount }}评</template>
              <template v-if="mainCount && replyCount">·</template>
              <template v-if="replyCount">{{ replyCount }}回</template>
            </span>
            <span v-if="blockedList.length" class="vp-chip">拦截 {{ blockedList.length }}</span>
            <span class="vp-booklet-caret">
              <span>{{ isExpanded ? '收起' : '展开' }}</span>
              <component :is="isExpanded ? ChevronUp : ChevronDown" :size="12" aria-hidden="true" />
            </span>
          </div>
        </div>
      </button>
      <div class="vp-booklet-tail">
        <button
          v-if="canOpenExternal"
          type="button"
          class="vp-booklet-ext"
          :disabled="openingUrl"
          :title="'在浏览器打开 ' + sourceBadge.label + ' 原网页'"
          :aria-label="'打开原网页：' + episode.title"
          @click="openOriginalPage"
        >
          <ExternalLink :size="12" aria-hidden="true" />
          <span>原网页</span>
        </button>
        <button
          v-if="removable"
          type="button"
          class="vp-booklet-del"
          title="移除这条动态"
          aria-label="移除这条动态"
          @click="emit('dismiss')"
        >
          <X :size="13" aria-hidden="true" />
        </button>
      </div>
    </div>

    <!-- Strip Header (used in inline chat, inbox cards, and expanded grid header) -->
    <div v-else class="vp-booklet-bar">
      <FeedTagButton :label="badgeLabel" :selected="tagSelected" @click="emit('filterTag')" />
      <button
        type="button"
        class="vp-booklet-strip"
        :aria-expanded="isExpanded"
        :aria-label="(isExpanded ? '收起小册子：' : '展开小册子：') + episode.title"
        @click="handleToggle"
      >
        <strong class="vp-booklet-title" :title="episode.title">{{ episode.title }}</strong>
        <span v-if="episode.meta?.author || episode.meta?.durationText" class="vp-muted vp-booklet-meta">
          {{ episode.meta?.author }}{{ episode.meta?.durationText ? ' · ' + episode.meta.durationText : '' }}
        </span>
        <span class="vp-booklet-badges">
          <span class="vp-source-badge" :class="'src-' + sourceBadge.tone"><i class="vp-source-dot" aria-hidden="true"></i>{{ sourceBadge.label }}</span>
          <span v-if="episode.evaluation?.partnerScore" class="vp-chip">评 {{ episode.evaluation.partnerScore }}/5</span>
          <span v-if="remote.bananas" class="vp-chip accent">蕉×{{ remote.bananas }}</span>
          <span v-if="remote.momentPost" class="vp-chip accent">已发帖</span>
          <span v-if="remote.liked" class="vp-chip accent">赞{{ remote.likeVerified === true ? '✓' : '' }}</span>
          <span v-if="remote.favorited" class="vp-chip accent">藏{{ remote.favVerified === true ? '✓' : '' }}</span>
          <span v-if="mainCount || replyCount" class="vp-chip">
            <template v-if="mainCount">{{ mainCount }}评</template>
            <template v-if="mainCount && replyCount"> · </template>
            <template v-if="replyCount">{{ replyCount }}回</template>
          </span>
          <span v-if="blockedList.length" class="vp-chip">拦截 {{ blockedList.length }}</span>
        </span>
        <span v-if="pushedShort" class="vp-msg-time vp-booklet-pushed" :title="'推送时间：' + pushedFull">{{ pushedShort }}</span>
        <span class="vp-booklet-caret">
          <span>{{ isExpanded ? '收起' : '展开' }}</span>
          <component :is="isExpanded ? ChevronUp : ChevronDown" :size="13" aria-hidden="true" />
        </span>
      </button>

      <div class="vp-booklet-tail">
        <button
          v-if="canOpenExternal"
          type="button"
          class="vp-booklet-ext"
          :disabled="openingUrl"
          :title="isArticle ? '在浏览器打开 B 站原专栏文章' : '在浏览器打开 B 站原视频网页'"
          :aria-label="'打开原网页：' + episode.title"
          @click="openOriginalPage"
        >
          <ExternalLink :size="12" aria-hidden="true" />
          <span>原网页</span>
        </button>
        <button
          v-if="removable"
          type="button"
          class="vp-booklet-del"
          title="移除这条动态"
          aria-label="移除这条动态"
          @click="emit('dismiss')"
        >
          <X :size="13" aria-hidden="true" />
        </button>
      </div>
    </div>

    <div v-if="isExpanded" class="vp-booklet-body">
      <!-- Structured Hero Region: Media Preview (Left) + Partner Share & Info (Right) -->
      <div class="vp-exp-hero" :class="{ 'has-media': isBiliVideo || isArticle || (isAcfun && isVideo) }">
        <div v-if="isBiliVideo" class="vp-video-stage" aria-label="B 站视频缩略播放区">
          <div v-if="playerActive" class="vp-player-box" aria-label="B 站视频内嵌播放器">
            <div class="vp-player-head">
              <strong>正在观看</strong>
              <span v-if="streamQuality" class="vp-chip">{{ streamQuality }}</span>
              <button type="button" class="vp-ghost-sm vp-ml-auto" @click="openOriginalPage">
                <ExternalLink :size="12" aria-hidden="true" />原网页
              </button>
              <button type="button" class="vp-ghost-sm" @click="playerActive = false">
                <X :size="12" aria-hidden="true" />退出
              </button>
            </div>
            <p v-if="playerLoading" class="vp-muted" role="status">正在解析 B 站视频播放流…</p>
            <div v-else-if="playerError" class="vp-player-err">
              <p class="vp-error-inline" role="alert">{{ playerError }}</p>
              <div class="vp-card-actions">
                <button type="button" class="vp-btn-outline vp-btn-xs" @click="loadStream">重试加载</button>
                <button type="button" class="vp-btn-outline vp-btn-xs" @click="openOriginalPage">打开原网页</button>
              </div>
            </div>
            <video
              v-else-if="streamUrl"
              class="vp-video-el"
              :src="streamUrl"
              :poster="coverUrl || undefined"
              controls
              autoplay
              playsinline
              preload="metadata"
              @error="playerError = '视频流播放中断或地址已过期，请点击重试加载。'"
            />
          </div>

          <button
            v-else
            type="button"
            class="vp-video-thumb"
            :aria-label="'播放视频：' + episode.title"
            @click="startPlay"
          >
            <img v-if="coverUrl" :src="coverUrl" :alt="episode.title" class="vp-thumb-img" />
            <div v-else class="vp-thumb-placeholder">
              <span>{{ coverLoading ? '正在加载视频封面…' : 'B 站视频预览' }}</span>
            </div>
            <div class="vp-thumb-overlay">
              <span class="vp-thumb-play-circle" aria-hidden="true">
                <Play :size="22" />
              </span>
              <span class="vp-thumb-hint">点击在聊天框内播放</span>
            </div>
            <span v-if="episode.meta?.durationText" class="vp-thumb-duration">{{ episode.meta.durationText }}</span>
          </button>
        </div>

        <button
          v-else-if="isArticle || (isAcfun && isVideo)"
          type="button"
          class="vp-article-preview"
          :aria-label="'打开原网页：' + episode.title"
          @click="openOriginalPage"
        >
          <div class="vp-article-cover-wrap">
            <img v-if="coverUrl" :src="coverUrl" :alt="episode.title" class="vp-thumb-img" />
            <div v-else class="vp-article-fallback" :data-source="isAcfun ? 'acfun' : 'bilibili'">
              <span class="vp-article-fallback-pill">{{ isAcfun ? 'AcFun 文章' : 'B 站专栏' }}</span>
              <strong class="vp-article-fallback-title">{{ episode.title }}</strong>
              <span v-if="episode.meta?.author" class="vp-article-fallback-author">{{ episode.meta.author }}</span>
            </div>
            <span v-if="episode.meta?.durationText" class="vp-thumb-duration">{{ episode.meta.durationText }}</span>
          </div>
          <div class="vp-article-bar">
            <span class="vp-article-cta"><ExternalLink :size="12" aria-hidden="true" />{{ isAcfun ? '点击一键打开 AcFun 原网页' : '点击一键打开 B 站专栏原网页' }}</span>
          </div>
        </button>

        <div class="vp-exp-summary-box">
          <div class="vp-exp-meta-row">
            <strong class="vp-exp-heading">{{ episode.title }}</strong>
            <span v-if="pushedFull" class="vp-muted vp-booklet-ts">推送于 {{ pushedFull }}</span>
          </div>
          <div v-if="shareText" class="vp-booklet-share">
            <PartnerReply :text="shareText" />
          </div>
          <details v-if="episode.detail" class="vp-ep-details">
            <summary>{{ isInbox ? '查看处理详情原文' : '查看简介 / 摘要原文' }}</summary>
            <p class="vp-pre">{{ episode.detail }}</p>
          </details>
        </div>
      </div>

      <p v-if="openError" class="vp-error-inline" role="alert">{{ openError }}</p>

      <!-- Structured Trace & Guard Panels -->
      <div v-if="trace?.events?.length || blockedList.length" class="vp-exp-panels">
        <div v-if="trace?.events?.length" class="vp-exp-box">
          <div class="vp-booklet-sec-head">
            <strong>行程动态</strong>
            <span class="vp-muted">
              {{ trace.feedSource || episode.meta?.reason || 'B 站' }}{{ elapsedLabel ? ' · ' + elapsedLabel : '' }}
            </span>
          </div>
          <ul class="vp-booklet-trace">
            <li v-for="(ev, i) in trace.events" :key="ev.at + '-' + i">
              <span class="vp-booklet-time">{{ fmtClock(ev.at) }}</span>
              <span>{{ ev.label }}</span>
            </li>
          </ul>
        </div>

        <div v-if="blockedList.length" class="vp-exp-box vp-booklet-guard">
          <div class="vp-booklet-sec-head">
            <strong><ShieldAlert :size="12" aria-hidden="true" /> 合规防诱导拦截（{{ blockedList.length }}）</strong>
          </div>
          <ul class="vp-booklet-blocked">
            <li v-for="(b, idx) in blockedList" :key="idx">
              <span v-if="b.author" class="vp-muted">@{{ b.author }}</span>
              <span>{{ b.reason }}</span>
            </li>
          </ul>
        </div>
      </div>

      <!-- Structured Interaction Area -->
      <div v-if="isInbox && (remote.comments?.length || episode.meta?.replies?.length)" class="vp-exp-box">
        <ul v-if="remote.comments?.length" class="vp-bili-posted">
          <li v-for="(item, idx) in remote.comments" :key="item.rpid ?? idx">
            <span class="vp-chip accent">已回复</span>
            <span v-if="item.verification" class="vp-chip" :class="{ accent: item.verification.status === 'public' || item.verification.status === 'submitted' }">
              {{ item.verification.label }}
            </span>
            <span v-if="item.replyToAuthor" class="vp-muted">@{{ item.replyToAuthor }}</span>
            <span>{{ item.text }}</span>
          </li>
        </ul>
        <ul v-if="episode.meta?.replies?.length" class="vp-reply-list">
          <li v-for="note in episode.meta.replies" :key="note.id">
            <p class="vp-muted">{{ note.incoming }}</p>
            <p v-if="note.draft" class="vp-pre">建议安全回复：{{ note.draft }}</p>
          </li>
        </ul>
      </div>

      <div v-else-if="!isInbox" class="vp-exp-interact">
        <EvaluationBar
          :host="host"
          :episode-id="episode.id"
          :evaluation="episode.evaluation"
          compact
          @updated="emit('updated', $event)"
        />
        <AcfunActionBar
          v-if="isAcfun"
          :host="host"
          :episode="episode"
          :account="acfunAccount"
          @updated="emit('updated', $event)"
          @account-updated="emit('acfunAccountUpdated', $event)"
          @open-settings="emit('openSettings', 'acfun')"
        />
        <BilibiliActionBar
          v-else
          :host="host"
          :episode="episode"
          :account="account"
          @updated="emit('updated', $event)"
          @open-settings="emit('openSettings', 'bilibili')"
        />
      </div>

      <div class="vp-booklet-foot">
        <button type="button" class="vp-ghost-sm" @click="emit('discuss', episode)">聊聊这条</button>
        <button type="button" class="vp-ghost-sm" @click="emit('openMemory')">在记忆体查看</button>
        <button v-if="canOpenExternal" type="button" class="vp-ghost-sm" :disabled="openingUrl" @click="openOriginalPage">
          <ExternalLink :size="12" aria-hidden="true" />打开原网页
        </button>
        <button v-if="episode.sourceUrl" type="button" class="vp-ghost-sm" @click="copyUrl">
          <Copy :size="12" aria-hidden="true" />{{ copied ? '已复制链接' : '复制链接' }}
        </button>
        <button type="button" class="vp-ghost-sm vp-ml-auto" @click="handleToggle">
          <ChevronUp :size="12" aria-hidden="true" />收起
        </button>
      </div>
    </div>
  </section>
</template>
