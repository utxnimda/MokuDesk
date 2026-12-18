<script setup lang="ts">
import { LoaderCircle, Sparkles } from '@lucide/vue';
import { masterSize } from './quality';
import type { MatteMode } from './types';

defineProps<{
  video: boolean;
  local: boolean;
  planningPrompt: boolean;
  canSizeSheet: boolean;
  canvasOptions: { size: number; label: string }[];
  clipLimit: number | null;
  cellSize: string;
  masterHint: string;
  matteModes: MatteMode[];
  matteLabels: Record<MatteMode, string>;
}>();
const emit = defineEmits<{ plan: [] }>();
const startSec = defineModel<number>('startSec', { required: true });
const durationSec = defineModel<number>('durationSec', { required: true });
const maxFrames = defineModel<number>('maxFrames', { required: true });
const actionHint = defineModel<string>('actionHint', { required: true });
const promptEditorOpen = defineModel<boolean>('promptEditorOpen', { required: true });
const customPrompt = defineModel<string>('customPrompt', { required: true });
const gridPreset = defineModel<string>('gridPreset', { required: true });
const imageSize = defineModel<string>('imageSize', { required: true });
const canvas = defineModel<number>('canvas', { required: true });
const genMatteMode = defineModel<MatteMode>('genMatteMode', { required: true });
const fps = defineModel<number>('fps', { required: true });
const genLoopMode = defineModel<'cycle' | 'pingpong'>('genLoopMode', { required: true });
</script>

<template>
  <div v-if="video" class="cs-row-3">
    <label class="cs-field"><span>起始秒数</span><input v-model.number="startSec" type="number" min="0" max="300" step="0.2" /></label>
    <label class="cs-field"><span>截取时长(秒)</span><input v-model.number="durationSec" type="number" min="0.5" max="12" step="0.5" /></label>
    <label class="cs-field"><span>最大帧数</span><input v-model.number="maxFrames" type="number" min="4" max="48" /></label>
  </div>
  <template v-if="!local">
    <label class="cs-field">
      <span>动作内容描述</span>
      <textarea v-model="actionHint" rows="2" maxlength="500" placeholder="描述希望角色做出的具体肢体动作…" />
    </label>

    <div class="cs-row" style="justify-content:space-between">
      <button type="button" class="button button-quiet button-small" :disabled="planningPrompt" @click="emit('plan')">
        <LoaderCircle v-if="planningPrompt" :size="12" class="spinning" />
        <Sparkles v-else :size="12" />
        预览 / 编辑发送给模型的完整提示词
      </button>
      <button v-if="promptEditorOpen" type="button" class="button button-quiet button-small" @click="promptEditorOpen = false">收起提示词</button>
    </div>
    <label v-if="promptEditorOpen" class="cs-field">
      <span>自定义最终提示词（留空则按上方描述自动构建）</span>
      <textarea v-model="customPrompt" rows="3" maxlength="3000" />
    </label>
  </template>

  <div :class="canSizeSheet ? 'cs-row-3' : 'cs-row-2'">
    <label v-if="!video" class="cs-field">
      <span>精灵表网格</span>
      <select v-model="gridPreset">
        <option value="2x2">2×2（4 帧）</option>
        <option value="3x2">3×2（6 帧，推荐）</option>
        <option value="4x2">4×2（8 帧）</option>
      </select>
    </label>
    <label v-if="canSizeSheet" class="cs-field">
      <span>AI 精灵表尺寸</span>
      <select v-model="imageSize">
        <option value="1024x1024">1024×1024（默认）</option>
        <option value="1536x1024">1536×1024（横版）</option>
        <option value="1024x1536">1024×1536（竖版）</option>
      </select>
    </label>
    <label class="cs-field">
      <span>输出画布</span>
      <select v-model="canvas" aria-label="生成输出画布">
        <option v-for="p in canvasOptions" :key="p.size" :value="p.size">{{ p.size }}×{{ p.size }}（{{ p.label }}）</option>
      </select>
    </label>
    <p v-if="video && clipLimit !== null" class="cs-muted cs-field-hint">
      按 {{ fps }} FPS 最多截取约 {{ clipLimit }} 秒。
    </p>
    <p v-else-if="video" class="cs-muted cs-field-hint" role="alert">起点 0–300 秒，时长 0.5–12 秒，帧数 4–48，帧率 2–24。</p>
  </div>
  <p v-if="canSizeSheet" class="cs-muted">
    每格约 {{ cellSize }} 像素。大尺寸需模型支持，费用可能变化。
  </p>
  <p v-if="canvas === masterSize" class="cs-muted cs-master-hint">
    {{ masterHint }}放大画布无法补回源图细节。
  </p>
  <div class="cs-row-3">
    <label class="cs-field">
      <span>初始去背景方式</span>
      <select v-model="genMatteMode">
        <option v-for="m in matteModes" :key="m" :value="m">{{ matteLabels[m] }}</option>
      </select>
    </label>
    <label class="cs-field">
      <span>帧率 (FPS)</span>
      <input v-model.number="fps" type="number" min="2" max="24" />
    </label>
    <label class="cs-field">
      <span>循环方式</span>
      <select v-model="genLoopMode">
        <option value="pingpong">往返平滑呼吸</option>
        <option value="cycle">首尾循环</option>
      </select>
    </label>
  </div>
</template>
