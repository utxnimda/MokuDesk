<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  Check,
  Film,
  ImagePlus,
  KeyRound,
  LoaderCircle,
  PawPrint,
  Plus,
  RefreshCw,
  Scissors,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  X,
} from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import ActionParameters from './ActionParameters.vue';
import StudioPreview from './StudioPreview.vue';
import StudioExport from './StudioExport.vue';
import { registerProject } from './registration';
import { withUpload } from './upload';
import { useActionPreview } from './preview';
import { masterSize, uploadLimitMiB, useOutputQuality } from './quality';
import type {
  ActionId,
  EngineKind,
  JobView,
  MatteMode,
  StudioBootstrap,
  StudioProject,
} from './types';

const props = defineProps<{ host: LimitedHost }>();

const loading = ref(true);
const boot = ref<StudioBootstrap | null>(null);
const error = ref('');
const notice = ref('');

// Active project & new-project creator
const selectedProjectId = ref('');
const creatingOpen = ref(false);
const newLabel = ref('');
const newDesc = ref('由单张立绘生成动作的自定义桌宠');
const newCharFile = ref<File | null>(null);
const newCharLocalPreview = ref('');
const creatingBusy = ref(false);

// Active action & engine tab
const activeAction = ref<ActionId>('idle');
const engineTab = ref<'shared' | 'free' | 'local'>('shared');

// Shared AI controls
const sharedModels = ref<string[]>([]);
const sharedModelsLoading = ref(false);
const sharedTextModel = ref('');
const sharedImageModel = ref('gpt-image-1');
const sharedApiMode = ref<'edits' | 'chat_image' | 'generations'>('edits');
const useAiPlan = ref(true);

// Free model provider controls
const freePresetId = ref('zhipu');
const freeBaseUrl = ref('');
const freeModel = ref('');
const freeApiKey = ref('');
const freeSaving = ref(false);
const freeApiMode = ref<'generations' | 'edits' | 'chat_image'>('generations');

// Local reference video / sprite sheet upload
const localSubMode = ref<'local_video' | 'local_sprite'>('local_video');
const localFile = ref<File | null>(null);
const mediaUploadProgress = ref<number | null>(null);
const videoAccept = '.mp4,.webm,.mov,.gif,.apng,.png,.webp,video/mp4,video/webm,video/quicktime,image/gif,image/apng,image/png,image/webp';

// Action generation parameters
const actionHint = ref('');
const customPrompt = ref('');
const promptEditorOpen = ref(false);
const planningPrompt = ref(false);
const gridPreset = ref('3x2');
const genMatteMode = ref<MatteMode>('green');
const genLoopMode = ref<'cycle' | 'pingpong'>('pingpong');

// Active background job
const activeJob = ref<JobView | null>(null);
const startingJob = ref(false);
const jobBusy = computed(() => startingJob.value || activeJob.value?.status === 'running');
let pollTimer: ReturnType<typeof setTimeout> | undefined;
let disposed = false;

// Preview & zero-cost re-matting state
const rematteBusy = computed(() => activeJob.value?.status === 'running' && activeJob.value.engine === 'rematte');
const rematteMode = ref<MatteMode>('auto');
const rematteTolerance = ref(46);
const rematteFeather = ref(20);
const rematteDespill = ref(true);
const rematteEnclosed = ref(false);
const rematteFps = ref(6);
const rematteLoop = ref<'cycle' | 'pingpong'>('pingpong');

// Export & host registration
const registerBusy = ref(false);

const activeProject = computed<StudioProject | null>(() => {
  const list = boot.value?.projects ?? [];
  return list.find(p => p.id === selectedProjectId.value) ?? list[0] ?? null;
});

const activeActionMeta = computed(() => activeProject.value?.actions[activeAction.value] ?? null);
const { preview, loading: previewLoading, failure: previewFailure, load: loadActionPreview, clear: clearPreview } =
  useActionPreview(props.host, activeProject, activeAction);
const activeFreeConfig = computed(() => boot.value?.freeProviders.configs[freePresetId.value] ?? null);
const activeFreeModelKind = computed<'image' | 'video'>(() => {
  const cfg = activeFreeConfig.value;
  if (!cfg) return 'image';
  const match = cfg.models.find(m => m.id === freeModel.value);
  if (match) return match.kind;
  const lower = freeModel.value.toLowerCase();
  if (lower.includes('video') || lower.includes('i2v') || lower.includes('wan')) return 'video';
  return 'image';
});

