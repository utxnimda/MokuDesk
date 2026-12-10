<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Bookmark, CheckCircle2, MessageSquare, MessagesSquare, RefreshCw, Send, Sparkles, ThumbsUp, UserCheck } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import type { BilibiliAccountState, BilibiliCommentItem, Episode } from './types';

const props = defineProps<{
  host: LimitedHost;
  episode: Episode;
  account?: BilibiliAccountState | null;
}>();

const emit = defineEmits<{
  updated: [Episode];
  openSettings: [];
}>();

const remote = computed(() => props.episode.meta?.remoteActions ?? {});
const loggedIn = computed(() => Boolean(props.account?.loggedIn));
const favFolders = computed(() => props.account?.favFolders ?? []);
const selectedFavId = ref<number | ''>(props.account?.defaultFavId ?? '');

watch(() => props.account?.defaultFavId, next => {
  if (next && !selectedFavId.value) selectedFavId.value = next;
});

const busyAction = ref('');
const error = ref('');
const notice = ref('');

// Direct comment composer
const commentOpen = ref(false);
const commentText = ref(props.episode.meta?.draft ?? '');
watch(() => props.episode.meta?.draft, val => {
  if (!commentText.value && val) commentText.value = val;
});

// Comments browser & reply composer
const repliesOpen = ref(false);
const commentsLoading = ref(false);
const comments = ref<BilibiliCommentItem[]>([]);
const replyTarget = ref<BilibiliCommentItem | null>(null);
const replyText = ref('');
const draftingReply = ref(false);

async function doLike() {
  if (!loggedIn.value) {
    emit('openSettings');
    return;
  }
  if (busyAction.value) return;
  busyAction.value = 'like';
  error.value = '';
  notice.value = '';
  try {
    const nextLiked = !remote.value.liked;
    const res = await props.host.callWorker<{ episode: Episode; result: { liked: boolean; already: boolean; verified?: boolean | null } }>(
      'partner.bilibili.like',
      { episodeId: props.episode.id, liked: nextLiked },
    );
    emit('updated', res.episode);
    if (res.result.liked) {
      const vtag = res.result.verified === true ? '（已向 B 站回查确认生效）' : res.result.verified === false ? '（回查未确认生效，请稍后复核）' : '';
      notice.value = (res.result.already ? '你在 B 站已经点过赞了' : '已在 B 站点赞') + vtag + '。';
    } else {
      notice.value = res.result.verified === true ? '已取消 B 站点赞（已核实）。' : '已提交取消 B 站点赞。';
    }
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}

async function doFavorite() {
  if (!loggedIn.value) {
    emit('openSettings');
    return;
  }
  if (busyAction.value) return;
  busyAction.value = 'fav';
  error.value = '';
  notice.value = '';
  try {
    const nextFav = !remote.value.favorited;
    const params: Record<string, unknown> = { episodeId: props.episode.id, favorited: nextFav };
    const chosenId = Number(selectedFavId.value || remote.value.favMediaId || props.account?.defaultFavId || 0);
    if (chosenId > 0) params.mediaId = chosenId;
    const res = await props.host.callWorker<{ episode: Episode; result: { favorited: boolean; folderTitle: string; already: boolean; verified?: boolean | null } }>(
      'partner.bilibili.favorite',
      params,
    );
    emit('updated', res.episode);
    if (res.result.favorited) {
      const vtag = res.result.verified === true ? '（已向 B 站回查确认）' : res.result.verified === false ? '（回查未确认生效）' : '';
      notice.value = `已收藏至「${res.result.folderTitle || '默认收藏夹'}」${vtag}。`;
    } else {
      notice.value = '已从该收藏夹移除。';
    }
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}

async function submitComment() {
  if (!loggedIn.value) {
    emit('openSettings');
    return;
  }
  const clean = commentText.value.trim();
  if (!clean || busyAction.value) return;
  busyAction.value = 'comment';
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode; comment?: { verification?: { label?: string } } }>('partner.bilibili.comment', {
      episodeId: props.episode.id,
      message: clean,
    });
    emit('updated', res.episode);
    commentText.value = '';
    commentOpen.value = false;
    const vlabel = res.comment?.verification?.label;
    notice.value = vlabel ? `评论已提交：${vlabel}。` : '评论已发表到 B 站。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}

async function loadComments() {
  if (commentsLoading.value) return;
  commentsLoading.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ comments: BilibiliCommentItem[] }>('partner.bilibili.comments', {
      episodeId: props.episode.id,
    });
    comments.value = res.comments;
    if (!res.comments.length) notice.value = '该视频暂未拉取到公开热评。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    commentsLoading.value = false;
  }
}

function toggleRepliesPanel() {
  repliesOpen.value = !repliesOpen.value;
  if (repliesOpen.value && !comments.value.length) {
    void loadComments();
  }
}

