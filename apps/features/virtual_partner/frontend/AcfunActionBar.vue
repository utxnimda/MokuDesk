<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Award, MessageSquare, MessagesSquare, RefreshCw, Send, Sparkles, UserCheck } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import type { AcfunAccountState, AcfunCommentItem, Episode } from './types';

const props = defineProps<{
  host: LimitedHost;
  episode: Episode;
  account?: AcfunAccountState | null;
}>();

const emit = defineEmits<{
  updated: [Episode];
  accountUpdated: [AcfunAccountState];
  openSettings: [];
}>();

const remote = computed(() => props.episode.meta?.remoteActions ?? {});
const loggedIn = computed(() => Boolean(props.account?.loggedIn));
const isMoment = computed(() => props.episode.meta?.contentType === 'moment');

const bananaPick = ref(props.account?.autoActions.bananaCount ?? 1);
const busyAction = ref('');
const error = ref('');
const notice = ref('');

// Direct comment composer
const commentOpen = ref(false);
const commentText = ref(props.episode.meta?.draft ?? '');
watch(() => props.episode.meta?.draft, val => {
  if (!commentText.value && val) commentText.value = val;
});

// Comments & reply composer
const repliesOpen = ref(false);
const commentsLoading = ref(false);
const comments = ref<AcfunCommentItem[]>([]);
const replyTarget = ref<AcfunCommentItem | null>(null);
const replyText = ref('');
const draftingReply = ref(false);

// Moment post composer
const postOpen = ref(false);
const postText = ref(props.episode.meta?.momentDraft ?? '');
const draftingPost = ref(false);

async function sendBanana() {
  if (!loggedIn.value) { emit('openSettings'); return; }
  if (busyAction.value || isMoment.value) return;
  busyAction.value = 'banana';
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode; result: { count: number; already: boolean }; account?: AcfunAccountState }>(
      'partner.acfun.banana',
      { episodeId: props.episode.id, count: Number(bananaPick.value) },
    );
    emit('updated', res.episode);
    if (res.account) emit('accountUpdated', res.account);
    notice.value = res.result.already
      ? '已经给这条 AcFun 稿件送过香蕉了。'
      : `已成功送出 ${res.result.count} 根香蕉！`;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}

async function submitComment() {
  if (!loggedIn.value) { emit('openSettings'); return; }
  const clean = commentText.value.trim();
  if (!clean || busyAction.value) return;
  busyAction.value = 'comment';
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode; comment?: { verification?: { label?: string } } }>(
      'partner.acfun.comment',
      { episodeId: props.episode.id, message: clean },
    );
    emit('updated', res.episode);
    commentText.value = '';
    commentOpen.value = false;
    const vlabel = res.comment?.verification?.label;
    notice.value = vlabel ? `AcFun 评论已提交：${vlabel}。` : '评论已发表到 AcFun。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}

async function loadComments() {
  if (commentsLoading.value || isMoment.value) return;
  commentsLoading.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ comments: AcfunCommentItem[] }>('partner.acfun.comments', {
      episodeId: props.episode.id,
    });
    comments.value = res.comments;
    if (!res.comments.length) notice.value = '该稿件暂无评论。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    commentsLoading.value = false;
  }
}

function toggleRepliesPanel() {
  repliesOpen.value = !repliesOpen.value;
  if (repliesOpen.value && !comments.value.length) void loadComments();
}

async function askPartnerDraft(item: AcfunCommentItem) {
  replyTarget.value = item;
  draftingReply.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ draft: string }>('partner.acfun.reply.draft', {
      episodeId: props.episode.id,
      incoming: `${item.author}：${item.message}`,
    });
    replyText.value = res.draft || '';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    draftingReply.value = false;
  }
}

async function submitReply() {
  if (!loggedIn.value) { emit('openSettings'); return; }
  const target = replyTarget.value;
  const clean = replyText.value.trim();
  if (!target || !clean || busyAction.value) return;
  busyAction.value = 'reply';
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode; comment?: { verification?: { label?: string } } }>(
      'partner.acfun.comment',
      {
        episodeId: props.episode.id,
        message: clean,
        replyTo: target.commentId,
        replyToAuthor: target.author,
      },
    );
    emit('updated', res.episode);
    replyTarget.value = null;
    replyText.value = '';
    const vlabel = res.comment?.verification?.label;
    notice.value = vlabel ? `已回复 ${target.author}：${vlabel}。` : `已回复 ${target.author}。`;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}