const generationEngine = computed<EngineKind>(() => {
  if (engineTab.value === 'local') return localSubMode.value;
  if (engineTab.value === 'free') return activeFreeModelKind.value === 'video' ? 'free_video' : 'free_image';
  return 'shared_sprite';
});
const {
  canvas, rematteCanvas, canvasOptions, video, fps, startSec, durationSec, maxFrames, clipLimit,
  imageSize, canSizeSheet, generationQuality, desktopSize,
} = useOutputQuality(activeActionMeta, generationEngine, sharedApiMode);
const masterHint = '4K 透明母版需更多磁盘空间和处理时间。预览和注册使用另存的播放版，自动适配至 768×768 像素、32 MiB 以内。';
const localLimitMiB = computed(() => uploadLimitMiB(localSubMode.value === 'local_video' ? 'video' : 'sprite', canvas.value));
const localTooLarge = computed(() => engineTab.value === 'local' && (localFile.value?.size ?? 0) > localLimitMiB.value * 1024 * 1024);
const cellSize = computed(() => {
  const [width, height] = imageSize.value.split('x').map(Number);
  const { cols, rows } = parseGrid(gridPreset.value);
  return `${Math.floor(width / cols)}×${Math.floor(height / rows)}`;
});
const smallSource = computed(() => {
  const meta = activeActionMeta.value;
  if (!meta?.subjectWidth || !meta.subjectHeight) return false;
  return Math.max(meta.subjectWidth, meta.subjectHeight) < rematteCanvas.value * 0.88;
});

const matteLabels: Record<MatteMode, string> = {
  auto: '自动四角取色',
  green: '绿幕 (#00FF00)',
  teal: '青绿幕 (#00D4B4)',
  purple: '紫幕 (#AA00D2)',
  white: '纯白底',
  none: '保留原透明/背景',
};

const actionIds: ActionId[] = ['idle', 'walk', 'wave', 'sleep', 'thinking'];

function parseGrid(preset: string): { cols: number; rows: number } {
  const [c, r] = preset.split('x').map(Number);
  return { cols: c || 3, rows: r || 2 };
}

function syncFreePresetFields(pid: string) {
  const cfg = boot.value?.freeProviders.configs[pid];
  if (!cfg) return;
  freeBaseUrl.value = cfg.baseUrl;
  freeModel.value = cfg.model || cfg.models[0]?.id || '';
  freeApiKey.value = '';
}

watch(freePresetId, pid => syncFreePresetFields(pid));

watch(activeAction, act => {
  const preset = boot.value?.actionPresets[act];
  if (preset) {
    actionHint.value = preset.defaultHint;
    genLoopMode.value = preset.defaultLoop;
  }
  customPrompt.value = '';
});

watch(activeActionMeta, meta => {
  if (!meta) return;
  rematteMode.value = meta.matte.mode;
  rematteTolerance.value = meta.matte.tolerance;
  rematteFeather.value = meta.matte.feather;
  rematteDespill.value = meta.matte.despill;
  rematteEnclosed.value = meta.matte.removeEnclosed;
  rematteFps.value = meta.fps;
  rematteLoop.value = meta.loopMode;
}, { immediate: true });

async function loadBootstrap() {
  loading.value = true;
  error.value = '';
  try {
    const data = await props.host.callWorker<StudioBootstrap>('studio.bootstrap', {});
    boot.value = data;
    freePresetId.value = data.freeProviders.activePreset || 'zhipu';
    syncFreePresetFields(freePresetId.value);
    if (data.sharedAi.model) sharedTextModel.value = data.sharedAi.model;
    const preset = data.actionPresets[activeAction.value];
    if (preset && !actionHint.value) {
      actionHint.value = preset.defaultHint;
      genLoopMode.value = preset.defaultLoop;
    }
    if (data.projects.length && !selectedProjectId.value) {
      selectedProjectId.value = data.projects[0].id;
    } else if (!data.projects.length) {
      creatingOpen.value = true;
    }
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    loading.value = false;
  }
}

function onPickNewCharacter(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  newCharFile.value = file;
  if (!newLabel.value.trim()) {
    newLabel.value = file.name.replace(/\.[^.]+$/, '').slice(0, 24) || '我的桌宠';
  }
  if (newCharLocalPreview.value) URL.revokeObjectURL(newCharLocalPreview.value);
  newCharLocalPreview.value = URL.createObjectURL(file);
}

async function createProject() {
  if (!newCharFile.value || !newLabel.value.trim() || creatingBusy.value) return;
  creatingBusy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const created = await withUpload({
      host: props.host, kind: 'character', file: newCharFile.value,
      canvas: canvas.value, disposed: () => disposed,
    }, uploadId => props.host.callWorker<StudioProject>('studio.project.create', {
      label: newLabel.value.trim(), description: newDesc.value.trim(), uploadId,
    }));
    if (boot.value) {
      boot.value.projects = [created, ...boot.value.projects];
    }
    selectedProjectId.value = created.id;
    creatingOpen.value = false;
    newCharFile.value = null;
    newLabel.value = '';
    notice.value = `已创建角色工程「${created.label}」，现在可以生成待机（Idle）等桌宠动作。`;
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    creatingBusy.value = false;
  }
}