function pickReplyTarget(item: BilibiliCommentItem) {
  replyTarget.value = item;
  replyText.value = '';
  error.value = '';
}

async function askPartnerDraft(item: BilibiliCommentItem) {
  replyTarget.value = item;
  draftingReply.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ draft: string }>('partner.bilibili.reply.draft', {
      episodeId: props.episode.id,
      incoming: `${item.author}：${item.message}`,
    });
    replyText.value = res.draft || '';
    if (!res.draft) notice.value = '伙伴觉得这条可以略过，你也可以直接自己写回复。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    draftingReply.value = false;
  }
}

async function submitReply() {
  if (!loggedIn.value) {
    emit('openSettings');
    return;
  }
  const target = replyTarget.value;
  const clean = replyText.value.trim();
  if (!target || !clean || busyAction.value) return;
  busyAction.value = 'reply';
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode; comment?: { verification?: { label?: string } } }>('partner.bilibili.comment', {
      episodeId: props.episode.id,
      message: clean,
      root: target.root,
      parent: target.rpid,
      replyToAuthor: target.author,
    });
    emit('updated', res.episode);
    replyTarget.value = null;
    replyText.value = '';
    const vlabel = res.comment?.verification?.label;
    notice.value = vlabel ? `已回复 ${target.author}：${vlabel}。` : `已回复 ${target.author} 的评论。`;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}

