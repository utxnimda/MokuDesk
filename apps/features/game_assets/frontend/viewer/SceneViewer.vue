<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Bone, Box, Boxes, FolderOpen, ImagePlus, Pause, Play, Repeat2, RotateCcw,
  StepBack, StepForward } from '@lucide/vue';
import type { LimitedHost } from '../../../../framework/module-sdk/src/index';
import { leaf, number, type Preview } from '../assets';
import FileChooser from './FileChooser.vue';
import MotionList from './MotionList.vue';
import type { Asset } from './source';
import { useScene } from './useScene';

const props = defineProps<{ host: LimitedHost; asset: Asset; expanded: boolean }>();
const emit = defineEmits<{ info: [entry: Preview['entry']]; fallback: []; ready: [] }>();
const mount = ref<HTMLElement>();
const { stage, model, modelFile, busy, issue, motions, bound, playing, time,
  loop, speed, skeleton, wire, picker, slot, materials, warnings, pick, seek, toggle } =
  useScene(props.host, props.asset, mount, entry => emit('info', entry), () => emit('fallback'));
const { choices, selected, takeNames, take, pending, listing, problem, advisory, select, chooseTake } = motions;
const maps = computed(() => materials.value.filter(m => m.main).length);
watch([model, bound], () => { if (model.value && !issue.value) emit('ready'); });
const duration = computed(() => bound.value?.clip.duration ?? 0);
const fps = computed(() => bound.value?.fps ?? 30);
function changeTake(event: Event) {
  const field = event.target as HTMLSelectElement;
  chooseTake(Number(field.value));
  field.value = String(take.value);
}
function rate(event: Event) {
  speed.value = Number((event.target as HTMLSelectElement).value);
  stage.value!.player.speed = speed.value;
}
</script>

<template>
  <section class="viewer" :class="{ wide: expanded }" aria-label="模型与动作">
    <div class="viewport" v-show="model || busy">
      <div ref="mount" class="canvas" />
      <template v-if="stage && model">
        <div class="views">
          <button title="重置视角" @click="stage.orient()"><RotateCcw /></button>
          <button @click="stage.orient('front')">正</button>
          <button @click="stage.orient('side')">侧</button>
          <button @click="stage.orient('top')">顶</button>
        </div>
        <div class="views modes">
          <button title="线框" :aria-pressed="wire" @click="stage.wireframe(wire = !wire)"><Boxes /></button>
          <button title="骨骼" :disabled="!model.bones" :aria-pressed="skeleton" @click="stage.skeleton(skeleton = !skeleton)"><Bone /></button>
        </div>
        <span v-if="!bound" class="legend">拖动旋转 · 滚轮缩放 · 右键平移</span>
      </template>
      <span v-if="busy" role="status">{{ busy }}</span>
    </div>
    <div class="controls">
      <div v-if="model" class="viewer-stats">
        <span>{{ model.meshes }} 网格</span><span>{{ number(model.triangles) }} 三角面</span>
        <span>{{ model.bones }} 骨骼</span><span>{{ materials.length }} 材质</span><span>{{ maps }} 主贴图</span>
      </div>
      <div class="line">
        <Box />
        <b class="clip" :title="modelFile?.path">{{ modelFile ? leaf(modelFile.path) : '配套模型' }}</b>
        <button class="md-btn" :disabled="!!busy" @click="picker = 'model'"><FolderOpen />{{ model ? '换模型' : '选择模型' }}</button>
      </div>
      <template v-if="stage && model">
        <MotionList :key="model.tree.uuid" :choices :selected :pending :listing :disabled="!!busy"
          :playing :problem :advisory @select="select" @pick="picker = 'motion'" @refresh="motions.refresh" />
        <select v-if="takeNames.length > 1" :value="take" aria-label="文件内的片段"
          :disabled="!!pending || !!busy" @change="changeTake">
          <option v-for="(name, i) in takeNames" :value="i" :key="i">{{ name }}</option>
        </select>
        <div v-if="bound" class="transport">
          <div class="line readout">
            <span>轨道 {{ bound.matched }}/{{ bound.total }} · {{ +fps.toFixed(2) }} fps</span>
            <span>{{ time.toFixed(2) }} / {{ duration.toFixed(2) }} s</span>
          </div>
          <input type="range" aria-label="时间轴" min="0" :max="duration" step="any" :value="time"
            @input="seek(Number(($event.target as HTMLInputElement).value))">
          <div class="line">
            <button class="icon" title="上一帧" @click="seek(time - 1 / fps)"><StepBack /></button>
            <button class="md-btn md-btn-primary transport-play" :title="playing ? '暂停' : '播放'" @click="toggle">
              <Pause v-if="playing" /><Play v-else />
            </button>
            <button class="icon" title="下一帧" @click="seek(time + 1 / fps)"><StepForward /></button>
            <button class="icon" title="循环播放" :aria-pressed="loop" @click="stage.player.loop = loop = !loop"><Repeat2 /></button>
            <select aria-label="播放速度" :value="speed" @change="rate">
              <option v-for="value in [0.25, 0.5, 0.75, 1, 1.5, 2]" :key="value" :value="value">{{ value }}×</option>
            </select>
          </div>
        </div>
        <details v-if="materials.length" class="materials" v-memo="[materials, busy]">
          <summary>材质与贴图 <span>{{ maps }}/{{ materials.length }} 已贴图</span></summary>
          <div v-for="(m, i) in materials" :key="i" class="line material">
            <img v-if="m.preview" class="checker" :src="m.preview" :alt="m.main" :title="m.main">
            <i v-else :style="{ backgroundColor: m.tint }" :title="m.tint" />
            <div>
              <b class="clip" :title="m.name">{{ m.name }}</b>
              <span class="clip" :title="m.main">{{ m.main || '纯色 · 无主贴图' }}</span>
              <span v-if="m.extra">{{ m.extra }}</span>
            </div>
            <button class="icon" :title="'为 ' + m.name + ' 选择主贴图'" :disabled="!!busy"
              @click="slot = i; picker = 'texture'"><ImagePlus /></button>
          </div>
          <small>替换仅在本次预览中生效</small>
        </details>
      </template>
      <div v-if="issue" role="alert">{{ issue }}</div>
      <div v-if="warnings.length" class="notes">
        <div v-for="message in warnings" :key="message">{{ message }}</div>
      </div>
    </div>
    <FileChooser v-if="picker" :host :kind="picker" :from="modelFile || asset" @pick="pick" @close="picker = undefined" />
  </section>