async function draftMoment() {
  if (draftingPost.value) return;
  draftingPost.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ draft: string }>('partner.acfun.post.draft', {
      episodeId: props.episode.id,
    });
    postText.value = res.draft || '';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    draftingPost.value = false;
  }
}

async function submitMoment() {
  if (!loggedIn.value) { emit('openSettings'); return; }
  const clean = postText.value.trim();
  if (!clean || busyAction.value) return;
  busyAction.value = 'post';
  error.value = '';
  notice.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode }>('partner.acfun.post', {
      content: clean,
      episodeId: props.episode.id,
    });
    emit('updated', res.episode);
    postText.value = '';
    postOpen.value = false;
    notice.value = 'AcFun 动态贴已发布。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busyAction.value = '';
  }
}
</script>

<template>
  <div class="vp-bili-bar" aria-label="AcFun 真实互动操作">
    <div class="vp-bili-row">
      <span class="vp-chip" :class="{ accent: loggedIn }">AcFun 互动</span>

      <div v-if="!isMoment" class="vp-bili-fav-group">
        <select v-model.number="bananaPick" class="vp-bili-fav-select" aria-label="选择投香蕉数量" :disabled="busyAction === 'banana'">
          <option :value="1">1蕉</option>
          <option :value="2">2蕉</option>
          <option :value="3">3蕉</option>
          <option :value="5">5蕉</option>
        </select>
        <button
          type="button"
          class="vp-btn-outline vp-btn-xs"
          :class="{ active: Boolean(remote.bananas) }"
          :disabled="busyAction === 'banana'"
          @click="sendBanana"
        >
          <Award :size="12" aria-hidden="true" />
          <span>{{ busyAction === 'banana' ? '投蕉中…' : remote.bananas ? `已送 ${remote.bananas} 蕉` : '送香蕉' }}</span>
        </button>
      </div>

      <button
        v-if="!isMoment"
        type="button"
        class="vp-btn-outline vp-btn-xs"
        :class="{ active: commentOpen }"
        @click="commentOpen = !commentOpen"
      >
        <MessageSquare :size="12" aria-hidden="true" />
        <span>发评论</span>
      </button>

      <button
        v-if="!isMoment"
        type="button"
        class="vp-btn-outline vp-btn-xs"
        :class="{ active: repliesOpen }"
        @click="toggleRepliesPanel"
      >
        <MessagesSquare :size="12" aria-hidden="true" />
        <span>评论区 / 回复</span>
      </button>

      <button
        type="button"
        class="vp-btn-outline vp-btn-xs"
        :class="{ active: postOpen }"
        @click="postOpen = !postOpen"
      >
        <Send :size="12" aria-hidden="true" />
        <span>发动态贴</span>
      </button>

      <button
        v-if="!loggedIn"
        type="button"
        class="vp-ghost-sm vp-ml-auto"
        @click="emit('openSettings')"
      >
        <UserCheck :size="12" aria-hidden="true" />去绑定 AcFun 账号
      </button>
    </div>

    <div v-if="commentOpen && !isMoment" class="vp-bili-box">
      <textarea
        v-model="commentText"
        rows="2"
        maxlength="500"
        aria-label="输入要发表到 AcFun 的评论"
        placeholder="编辑合规评论内容，提交到 AcFun 评论区…"
        :disabled="busyAction === 'comment'"
      />
      <div class="vp-bili-box-foot">
        <span class="vp-muted">{{ loggedIn ? `以 ${account?.uname} 身份发表` : '需先绑定 AcFun 账号' }}</span>
        <button type="button" class="vp-btn-primary vp-btn-xs" :disabled="!commentText.trim() || busyAction === 'comment'" @click="submitComment">
          <Send :size="11" aria-hidden="true" />{{ busyAction === 'comment' ? '发表中…' : '发表评论到 AcFun' }}
        </button>
      </div>
    </div>

    <div v-if="repliesOpen && !isMoment" class="vp-bili-box">
      <div class="vp-bili-box-head">
        <strong>AcFun 评论区</strong>
        <button type="button" class="vp-ghost-sm" :disabled="commentsLoading" @click="loadComments">
          <RefreshCw :size="12" :class="{ 'vp-spin': commentsLoading }" />刷新评论
        </button>
      </div>
      <p v-if="commentsLoading" class="vp-muted">正在拉取 AcFun 评论区…</p>
      <ul v-else-if="comments.length" class="vp-bili-comments">
        <li v-for="c in comments" :key="c.commentId" class="vp-bili-comment">
          <div class="vp-bili-comment-head">
            <strong>#{{ c.floor }} {{ c.author }}</strong>
            <span class="vp-muted">赞 {{ c.likes }}</span>
            <div class="vp-bili-comment-ops">
              <button type="button" class="vp-ghost-sm" :disabled="draftingReply" @click="askPartnerDraft(c)">
                <Sparkles :size="11" aria-hidden="true" />伙伴拟回复
              </button>
              <button type="button" class="vp-ghost-sm" @click="replyTarget = c; replyText = ''">回复</button>
            </div>
          </div>
          <p class="vp-bili-comment-body">{{ c.message }}</p>
        </li>
      </ul>
      <p v-else class="vp-muted">暂无可显示的评论。</p>

      <div v-if="replyTarget" class="vp-bili-reply-edit">
        <div class="vp-bili-box-head">
          <span class="vp-muted">回复 #{{ replyTarget.floor }} @{{ replyTarget.author }}</span>
          <button type="button" class="vp-ghost-sm" @click="replyTarget = null">取消</button>
        </div>
        <textarea
          v-model="replyText"
          rows="2"
          maxlength="500"
          aria-label="输入 AcFun 回复内容"
          :placeholder="draftingReply ? '伙伴正在拟安全回复…' : '输入回复内容…'"
          :disabled="busyAction === 'reply' || draftingReply"
        />
        <div class="vp-bili-box-foot">
          <span class="vp-muted">{{ loggedIn ? `以 ${account?.uname} 身份回复` : '需先绑定 AcFun 账号' }}</span>
          <button type="button" class="vp-btn-primary vp-btn-xs" :disabled="!replyText.trim() || busyAction === 'reply' || draftingReply" @click="submitReply">
            <Send :size="11" aria-hidden="true" />{{ busyAction === 'reply' ? '发送中…' : '发送回复' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="postOpen" class="vp-bili-box">
      <div class="vp-bili-box-head">
        <strong>发布 AcFun 动态贴</strong>
        <button type="button" class="vp-ghost-sm" :disabled="draftingPost" @click="draftMoment">
          <Sparkles :size="11" aria-hidden="true" />{{ draftingPost ? '拟帖中…' : '伙伴围绕此条拟帖' }}
        </button>
      </div>
      <textarea
        v-model="postText"
        rows="2"
        maxlength="300"
        aria-label="AcFun 动态贴内容"
        placeholder="写一条想发到 AcFun 动态的感想…"
        :disabled="busyAction === 'post' || draftingPost"
      />
      <div class="vp-bili-box-foot">
        <span class="vp-muted">已启用防违规合规检测</span>
        <button type="button" class="vp-btn-primary vp-btn-xs" :disabled="!postText.trim() || busyAction === 'post'" @click="submitMoment">
          <Send :size="11" aria-hidden="true" />{{ busyAction === 'post' ? '发帖中…' : '发帖到 AcFun' }}
        </button>
      </div>
    </div>

    <div v-if="remote.momentPost" class="vp-bili-posted">
      <div>
        <span class="vp-chip accent">已发动态贴</span>
        <span>{{ remote.momentPost.text }}</span>
      </div>
    </div>

    <ul v-if="remote.comments?.length" class="vp-bili-posted">
      <li v-for="(item, idx) in remote.comments" :key="item.rpid ?? idx">
        <span class="vp-chip accent">{{ item.isReply ? '已回复' : '已评论' }}</span>
        <span v-if="item.verification" class="vp-chip" :class="{ accent: item.verification.status === 'public' || item.verification.status === 'submitted' }">
          {{ item.verification.label }}
        </span>
        <span v-if="item.replyToAuthor" class="vp-muted">@{{ item.replyToAuthor }}</span>
        <span>{{ item.text }}</span>
      </li>
    </ul>

    <p v-if="remote.lastError" class="vp-error-inline">{{ remote.lastError }}</p>
    <p v-if="error" class="vp-error-inline" role="alert">{{ error }}</p>
    <p v-else-if="notice" class="vp-notice-inline" role="status">{{ notice }}</p>
  </div>
</template>
