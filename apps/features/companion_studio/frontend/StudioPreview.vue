<script setup lang="ts">
import { computed, ref } from 'vue';
import { Pause, PawPrint, Play } from '@lucide/vue';
import MasterOutput from './MasterOutput.vue';
import type { ActionMeta, ActionPreview } from './types';

const props = defineProps<{
  label: string;
  actionLabel: string;
  activeActionMeta: ActionMeta | null;
  desktopSize?: number;
  preview: ActionPreview | null;
  previewLoading: boolean;
  previewFailure: string;
}>();
const emit = defineEmits<{ retry: [] }>();

const previewBg = ref<'checker' | 'light' | 'dark'>('checker');
const previewSize = ref<96 | 160 | 256 | 'native'>(160);
const previewPlaying = ref(true);
const previewSrc = computed(() => {
  const current = props.preview;
  if (!current) return '';
  return previewPlaying.value ? current.previewUrl || current.stillUrl : current.stillUrl || current.previewUrl;
});
const previewPixels = computed(() => previewSize.value === 'native' ? props.desktopSize : previewSize.value);
</script>

<template>
  <section class="cs-card" aria-label="透明桌宠实景预览">
    <div class="cs-card-head">
      <h3><PawPrint :size="15" />透明桌宠实景验收</h3>
      <div class="cs-row">
        <button type="button" class="cs-pill" :aria-pressed="previewBg === 'checker'" @click="previewBg = 'checker'">棋盘底</button>
        <button type="button" class="cs-pill" :aria-pressed="previewBg === 'light'" @click="previewBg = 'light'">浅底</button>
        <button type="button" class="cs-pill" :aria-pressed="previewBg === 'dark'" @click="previewBg = 'dark'">深底</button>
      </div>
    </div>

    <div class="cs-stage-wrap">
      <div class="cs-stage" :class="['bg-' + previewBg, { 'cs-native': previewSize === 'native' && previewSrc }]">
        <img
          v-if="previewSrc"
          :src="previewSrc"
          :alt="label"
          class="cs-stage-pet"
          :style="previewPixels ? { width: previewPixels + 'px', height: previewPixels + 'px' } : {}"
        />
        <div v-else-if="!activeActionMeta" class="cs-stage-message">
          <p class="cs-muted">当前「{{ actionLabel }}」槽位尚未生成动作。</p>
          <p class="cs-muted">请在左侧选择生成方式并点击生成，结果将实时展示于此。</p>
        </div>
      </div>
      <span v-if="previewLoading" class="cs-muted" role="status">正在加载动画预览…</span>
      <div v-if="previewFailure" class="alert alert-error" role="alert">
        <span>预览加载失败。{{ previewFailure }}</span>
        <button type="button" class="button button-secondary button-small" @click="emit('retry')">重试预览</button>
      </div>

      <div v-if="preview && activeActionMeta" class="cs-row" style="justify-content:space-between">
        <div class="cs-row">
          <button type="button" class="button button-secondary button-small" :disabled="!preview.previewUrl || !preview.stillUrl" @click="previewPlaying = !previewPlaying">
            <Pause v-if="previewPlaying" :size="13" /><Play v-else :size="13" />
            {{ previewPlaying ? '静态预览' : '播放动画' }}
          </button>
          <button v-for="sz in ([96, 160, 256] as const)" :key="sz" type="button" class="cs-pill" :aria-pressed="previewSize === sz" @click="previewSize = sz">{{ sz }}px</button>
          <button type="button" class="cs-pill" :aria-pressed="previewSize === 'native'" @click="previewSize = 'native'">播放版原尺寸</button>
        </div>
        <span class="cs-muted">{{ activeActionMeta.frameCount }} 帧 · {{ activeActionMeta.fps }} FPS · {{ Math.round(activeActionMeta.fileSize / 1024) }} KB</span>
      </div>
      <div v-if="activeActionMeta" class="cs-dimensions">
        <span v-if="activeActionMeta.sourceWidth && activeActionMeta.sourceHeight">处理帧 <strong>{{ activeActionMeta.sourceWidth }}×{{ activeActionMeta.sourceHeight }}</strong></span>
        <span v-if="activeActionMeta.subjectWidth && activeActionMeta.subjectHeight">主体范围 <strong>{{ activeActionMeta.subjectWidth }}×{{ activeActionMeta.subjectHeight }}</strong></span>
        <span v-if="desktopSize">桌面播放版 <strong>{{ desktopSize }}×{{ desktopSize }}</strong></span>
      </div>
      <MasterOutput v-if="activeActionMeta" :action="activeActionMeta" />

      <div v-if="preview?.frameThumbs.length" class="cs-strip" aria-label="关键帧缩略检查">
        <img v-for="(thumb, idx) in preview.frameThumbs" :key="idx" :src="thumb" :alt="`关键帧 ${idx + 1}`" />
      </div>
    </div>
  </section>
</template>