async function deleteCurrentProject() {
  const proj = activeProject.value;
  if (!proj) return;
  error.value = '';
  try {
    await props.host.callWorker('studio.project.delete', { projectId: proj.id });
    if (boot.value) {
      boot.value.projects = boot.value.projects.filter(p => p.id !== proj.id);
      selectedProjectId.value = boot.value.projects[0]?.id ?? '';
      if (!boot.value.projects.length) creatingOpen.value = true;
    }
    notice.value = `已删除工程「${proj.label}」。`;
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function fetchSharedModels() {
  if (sharedModelsLoading.value) return;
  sharedModelsLoading.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ models: string[]; savedModel: string }>('studio.models.shared', {});
    sharedModels.value = res.models;
    if (res.savedModel && !sharedTextModel.value) sharedTextModel.value = res.savedModel;
    const imgGuess = res.models.find(m => /image|flux|dall|seedream|kolors|cogview/i.test(m));
    if (imgGuess) sharedImageModel.value = imgGuess;
    notice.value = res.models.length ? `已从 MokuDesk 通用 AI 拉取 ${res.models.length} 个模型。` : '服务商未返回模型列表，可手动输入模型 ID。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    sharedModelsLoading.value = false;
  }
}

async function saveFreeProvider() {
  if (freeSaving.value) return;
  freeSaving.value = true;
  error.value = '';
  notice.value = '';
  try {
    const payload: Record<string, unknown> = {
      presetId: freePresetId.value,
      baseUrl: freeBaseUrl.value.trim(),
      model: freeModel.value.trim(),
    };
    if (freeApiKey.value.trim()) payload.apiKey = freeApiKey.value.trim();
    const updated = await props.host.callWorker<StudioBootstrap['freeProviders']>('studio.free.save', payload);
    if (boot.value) boot.value.freeProviders = updated;
    freeApiKey.value = '';
    notice.value = '免费模型渠道配置已加密保存（DPAPI）。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    freeSaving.value = false;
  }
}

async function clearFreeKey() {
  if (freeSaving.value) return;
  freeSaving.value = true;
  error.value = '';
  try {
    const updated = await props.host.callWorker<StudioBootstrap['freeProviders']>('studio.free.clear', {
      presetId: freePresetId.value,
    });
    if (boot.value) boot.value.freeProviders = updated;
    notice.value = '已清除该渠道本地密钥。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    freeSaving.value = false;
  }
}

async function planPromptNow() {
  const proj = activeProject.value;
  if (!proj || planningPrompt.value) return;
  planningPrompt.value = true;
  error.value = '';
  try {
    const { cols, rows } = parseGrid(gridPreset.value);
    const plan = await props.host.callWorker<{ spritePrompt: string; videoPrompt: string; framePlan: string[] }>('studio.plan.prompt', {
      projectId: proj.id,
      actionId: activeAction.value,
      cols,
      rows,
      matteMode: genMatteMode.value,
      actionHint: actionHint.value.trim(),
      textModel: sharedTextModel.value.trim(),
      useSharedAi: Boolean(boot.value?.sharedAi.configured && sharedTextModel.value.trim()),
    });
    const isVideoEngine = engineTab.value === 'free' && activeFreeModelKind.value === 'video';
    customPrompt.value = isVideoEngine ? plan.videoPrompt : plan.spritePrompt;
    promptEditorOpen.value = true;
    notice.value = '已生成动作提示词，你可以直接微调后再开始生成。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    planningPrompt.value = false;
  }
}

function stopJobPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = undefined;
  }
}

