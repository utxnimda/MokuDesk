<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ExternalLink, Film, Image as ImageIcon, Play, RotateCcw, X } from '@lucide/vue';
import type { SmartMedia } from './smart';
import { viewLabel, type PanelMedia } from './panel-media';

const props = defineProps<{ media: SmartMedia; session: PanelMedia; visible: boolean; compact?: boolean; chat?: boolean }>();
const token = Symbol('media card');
const root = ref<HTMLElement>();
const player = ref<HTMLVideoElement>();
const playing = computed(() => props.session.playing.value === token);
const video = computed(() => props.media.type === 'video');
const label = computed(() => video.value ? (props.media.inline ? '播放视频' : '在原网页播放') : '打开文章');
const views = ref<number>();
const duration = ref('');
const author = computed(() => props.media.author || (props.media.source === 'acfun' ? 'AcFun' : props.media.source === 'bilibili' ? 'B 站' : ''));
const stats = computed(() => viewLabel(views.value ?? props.media.views));
const cover = ref('');
const coverFailed = ref(false);
const coverReady = ref(false);
const near = ref(false);
const quality = ref('');
const stream = ref('');
const opening = ref(false);
const error = ref('');
let observer: IntersectionObserver | undefined;
let revision = 0;
let disposed = false;
const needed = () => props.visible && near.value && !disposed && !document.hidden;

async function loadCover() {
  if (coverReady.value || !needed()) return;
  coverReady.value = true;
  coverFailed.value = false;
  try {
    const result = await props.session.cover(props.media.episodeId, needed);
    if (!result) {
      coverReady.value = false;
      if (needed()) void loadCover();
      return;
    }
    if (disposed) return;
    cover.value = result.coverDataUrl || '';
    duration.value = result.duration || '';
    views.value ??= result.views;
  } catch {
    coverFailed.value = true;
  }
}

function stop() {
  revision++;
  const element = player.value;
  if (element) {
    element.pause();
    element.removeAttribute('src');
    element.load();
  }
  stream.value = quality.value = error.value = '';
  if (playing.value) props.session.playing.value = undefined;
}
function playbackFailed() {
  if (!playing.value || !stream.value) return;
  error.value = '视频加载失败，请重试或打开原网页。';
  stream.value = '';
}
async function play() {
  if (!props.visible || !props.media.inline) return openPage();
  stop();
  props.session.playing.value = token;
  const start = revision;
  await nextTick();
  root.value?.scrollIntoView({ block: 'nearest' });
  try {
    const result = await props.session.request(props.media.episodeId, 'stream');
    if (disposed || start !== revision || !playing.value || !props.visible) return;
    if (!result.streamUrl) throw new Error('未获取到视频。');
    stream.value = result.streamUrl;
    quality.value = result.quality || '';
    views.value = result.views ?? views.value;
  } catch {
    if (start === revision) error.value = '暂时无法播放，请重试或打开原网页。';
  }
}
async function openPage() {
  if (!props.visible || opening.value) return;
  opening.value = true;
  try {
    const result = await props.session.request(props.media.episodeId, 'open');
    if (!result.opened) throw new Error('未打开');
    stop();
  } catch {
    error.value = '打开失败，请在伙伴动态中检查原网页。';
  } finally {
    opening.value = false;
  }
}
function visibility() {
  if (!props.visible || document.hidden) stop();
  else void loadCover();
}
watch(playing, active => { if (!active) stop(); }, { flush: 'sync' });
watch(() => props.visible, visibility);
onMounted(() => {
  observer = new IntersectionObserver(([entry]) => {
    near.value = entry.isIntersecting;
    if (near.value) void loadCover();
  });
  observer.observe(root.value!);
  document.addEventListener('visibilitychange', visibility);
});
onBeforeUnmount(() => {
  disposed = true;
  observer?.disconnect();
  document.removeEventListener('visibilitychange', visibility);
  stop();
});
</script>