</template>

<style scoped>
.viewer { display: grid; gap: 10px; grid-template-columns: minmax(0, 1fr); margin-bottom: 12px; font-size: 12px; }
.viewport {
  overflow: hidden; position: relative; border: 1px solid var(--border); border-radius: 12px;
  height: clamp(275px, 40vh, 560px);
  background: radial-gradient(ellipse at 50% 40%, var(--accent-soft), transparent 78%), var(--surface-soft);
}
.canvas { position: absolute; inset: 0; }
.canvas :deep(canvas) { width: 100%; height: 100%; display: block; cursor: grab; touch-action: none; }
.canvas :deep(canvas:active) { cursor: grabbing; }
.views, .viewport span {
  position: absolute; display: flex; background: var(--surface); border: 1px solid var(--border);
  border-radius: 8px; backdrop-filter: blur(14px); padding: 2px;
}
.views { left: 8px; top: 8px; }
.modes { left: auto; right: 8px; }
.views button { width: 26px; height: 24px; display: grid; place-items: center; border-radius: 6px; }
button[aria-pressed=true], .views button:hover { background: var(--accent-soft); color: var(--accent); }
.viewport span { left: 50%; transform: translateX(-50%); padding: 4px 9px; white-space: nowrap; pointer-events: none; }
.legend { bottom: 8px; font-size: 11px; color: var(--muted); }
.viewport [role=status] { top: 46%; box-shadow: var(--shadow); }
.controls { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.viewer-stats, .line { display: flex; gap: 8px; align-items: center; }
.viewer-stats { flex-wrap: wrap; gap: 3px 10px; color: var(--muted); font-size: 11.5px; }
.line > svg { color: var(--muted); }
.line > b, .line > div, .line > select { flex: 1; min-width: 0; }
.md-btn { flex: none; padding: 4px 9px; }
select {
  background-color: var(--surface-soft); color: var(--text); border: 1px solid var(--control-border); border-radius: 8px;
  height: 31px; padding: 0 6px; font: inherit; cursor: pointer; text-overflow: ellipsis; max-width: 100%;
}
option { background: var(--bg); color: var(--text); }
select:focus-visible { outline: 2px solid var(--accent); }
.transport { background: var(--surface-soft); border-radius: 10px; border: 1px solid var(--border); padding: 10px; }
.transport .line { justify-content: space-between; font-variant-numeric: tabular-nums; gap: 4px; }
.readout { font-size: 11.5px; flex-wrap: wrap; }
.transport input { width: 100%; margin: 8px 0; accent-color: var(--accent); cursor: pointer; }
.transport .transport-play { min-width: 39px; }
.transport select { margin-left: auto; flex: none; width: 72px; }
.materials { border-block: 1px solid var(--border); padding: 9px 0; }
summary { cursor: pointer; font-weight: 600; }
summary span { float: right; font-weight: 400; }
.material { margin: 9px 0; }
.material i, .material img { width: 34px; height: 34px; object-fit: contain; flex: none; border-radius: 6px; border: 1px solid var(--control-border); }
.materials span, small, .notes { color: var(--muted); font-size: 11.5px; }
.notes { line-height: 1.65; overflow-wrap: anywhere; }
.wide .viewport { height: clamp(330px, 59vh, 960px); }
@media(min-width: 845px) {
  .wide { grid-template-columns: minmax(0, 1fr) minmax(310px, 28%); gap: 18px; }
  .wide .viewport { height: max(390px, calc(100vh - 260px)); }
  .wide .controls { gap: 10px; }
}
</style>
