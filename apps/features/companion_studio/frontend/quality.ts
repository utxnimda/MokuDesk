import { computed, ref, watch, type Ref } from 'vue';
import type { ActionMeta, EngineKind } from './types';

export const masterSize = 4096;
export type UploadKind = 'character' | 'sprite' | 'video';

export function uploadLimitMiB(kind: UploadKind, canvasSize: number) {
  if (kind !== 'video') return 10;
  return canvasSize === masterSize ? 512 : 32;
}

const canvasPresets = [
  { size: 256, label: '轻量' },
  { size: 384, label: '标准' },
  { size: 512, label: '高清' },
  { size: 768, label: '精细' },
  { size: masterSize, label: '4K 母版' },
];

export function useOutputQuality(
  action: Ref<ActionMeta | null>,
  engine: Ref<EngineKind>,
  apiMode: Ref<'edits' | 'generations' | 'chat_image'>,
) {
  const canvas = ref(512);
  const rematteCanvas = ref(512);
  const spriteFps = ref(6);
  const videoFps = ref(12);
  const startSec = ref(0);
  const durationSec = ref(4);
  const maxFrames = ref(48);
  const imageSize = ref('1024x1024');
  const video = computed(() => engine.value === 'local_video' || engine.value === 'free_video');
  const canSizeSheet = computed(() => engine.value === 'shared_sprite' && apiMode.value !== 'chat_image');
  const desktopSize = computed(() => {
    const meta = action.value;
    // A 4K master never goes into the desktop player. Older actions had a single canvas size.
    return meta?.desktopSize ?? (meta?.canvasSize === masterSize ? undefined : meta?.canvasSize);
  });
  const fps = computed({
    get: () => (video.value ? videoFps : spriteFps).value,
    set: (value: number) => { (video.value ? videoFps : spriteFps).value = value; },
  });

  // Older jobs accepted arbitrary canvas sizes. Keep those choices when editing the action.
  const canvasOptions = computed(() => {
    const size = action.value?.canvasSize;
    return size && !canvasPresets.some(p => p.size === size)
      ? [...canvasPresets, { size, label: '原尺寸' }] : canvasPresets;
  });
  watch(action, meta => {
    canvas.value = rematteCanvas.value = meta?.canvasSize ?? 512;
  }, { immediate: true });

  const clipLimit = computed(() => {
    const rate = videoFps.value;
    const count = maxFrames.value;
    if (!Number.isInteger(rate) || rate < 2 || rate > 24 || !Number.isInteger(count) || count < 4 || count > 48 ||
      !Number.isFinite(startSec.value) || startSec.value < 0 || startSec.value > 300 ||
      !Number.isFinite(durationSec.value) || durationSec.value < 0.5 || durationSec.value > 12) return null;
    return Number(Math.min(durationSec.value, count / rate).toFixed(2));
  });
  const generationQuality = computed(() => ({
    canvasSize: canvas.value,
    fps: Number(fps.value),
    ...(video.value ? { startSec: startSec.value, maxFrames: maxFrames.value, durationSec: durationSec.value } : {}),
    ...(canSizeSheet.value && imageSize.value !== '1024x1024' ? { imageSize: imageSize.value } : {}),
  }));

  return {
    canvas, rematteCanvas, canvasOptions, video, fps, startSec, durationSec, maxFrames, clipLimit,
    imageSize, canSizeSheet, generationQuality, desktopSize,
  };
}
