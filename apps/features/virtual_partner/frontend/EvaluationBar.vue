<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { MessageSquareText, Star, ThumbsUp } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import type { Episode, EpisodeEvaluation } from './types';

const props = defineProps<{
  host: LimitedHost;
  episodeId: string;
  evaluation?: EpisodeEvaluation | null;
  compact?: boolean;
}>();

const emit = defineEmits<{ updated: [Episode] }>();

const fallback: EpisodeEvaluation = {
  partnerScore: null,
  partnerAssessment: '',
  partnerLikeIntent: false,
  userLiked: false,
  userScore: null,
  userNote: '',
  updatedAt: null,
};

const current = computed(() => props.evaluation ?? fallback);
const hasPartner = computed(
  () => current.value.partnerScore !== null || Boolean(current.value.partnerAssessment) || current.value.partnerLikeIntent,
);
const editing = ref(false);
const draftNote = ref('');
const saving = ref(false);
const error = ref('');

watch(() => props.evaluation?.userNote, value => {
  if (!editing.value) draftNote.value = value ?? '';
}, { immediate: true });

async function patch(body: { liked?: boolean; score?: number | null; note?: string }) {
  if (saving.value) return;
  saving.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode }>('partner.memory.episode.evaluate', {
      id: props.episodeId,
      ...body,
    });
    emit('updated', res.episode);
    if ('note' in body) editing.value = false;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    saving.value = false;
  }
}

function toggleLike() {
  void patch({ liked: !current.value.userLiked });
}

function chooseStar(star: number) {
  void patch({ score: current.value.userScore === star ? null : star });
}

function saveNote() {
  void patch({ note: draftNote.value.trim() });
}
</script>

<template>
  <div class="vp-eval" :class="{ compact }">
    <div v-if="hasPartner" class="vp-eval-partner">
      <span v-if="current.partnerScore !== null" class="vp-chip">
        <Star :size="12" aria-hidden="true" />伙伴评 {{ current.partnerScore }}/5
      </span>
      <span v-if="current.partnerLikeIntent" class="vp-chip accent">
        <ThumbsUp :size="12" aria-hidden="true" />伙伴建议点赞
      </span>
      <span v-if="current.partnerAssessment" class="vp-eval-text">{{ current.partnerAssessment }}</span>
    </div>

    <div class="vp-eval-row">
      <button
        type="button"
        class="vp-like-btn"
        :class="{ active: current.userLiked }"
        :aria-pressed="current.userLiked"
        :aria-label="current.userLiked ? '取消本地点赞' : '本地点赞'"
        title="本地点赞记录（未自动提交到 B 站账号）"
        :disabled="saving"
        @click="toggleLike"
      >
        <ThumbsUp :size="13" aria-hidden="true" />
        <span>{{ current.userLiked ? '已点赞' : '点赞' }}</span>
      </button>

      <div class="vp-stars" role="group" aria-label="给这条视频打分">
        <button
          v-for="star in [1, 2, 3, 4, 5]"
          :key="star"
          type="button"
          class="vp-star"
          :class="{ on: (current.userScore ?? 0) >= star }"
          :aria-pressed="current.userScore === star"
          :aria-label="'评 ' + star + ' 分'"
          :disabled="saving"
          @click="chooseStar(star)"
        >
          <Star :size="13" aria-hidden="true" />
        </button>
        <span v-if="current.userScore !== null" class="vp-muted">{{ current.userScore }} 分</span>
      </div>

      <button type="button" class="vp-ghost-sm" :disabled="saving" @click="editing = !editing">
        <MessageSquareText :size="12" aria-hidden="true" />{{ current.userNote ? '改评估' : '写评估' }}
      </button>
      <span class="vp-muted vp-eval-tag">仅本地记录</span>
    </div>

    <p v-if="current.userNote && !editing" class="vp-eval-note">我的评估：{{ current.userNote }}</p>

    <div v-if="editing" class="vp-eval-edit">
      <input
        v-model="draftNote"
        type="text"
        maxlength="200"
        aria-label="输入视频评估备注"
        placeholder="写一句对这条 B 站视频的评估或感想…"
        :disabled="saving"
      />
      <button type="button" class="vp-btn-primary vp-btn-sm" :disabled="saving" @click="saveNote">保存评估</button>
      <button type="button" class="vp-ghost-sm" :disabled="saving" @click="editing = false">取消</button>
    </div>

    <p v-if="error" class="vp-error-inline" role="alert">{{ error }}</p>
  </div>
</template>