async function startJob(engine: EngineKind) {
  const proj = activeProject.value;
  if (!proj || jobBusy.value) return;
  startingJob.value = true;
  error.value = '';
  notice.value = '';
  try {
    const target = { projectId: proj.id, actionId: activeAction.value, engine };
    const params: Record<string, unknown> = engine === 'rematte' ? {
      ...target,
      matteMode: rematteMode.value,
      tolerance: Number(rematteTolerance.value),
      feather: Number(rematteFeather.value),
      despill: rematteDespill.value,
      removeEnclosed: rematteEnclosed.value,
      fps: Number(rematteFps.value),
      loopMode: rematteLoop.value,
      canvasSize: rematteCanvas.value,
    } : {
      ...target,
      ...parseGrid(gridPreset.value),
      ...generationQuality.value,
      matteMode: genMatteMode.value,
      loopMode: genLoopMode.value,
      actionHint: actionHint.value.trim(),
      customPrompt: customPrompt.value.trim(),
      textModel: sharedTextModel.value.trim(),
      useAiPlan: useAiPlan.value && Boolean(boot.value?.sharedAi.configured && sharedTextModel.value.trim()),
    };
    if (engine === 'shared_sprite') {
      params.imageModel = sharedImageModel.value.trim();
      params.apiMode = sharedApiMode.value;
    } else if (engine === 'free_image' || engine === 'free_video') {
      params.presetId = freePresetId.value;
      params.freeModel = freeModel.value.trim();
      params.apiMode = freeApiMode.value;
    }
    const start = (uploadId?: string) => props.host.callWorker<JobView>(
      'studio.job.start', uploadId ? { ...params, uploadId } : params,
    );
    let job: JobView;
    if (engine === 'local_video' || engine === 'local_sprite') {
      if (!localFile.value) {
        error.value = engine === 'local_video' ? '请先选择本地参考视频或动图。' : '请先选择一个本地动作精灵表图片。';
        return;
      }
      mediaUploadProgress.value = 0;
      job = await withUpload({
        host: props.host, kind: engine === 'local_video' ? 'video' : 'sprite',
        file: localFile.value, canvas: canvas.value, disposed: () => disposed,
        progress: percent => { mediaUploadProgress.value = percent; },
      }, start);
    } else {
      job = await start();
    }
    receiveJob(job);
  } catch (cause) {
    notice.value = '';
    error.value = errorMessage(cause);
  } finally {
    mediaUploadProgress.value = null;
    startingJob.value = false;
  }
}

function receiveJob(view: JobView) {
  if (disposed) return;
  stopJobPoll();
  activeJob.value = view;
  if (view.status === 'running') {
    pollTimer = setTimeout(() => void pollJob(view.jobId), 650);
  } else if (view.status === 'completed' && view.result) {
    replaceProjectInBoot(view.result.project);
    void loadActionPreview(view.result);
    const label = boot.value?.actionPresets[view.actionId]?.short ?? view.actionId;
    const detail = view.engine === 'rematte' ? '已从本地原始帧重新抠图，未消耗 AI 额度' : '生成完成';
    notice.value = `动作「${label}」${detail}（${view.result.meta.frameCount} 帧 · ${view.result.meta.fps} FPS）。`;
  } else if (view.status === 'cancelled') {
    notice.value = '已取消动作处理。';
  } else {
    error.value = view.error || '未取得动作处理结果，请重新打开工程检查。';
  }
}

async function pollJob(jobId: string) {
  try {
    const view = await props.host.callWorker<JobView>('studio.job.poll', { jobId });
    receiveJob(view);
  } catch (cause) {
    stopJobPoll();
    activeJob.value = null;
    error.value = errorMessage(cause);
  }
}