<template>
  <div ref="root" class="media" :class="{ compact, playing }">
    <template v-if="playing">
      <div class="screen">
        <video v-if="stream" ref="player" :src="stream" :poster="cover || undefined" :aria-label="media.title"
          autoplay controls playsinline disablepictureinpicture @error="playbackFailed"></video>
        <span v-else-if="!error" role="status">正在加载视频…</span>
        <button v-else type="button" @click="play"><RotateCcw :size="14" />重新播放</button>
      </div>
      <div class="controls">
        <small>{{ [quality, stats].filter(Boolean).join(' · ') }}</small>
        <button type="button" :disabled="opening" @click="openPage"><ExternalLink :size="13" />原网页</button>
        <button type="button" aria-label="关闭视频" @click="stop"><X :size="15" />关闭</button>
      </div>
    </template>
    <template v-else>
      <button class="poster" type="button" :disabled="opening" :aria-label="label + ' ' + media.title"
        :title="label + ' · ' + media.title" @click="play">
        <img v-if="cover" :src="cover" alt="" @error="cover = ''; coverFailed = true" />
        <template v-else>
          <component :is="video ? Film : ImageIcon" :size="compact ? 18 : 24" />
          <span v-if="!compact">{{ coverFailed ? '封面加载失败' : video ? '视频' : '文章' }}</span>
        </template>
        <span class="badge"><Play v-if="video" :size="compact ? 12 : 16" fill="currentColor" /><ExternalLink v-else :size="14" /></span>
        <span v-if="video && (duration || media.duration)" class="time">{{ duration || media.duration }}</span>
      </button>
      <strong v-if="chat">{{ media.title }}</strong>
      <small v-if="!compact">{{ [author, stats, media.inline ? '' : label].filter(Boolean).join(' · ') }}</small>
      <small v-else-if="stats">{{ stats }}</small>
      <button v-if="coverFailed && !cover" type="button" class="retry"
        @click="session.forget(media.episodeId); coverReady = false; loadCover()"><RotateCcw :size="12" />重试封面</button>
    </template>
    <p v-if="error" role="alert">{{ error }}</p>
  </div>
</template>

<style scoped>
.media { min-width: 0; width: 100%; margin-top: 8px; display: grid; gap: 5px; color: var(--text); }
.media.compact:not(.playing) { flex: none; width: min(36%, 124px); margin: 0; }
button, .controls, .badge, .screen { display: flex; align-items: center; justify-content: center; gap: 5px; }
button { border: 0; border-radius: 8px; padding: 5px; color: var(--text); background: var(--surface-soft); font-size: 12px; }
button:hover { background: var(--accent-soft); color: var(--accent-hover); }
.poster, .screen {
  position: relative; overflow: hidden; width: 100%; aspect-ratio: 16/9; padding: 0;
  background: linear-gradient(145deg,var(--accent-soft),var(--surface-soft));
  color: var(--muted); border: 1px solid var(--border); border-radius: 10px;
}
.poster { flex-direction: column; }
.poster:hover { border-color: var(--accent); box-shadow: 0 3px 10px var(--accent-glow); }
img, video { position: absolute; inset: 0; width: 100%; height: 100%; }
img { object-fit: cover; }
video { object-fit: contain; }
.badge, .time { position: absolute; background: var(--surface); color: var(--text); backdrop-filter: blur(12px); }
.badge { top: 50%; left: 50%; transform: translate(-50%,-50%); width: 34px; height: 34px; border-radius: 50%; }
.compact .badge { width: 25px; height: 25px; }
.poster:not(:has(img)) .badge { top: 6px; left: 6px; transform: none; }
.time { bottom: 3px; right: 3px; padding: 1px 5px; font: 11px/1.45 "Segoe UI", sans-serif; font-variant-numeric: tabular-nums; border-radius: 5px; }
.controls { justify-content: flex-end; }
.controls small { margin-right: auto; }
.retry { font-size: 11px; color: var(--muted); }
strong { font-size: 13px; line-height: 1.5; }
small { font-size: 11px; line-height: 1.55; color: var(--muted); overflow-wrap: anywhere; }
p { margin: 0; font-size: 12px; color: var(--error-text); }
</style>