async function verifyNow() {
  if (!loggedIn.value) {
    emit('openSettings');
    return;
  }
  if (busyAction.value) return;
  busyAction.value = 'verify';
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{
      episode: Episode;
      report: { liked: boolean | null; favorited: boolean | null; comments: { verification?: { status: string } }[] };
    }>('partner.bilibili.verify', { episodeId: props.episode.id });
    emit('updated', res.episode);
    const parts: string[] = [];
    if (res.report.liked !== null) parts.push(res.report.liked ? '点赞：已生效' : '点赞：未赞');
    if (res.report.favorited !== null) parts.push(res.report.favorited ? '收藏：已生效' : '收藏：未收藏');
    if (res.report.comments.length) {
      const pub = res.report.comments.filter(c => c.verification?.status === 'public').length;
      parts.push(`评论/回复：${pub}/${res.report.comments.length} 条已核实公开`);
    }
    notice.value = parts.length ? `站方回查完成（${parts.join(' · ')}）。` : '已完成站方回查。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}
</script>

<template>
  <div class="vp-bili-bar" aria-label="B 站真实互动操作">
    <div class="vp-bili-row">
      <span class="vp-chip" :class="{ accent: loggedIn }">B 站真实互动</span>

      <button
        type="button"
        class="vp-btn-outline vp-btn-xs"
        :class="{ active: remote.liked }"
        :disabled="busyAction === 'like'"
        :aria-pressed="Boolean(remote.liked)"
        @click="doLike"
      >
        <ThumbsUp :size="12" aria-hidden="true" />
        <span>{{ busyAction === 'like' ? '提交中…' : remote.liked ? (remote.likeVerified === true ? '已赞 · 已核实' : '已赞(B站)') : '点赞' }}</span>
      </button>

      <div class="vp-bili-fav-group">
        <button
          type="button"
          class="vp-btn-outline vp-btn-xs"
          :class="{ active: remote.favorited }"
          :disabled="busyAction === 'fav'"
          :aria-pressed="Boolean(remote.favorited)"
          @click="doFavorite"
        >
          <Bookmark :size="12" aria-hidden="true" />
          <span>{{ busyAction === 'fav' ? '提交中…' : remote.favorited ? (remote.favVerified === true ? '已收藏 · 已核实' : '已收藏') : '收藏' }}</span>
        </button>
        <select
          v-if="loggedIn && favFolders.length > 1"
          v-model="selectedFavId"
          class="vp-bili-fav-select"
          aria-label="选择目标收藏夹"
          :disabled="busyAction === 'fav'"
        >
          <option v-for="f in favFolders" :key="f.id" :value="f.id">{{ f.title }}</option>
        </select>
      </div>

      <button
        type="button"
        class="vp-btn-outline vp-btn-xs"
        :class="{ active: commentOpen }"
        @click="commentOpen = !commentOpen"
      >
        <MessageSquare :size="12" aria-hidden="true" />
        <span>发评论</span>
      </button>

      <button
        type="button"
        class="vp-btn-outline vp-btn-xs"
        :class="{ active: repliesOpen }"
        @click="toggleRepliesPanel"
      >
        <MessagesSquare :size="12" aria-hidden="true" />
        <span>评论区 / 回复</span>
      </button>

      <button
        v-if="loggedIn"
        type="button"
        class="vp-ghost-sm vp-ml-auto"
        :disabled="busyAction === 'verify'"
        title="向 B 站回查确认点赞、收藏与发出的评论/回复是否真实生效可见"
        @click="verifyNow"
      >
        <CheckCircle2 :size="12" aria-hidden="true" />
        <span>{{ busyAction === 'verify' ? '核验中…' : '确认状态' }}</span>
      </button>
      <button
        v-else
        type="button"
        class="vp-ghost-sm vp-ml-auto"
        @click="emit('openSettings')"
      >
        <UserCheck :size="12" aria-hidden="true" />去绑定 B 站账号
      </button>
    </div>

    <div v-if="commentOpen" class="vp-bili-box">
      <textarea
        v-model="commentText"
        rows="2"
        maxlength="500"
        aria-label="输入要发表到 B 站的评论"
        placeholder="编辑评论内容，点击发表将真实提交到该 B 站视频评论区…"
        :disabled="busyAction === 'comment'"
      />
      <div class="vp-bili-box-foot">
        <span class="vp-muted">{{ loggedIn ? `以 ${account?.uname} 身份发表` : '需先绑定 B 站账号' }}</span>
        <button
          type="button"
          class="vp-btn-primary vp-btn-xs"
          :disabled="!commentText.trim() || busyAction === 'comment'"
          @click="submitComment"
        >
          <Send :size="11" aria-hidden="true" />{{ busyAction === 'comment' ? '发表中…' : '发表评论到 B 站' }}
        </button>
      </div>
    </div>

    <div v-if="repliesOpen" class="vp-bili-box">
      <div class="vp-bili-box-head">
        <strong>视频热评</strong>
        <button type="button" class="vp-ghost-sm" :disabled="commentsLoading" @click="loadComments">
          <RefreshCw :size="12" :class="{ 'vp-spin': commentsLoading }" />刷新热评
        </button>
      </div>

      <p v-if="commentsLoading" class="vp-muted">正在拉取该视频的 B 站热评…</p>
      <ul v-else-if="comments.length" class="vp-bili-comments">
        <li v-for="c in comments" :key="c.rpid" class="vp-bili-comment">
          <div class="vp-bili-comment-head">
            <strong>{{ c.author }}</strong>
            <span class="vp-muted">赞 {{ c.likes }}</span>
            <div class="vp-bili-comment-ops">
              <button type="button" class="vp-ghost-sm" :disabled="draftingReply" @click="askPartnerDraft(c)">
                <Sparkles :size="11" aria-hidden="true" />伙伴拟回复
              </button>
              <button type="button" class="vp-ghost-sm" @click="pickReplyTarget(c)">回复</button>
            </div>
          </div>
          <p class="vp-bili-comment-body">{{ c.message }}</p>
        </li>
      </ul>
      <p v-else class="vp-muted">暂无可显示的评论。</p>

      <div v-if="replyTarget" class="vp-bili-reply-edit">
        <div class="vp-bili-box-head">
          <span class="vp-muted">回复 @{{ replyTarget.author }}：{{ replyTarget.message.slice(0, 40) }}</span>
          <button type="button" class="vp-ghost-sm" @click="replyTarget = null">取消</button>
        </div>
        <textarea
          v-model="replyText"
          rows="2"
          maxlength="500"
          aria-label="输入回复评论内容"
          :placeholder="draftingReply ? '伙伴正在拟回复草稿…' : '输入回复内容，提交后将真实回复该楼层…'"
          :disabled="busyAction === 'reply' || draftingReply"
        />
        <div class="vp-bili-box-foot">
          <span class="vp-muted">{{ loggedIn ? `以 ${account?.uname} 身份回复` : '需先绑定 B 站账号' }}</span>
          <button
            type="button"
            class="vp-btn-primary vp-btn-xs"
            :disabled="!replyText.trim() || busyAction === 'reply' || draftingReply"
            @click="submitReply"
          >
            <Send :size="11" aria-hidden="true" />{{ busyAction === 'reply' ? '发送中…' : '发送回复到 B 站' }}
          </button>
        </div>
      </div>
    </div>

    <ul v-if="remote.comments?.length" class="vp-bili-posted">
      <li v-for="(item, idx) in remote.comments" :key="item.rpid ?? idx">
        <span class="vp-chip accent">{{ item.isReply ? '已回复' : '已评论' }}</span>
        <span
          v-if="item.verification"
          class="vp-chip"
          :class="{ accent: item.verification.status === 'public' || item.verification.status === 'submitted' }"
          :title="item.verification.label"
        >{{ item.verification.label }}</span>
        <span v-if="item.replyToAuthor" class="vp-muted">@{{ item.replyToAuthor }}</span>
        <span>{{ item.text }}</span>
      </li>
    </ul>

    <p v-if="remote.lastError" class="vp-error-inline">{{ remote.lastError }}</p>
    <p v-if="error" class="vp-error-inline" role="alert">{{ error }}</p>
    <p v-else-if="notice" class="vp-notice-inline" role="status">{{ notice }}</p>
  </div>
</template>