async function cancelJob() {
  if (!activeJob.value || activeJob.value.status !== 'running') return;
  try {
    await props.host.callWorker('studio.job.cancel', { jobId: activeJob.value.jobId });
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

function replaceProjectInBoot(updated: StudioProject) {
  if (!boot.value) return;
  boot.value.projects = boot.value.projects.map(p => (p.id === updated.id ? updated : p));
}

async function deleteActiveAction() {
  const proj = activeProject.value;
  if (!proj || !activeActionMeta.value) return;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ project: StudioProject }>('studio.action.delete', {
      projectId: proj.id,
      actionId: activeAction.value,
    });
    replaceProjectInBoot(res.project);
    if (!activeActionMeta.value) clearPreview();
    notice.value = '已删除该动作。';
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function updatePrimaryAction(val: string) {
  const proj = activeProject.value;
  if (!proj) return;
  try {
    const updated = await props.host.callWorker<StudioProject>('studio.project.update', {
      projectId: proj.id,
      primaryAction: val || null,
    });
    replaceProjectInBoot(updated);
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function registerToMokuDesk(andSelect: boolean) {
  const proj = activeProject.value;
  if (!proj || registerBusy.value) return;
  registerBusy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const registered = await registerProject(props.host, proj.id, andSelect);
    if (andSelect) {
      notice.value = `已将「${registered.label}」注册并立即设为当前 MokuDesk 桌面宠物！`;
    } else {
      notice.value = `已将「${registered.label}」注册到 MokuDesk 宠物列表，可在「设置 → 宠物陪伴」中随时选用。`;
    }
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    registerBusy.value = false;
  }
}

onMounted(() => void loadBootstrap());
onBeforeUnmount(() => {
  disposed = true;
  stopJobPoll();
  if (newCharLocalPreview.value) URL.revokeObjectURL(newCharLocalPreview.value);
});
</script>

<template>
  <div class="cs-shell">
    <header class="cs-topbar">
      <div class="cs-brand">
        <span class="cs-brand-ico"><PawPrint :size="18" aria-hidden="true" /></span>
        <div>
          <h2>桌宠工坊</h2>
          <small>单张角色立绘 → AI / 免费开源模型 / 参考视频 → 透明桌面宠物</small>
        </div>
      </div>

      <div class="cs-topbar-right">
        <select
          v-if="boot?.projects.length"
          v-model="selectedProjectId"
          aria-label="选择桌宠角色工程"
          class="button button-secondary button-small"
          @change="creatingOpen = false"
        >
          <option v-for="p in boot.projects" :key="p.id" :value="p.id">
            {{ p.label }}（{{ Object.keys(p.actions).length }} 个动作）
          </option>
        </select>
        <button type="button" class="button button-secondary button-small" @click="creatingOpen = !creatingOpen">
          <Plus :size="14" />{{ creatingOpen && boot?.projects.length ? '返回当前工程' : '新建角色' }}
        </button>
        <button
          v-if="activeProject && activeProject.actions.idle"
          type="button"
          class="button button-primary button-small"
          :disabled="registerBusy || jobBusy"
          @click="registerToMokuDesk(true)"
        >
          <LoaderCircle v-if="registerBusy" :size="14" class="spinning" />
          <PawPrint v-else :size="14" />
          一键注册并设为桌宠
        </button>
      </div>
    </header>

    <main class="cs-body">
      <div v-if="error" class="alert alert-error" role="alert"><strong>提示</strong><span>{{ error }}</span></div>
      <div v-if="notice" class="alert alert-success" role="status">{{ notice }}</div>
      <p v-if="loading" class="cs-muted">正在读取桌宠工坊配置…</p>

      <!-- Create new character project panel -->
      <section v-else-if="creatingOpen || !activeProject" class="cs-card cs-empty-hero" aria-label="上传角色原型创建桌宠工程">
        <div class="cs-card-head">
          <h3><ImagePlus :size="16" />第一步：上传一张角色原型图</h3>
          <button v-if="boot?.projects.length" type="button" class="button button-quiet button-small" @click="creatingOpen = false"><X :size="14" /></button>
        </div>
        <p class="cs-muted">支持 PNG / JPG / WebP 全身或半身角色立绘（透明底或纯色底效果最佳）。后续可在此角色上分别生成待机、行走、挥手、休息、思考等动作。</p>

        <label class="cs-upload-drop">
          <input type="file" accept="image/png,image/jpeg,image/webp" aria-label="选择角色原图" @change="onPickNewCharacter" />
          <img v-if="newCharLocalPreview" :src="newCharLocalPreview" alt="角色预览" class="cs-char-thumb" style="width:112px;height:112px" />
          <Upload v-else :size="26" />
          <strong>{{ newCharFile ? newCharFile.name : '点击选择一张角色原型图片' }}</strong>
          <span class="cs-muted">单张不超过 10 MB · 自动保留在工坊本地工作区</span>
        </label>

        <div class="cs-row-2">
          <label class="cs-field">
            <span>桌宠名称</span>
            <input v-model="newLabel" type="text" maxlength="48" placeholder="例如：小狐狸阿狸" />
          </label>
          <label class="cs-field">
            <span>简介（可选）</span>
            <input v-model="newDesc" type="text" maxlength="240" placeholder="显示在 MokuDesk 宠物选择卡片中" />
          </label>
        </div>

        <div class="cs-row">
          <button
            type="button"
            class="button button-primary"
            :disabled="!newCharFile || !newLabel.trim() || creatingBusy"
            @click="createProject"
          >
            <LoaderCircle v-if="creatingBusy" :size="15" class="spinning" />
            <Check v-else :size="15" />
            {{ creatingBusy ? '正在导入角色…' : '创建桌宠工程并开始做动作' }}
          </button>
        </div>
      </section>

      <!-- Main 2-column Studio Workspace -->
      <div v-else-if="boot && activeProject" class="cs-grid">
        <!-- LEFT COLUMN: Character, Action Slot, Generation Engine -->
        <div class="cs-col">
          <!-- Character & Action Slots -->
          <section class="cs-card" aria-label="角色与动作槽位">
            <div class="cs-char-banner">
              <img v-if="activeProject.characterPreviewUrl" :src="activeProject.characterPreviewUrl" :alt="activeProject.label" class="cs-char-thumb" />
              <span v-else-if="activeProject.characterPreviewError" role="alert">{{ activeProject.characterPreviewError }}</span>
              <div style="flex:1;min-width:0">
                <div class="cs-row">
                  <strong>{{ activeProject.label }}</strong>
                  <span class="cs-badge">{{ activeProject.petId }}</span>
                </div>
                <p class="cs-muted">{{ activeProject.description }}</p>
              </div>
              <button type="button" class="button button-quiet button-small" title="删除该角色工程" :disabled="jobBusy" @click="deleteCurrentProject">
                <Trash2 :size="14" />
              </button>
            </div>

            <div class="cs-field">
              <span>选择要制作或预览的动作槽位（至少需要「待机」）</span>
              <div class="cs-pill-row" role="group" aria-label="动作槽位">
                <button
                  v-for="act in actionIds"
                  :key="act"
                  type="button"
                  class="cs-pill"
                  :class="{ ready: Boolean(activeProject.actions[act]) }"
                  :aria-pressed="activeAction === act"
                  @click="activeAction = act"
                >
                  <Check v-if="activeProject.actions[act]" :size="12" />
                  <span>{{ boot.actionPresets[act]?.short ?? act }}{{ act === 'idle' ? ' *' : '' }}</span>
                </button>
              </div>
            </div>
          </section>

          <!-- Engine Picker & Config -->
          <section class="cs-card" aria-label="动作生成引擎">
            <div class="cs-card-head">
              <h3><Wand2 :size="15" />生成方式</h3>
              <span class="cs-badge accent">{{ boot.actionPresets[activeAction]?.label }}</span>
            </div>

            <div class="cs-tabs" role="group" aria-label="选择生成方式">
              <button type="button" class="cs-tab" :aria-pressed="engineTab === 'shared'" @click="engineTab = 'shared'">
                <Sparkles :size="13" />MokuDesk AI API
              </button>
              <button type="button" class="cs-tab" :aria-pressed="engineTab === 'free'" @click="engineTab = 'free'">
                <KeyRound :size="13" />免费开源模型
              </button>
              <button type="button" class="cs-tab" :aria-pressed="engineTab === 'local'" @click="engineTab = 'local'">
                <Film :size="13" />参考视频 / 精灵表
              </button>
            </div>

            <!-- Mode 1: MokuDesk Shared AI API -->
            <template v-if="engineTab === 'shared'">
              <p v-if="!boot.sharedAi.configured" class="alert alert-error" role="status">
                尚未在 MokuDesk「设置 → 通用 AI」配置 OpenAI 兼容 API。配置后点此即可直接复用。
              </p>
              <div v-else class="cs-row" style="justify-content:space-between">
                <span class="cs-muted">已连接通用 AI：<code>{{ boot.sharedAi.baseUrl }}</code></span>
                <button type="button" class="button button-secondary button-small" :disabled="sharedModelsLoading" @click="fetchSharedModels">
                  <RefreshCw :size="12" :class="{ spinning: sharedModelsLoading }" />拉取模型列表
                </button>
              </div>

              <div class="cs-row-2">
                <label class="cs-field">
                  <span>图像生成模型 ID（负责出动作精灵表）</span>
                  <input v-model="sharedImageModel" list="cs-shared-models" type="text" placeholder="如 gpt-image-1 / gemini-2.5-flash-image" />
                </label>
                <label class="cs-field">
                  <span>调用接口协议</span>
                  <select v-model="sharedApiMode">
                    <option value="edits">图生图编辑 /images/edits（传原图，推荐）</option>
                    <option value="chat_image">多模态对话出图 /chat/completions（Gemini 等）</option>
                    <option value="generations">文生精灵表 /images/generations</option>
                  </select>
                </label>
              </div>

              <div class="cs-row-2">
                <label class="cs-field">
                  <span>动作编排视觉模型（可选，先读图写分镜）</span>
                  <input v-model="sharedTextModel" list="cs-shared-models" type="text" placeholder="留空则使用内置精确模板" />
                </label>
                <label class="cs-check" style="margin-top:20px">
                  <input v-model="useAiPlan" type="checkbox" />
                  <span>先用视觉模型分析立绘再生成</span>
                </label>
              </div>
              <datalist id="cs-shared-models">
                <option v-for="m in sharedModels" :key="m" :value="m" />
              </datalist>
            </template>

            <!-- Mode 2: Free Open-Source Models -->
            <template v-else-if="engineTab === 'free'">
              <label class="cs-field">
                <span>免费开源模型渠道</span>
                <select v-model="freePresetId">
                  <option v-for="cfg in Object.values(boot.freeProviders.configs)" :key="cfg.id" :value="cfg.id">
                    {{ cfg.label }}{{ cfg.hasKey ? '（已存 Key）' : '' }}
                  </option>
                </select>
              </label>
              <p v-if="activeFreeConfig" class="cs-muted">{{ activeFreeConfig.help }}</p>

              <div class="cs-row-2">
                <label class="cs-field">
                  <span>选择或填写模型 ID</span>
                  <select v-if="activeFreeConfig?.models.length" v-model="freeModel">
                    <option v-for="m in activeFreeConfig.models" :key="m.id" :value="m.id">{{ m.label }}</option>
                  </select>
                  <input v-else v-model="freeModel" type="text" placeholder="输入兼容模型 ID" />
                </label>
                <label class="cs-field">
                  <span>免费 API Key（DPAPI 加密保存）</span>
                  <input
                    v-model="freeApiKey"
                    type="password"
                    autocomplete="new-password"
                    :placeholder="activeFreeConfig?.hasKey ? '已安全保存（留空保留原 Key）' : '粘贴该平台的免费 Key'"
                  />
                </label>
              </div>

              <div class="cs-row">
                <label v-if="freePresetId === 'custom'" class="cs-field" style="flex:1">
                  <span>自定义接口地址</span>
                  <input v-model="freeBaseUrl" type="url" placeholder="http://127.0.0.1:8000/v1" />
                </label>
                <button type="button" class="button button-secondary button-small" :disabled="freeSaving" @click="saveFreeProvider">
                  保存渠道配置
                </button>
                <button v-if="activeFreeConfig?.hasKey" type="button" class="button button-quiet button-small" :disabled="freeSaving" @click="clearFreeKey">
                  清除 Key
                </button>
                <span class="cs-badge accent" style="margin-left:auto">
                  {{ activeFreeModelKind === 'video' ? '图生视频 → 自动转桌宠' : '图/文生动作精灵表' }}
                </span>
              </div>
              <p v-if="activeFreeModelKind === 'video' && !boot.ffmpegAvailable" class="alert alert-error">
                图生视频转桌宠需要系统 PATH 中的 ffmpeg（当前未检测到）。
              </p>
            </template>

            <!-- Mode 3: Local Reference Video / Sprite Sheet -->
            <template v-else>
              <div class="cs-pill-row">
                <button type="button" class="cs-pill" :aria-pressed="localSubMode === 'local_video'" @click="localSubMode = 'local_video'; localFile = null">
                  参考视频 / 动图转桌宠
                </button>
                <button type="button" class="cs-pill" :aria-pressed="localSubMode === 'local_sprite'" @click="localSubMode = 'local_sprite'; localFile = null">
                  现成精灵表切分（PNG / JPG / WebP）
                </button>
              </div>
              <p v-if="localSubMode === 'local_video'" class="cs-muted">
                支持 GIF、APNG（.apng / .png）和动态 WebP。MP4、WebM、MOV 需 ffmpeg（{{ boot.ffmpegAvailable ? '已就绪' : '未检测到' }}）。
              </p>
              <label class="cs-upload-drop" style="padding:16px">
                <input
                  :key="localSubMode"
                  type="file"
                  :accept="localSubMode === 'local_video' ? videoAccept : 'image/png,image/jpeg,image/webp'"
                  @change="localFile = ($event.target as HTMLInputElement).files?.[0] ?? null"
                />
                <Upload :size="20" />
                <strong>{{ localFile ? localFile.name : (localSubMode === 'local_video' ? '选择本地视频或动图' : '选择本地动作精灵表图片') }}</strong>
                <span class="cs-muted">
                  单个文件上限 {{ localLimitMiB }} MiB
                  <template v-if="localSubMode === 'local_video' && canvas !== masterSize"> · 选择 4K 母版可导入至多 512 MiB</template>
                </span>
              </label>
              <p v-if="localTooLarge" class="alert alert-error" role="alert">文件超过当前的 {{ localLimitMiB }} MiB 上限，请选择较小的文件。</p>
            </template>

            <ActionParameters
              v-model:start-sec="startSec" v-model:duration-sec="durationSec" v-model:max-frames="maxFrames"
              v-model:action-hint="actionHint" v-model:custom-prompt="customPrompt" v-model:prompt-editor-open="promptEditorOpen"
              v-model:grid-preset="gridPreset" v-model:image-size="imageSize" v-model:canvas="canvas"
              v-model:gen-matte-mode="genMatteMode" v-model:fps="fps" v-model:gen-loop-mode="genLoopMode"
              :video="video" :local="engineTab === 'local'" :planning-prompt="planningPrompt"
              :can-size-sheet="canSizeSheet" :canvas-options="canvasOptions" :clip-limit="clipLimit"
              :cell-size="cellSize" :master-hint="masterHint" :matte-modes="boot.matteModes"
              :matte-labels="matteLabels" @plan="planPromptNow"
            />

            <!-- Live Progress or Start Button -->
            <div v-if="mediaUploadProgress !== null" class="cs-progress-box" role="status">
              <strong>正在导入本地素材 · {{ mediaUploadProgress }}%</strong>
              <div class="cs-progress-bar"><div class="cs-progress-fill" :style="{ width: mediaUploadProgress + '%' }"></div></div>
            </div>
            <div v-else-if="activeJob?.status === 'running'" class="cs-progress-box" role="status">
              <div class="cs-row" style="justify-content:space-between">
                <strong><LoaderCircle :size="14" class="spinning" style="vertical-align:-2px;margin-right:5px" />{{ activeJob.step }}</strong>
                <button type="button" class="button button-quiet button-small" @click="cancelJob">取消</button>
              </div>
              <div class="cs-progress-bar"><div class="cs-progress-fill" :style="{ width: activeJob.progress + '%' }"></div></div>
              <small class="cs-muted">已用时 {{ Math.max(1, Math.round(activeJob.elapsedMs / 1000)) }}s</small>
            </div>

            <button
              v-else
              type="button"
              class="button button-primary"
              :disabled="jobBusy || registerBusy || localTooLarge || (video && clipLimit === null)"
              @click="startJob(generationEngine)"
            >
              <Wand2 :size="15" />
              生成「{{ boot.actionPresets[activeAction]?.short ?? activeAction }}」动作并转透明桌宠
            </button>
          </section>
        </div>

        <!-- RIGHT COLUMN: Transparent Inspection Stage, Zero-Cost Re-Matte & Registration -->
        <div class="cs-col">
          <StudioPreview
            :label="activeProject.label" :action-label="boot.actionPresets[activeAction]?.short ?? activeAction"
            :active-action-meta="activeActionMeta" :desktop-size="desktopSize" :preview="preview"
            :preview-loading="previewLoading" :preview-failure="previewFailure" @retry="loadActionPreview()"
          />

          <!-- Zero-cost local re-matting -->
          <section v-if="activeActionMeta" class="cs-card" aria-label="零成本重新抠图与调速">
            <div class="cs-card-head">
              <h3><Scissors :size="15" />抠图边缘微调与调速（零 AI 消耗）</h3>
              <button type="button" class="button button-quiet button-small" :disabled="jobBusy" @click="deleteActiveAction">
                <Trash2 :size="13" />删除此动作
              </button>
            </div>
            <div class="cs-row-3">
              <label class="cs-field">
                <span>抠图模式</span>
                <select v-model="rematteMode">
                  <option v-for="m in boot.matteModes" :key="m" :value="m">{{ matteLabels[m] }}</option>
                </select>
              </label>
              <label class="cs-field">
                <span>色差容差 ({{ rematteTolerance }})</span>
                <input v-model.number="rematteTolerance" type="range" min="4" max="130" />
              </label>
              <label class="cs-field">
                <span>边缘羽化 ({{ rematteFeather }})</span>
                <input v-model.number="rematteFeather" type="range" min="0" max="60" />
              </label>
            </div>
            <div class="cs-row-3">
              <label class="cs-field">
                <span>输出画布</span>
                <select v-model="rematteCanvas" aria-label="重新抠图输出画布">
                  <option v-for="p in canvasOptions" :key="p.size" :value="p.size">{{ p.size }}×{{ p.size }}（{{ p.label }}）</option>
                </select>
              </label>
              <label class="cs-field">
                <span>播放 FPS</span>
                <input v-model.number="rematteFps" type="number" min="2" max="24" />
              </label>
              <label class="cs-field">
                <span>循环方式</span>
                <select v-model="rematteLoop">
                  <option value="pingpong">往返平滑</option>
                  <option value="cycle">首尾循环</option>
                </select>
              </label>
            </div>
            <p v-if="rematteCanvas === masterSize && canvas !== masterSize" class="cs-muted cs-master-hint">{{ masterHint }}</p>
            <p v-if="activeActionMeta.canvasSize !== masterSize && (canvas === masterSize || rematteCanvas === masterSize)" class="cs-muted">
              如果该动作保留了旧母版，4K 处理成功后会替换它。删除动作或工程也会删除母版，需要保留时请先复制文件。
            </p>
            <p v-if="smallSource" class="cs-muted">主体像素偏少，放大画布无法增加原图细节。可换用更清晰的视频或更大尺寸的精灵表。</p>
            <div class="cs-row">
              <label class="cs-check"><input v-model="rematteDespill" type="checkbox" /><span>去除边缘溢色</span></label>
              <label class="cs-check"><input v-model="rematteEnclosed" type="checkbox" /><span>抠除内部空隙</span></label>
            </div>
            <button type="button" class="button button-secondary button-small" :disabled="jobBusy || registerBusy" @click="startJob('rematte')">
              <LoaderCircle v-if="rematteBusy" :size="13" class="spinning" />
              <Scissors v-else :size="13" />
              {{ rematteBusy ? '正在重新处理…' : '应用抠图参数并重生成 APNG' }}
            </button>
          </section>

          <StudioExport
            :active-project="activeProject" :presets="boot.actionPresets" :available="Boolean(host.companions)"
            :job-busy="jobBusy" :register-busy="registerBusy"
            @primary="updatePrimaryAction" @register="registerToMokuDesk"
          />
        </div>
      </div>
    </main>
  </div>
</template>
