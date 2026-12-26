<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import { FolderOpen, Maximize2, Minimize2, Play, Star, X } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import { absolute, bytes, categories, date, leaf, type Entry, type Preview, type Root } from './assets';
import MeshView from './MeshView.vue';

const props = defineProps<{ host: LimitedHost; root: Root; row: Entry; expanded: boolean }>();
const emit = defineEmits<{ close: []; star: []; expand: []; locate: [] }>();
const selected = { root: props.root.id, path: props.row.path };
const scene = /\.(fbx|obj|anim|psk|psa|uasset)$/i.test(selected.path);
const SceneViewer = defineAsyncComponent(() => import('./viewer/SceneViewer.vue'));
const sceneInfo = shallowRef<Preview['entry']>();
const fallback = ref(false);
const starred = computed(() => props.root.stars.includes(props.row.path));
const preview = shallowRef<Preview>();
const entry = computed(() => sceneInfo.value ?? preview.value?.entry);
const error = ref('');
const src = ref('');
const percent = ref<number | null>(null);
let active = true;

async function inspect() {
  fallback.value = true;
  if (preview.value) return;
  try {
    const data = await props.host.callWorker<Preview>('gameassets.preview', selected);
    if (active) preview.value = data;
  } catch (cause) { error.value = errorMessage(cause); }
}
onMounted(() => { if (!scene) void inspect(); });
onBeforeUnmount(() => {
  active = false;
  if (src.value) URL.revokeObjectURL(src.value);
});

async function loadMedia() {
  const media = preview.value?.content;
  if (!media || (media.kind !== 'video' && media.kind !== 'audio')) return;
  percent.value = 0;
  error.value = '';
  const parts: BlobPart[] = [];
  try {
    for (let offset = 0; offset < media.size;) {
      const chunk = await props.host.callWorker<{ data: string; next: number }>(
        'gameassets.media', { ...selected, stamp: media.stamp, offset },
      );
      if (!active) return;
      const raw = atob(chunk.data);
      if (!raw.length || offset + raw.length !== chunk.next || chunk.next > media.size) {
        throw new Error('媒体分块长度不符，请重新选择文件。');
      }
      const bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
      parts.push(bytes);
      offset = chunk.next;
      percent.value = Math.round(offset / media.size * 100);
    }
    src.value = URL.createObjectURL(new Blob(parts, { type: media.mime }));
  } catch (cause) { error.value = errorMessage(cause); }
  finally { percent.value = null; }
}

async function reveal() {
  error.value = '';
  try { await props.host.callWorker('gameassets.reveal', selected); }
  catch (cause) { error.value = errorMessage(cause); }
}
</script>

<template>
  <aside class="inspector md-card md-scroll" :class="{ expanded, scene }" aria-label="资源预览">
    <div class="section-title">
      <b>资源预览</b>
      <button class="icon" :class="{ highlighted: starred }" :title="starred ? '取消收藏' : '收藏'" @click="emit('star')">
        <Star :fill="starred ? 'currentColor' : 'none'" />
      </button>
      <button class="icon" :title="expanded ? '还原' : '展开预览'" @click="emit('expand')"><Minimize2 v-if="expanded" /><Maximize2 v-else /></button>
      <button class="icon" title="关闭预览" @click="emit('close')"><X /></button>
    </div>
    <div class="inspector-content">
      <h2>{{ leaf(row.path) }}</h2>
      <p v-if="error" role="alert">{{ error }}</p>
      <SceneViewer v-if="scene" :host :asset="selected" :expanded @info="sceneInfo = $event"
        @fallback="inspect" @ready="fallback = false" />
      <p v-if="!scene && !preview && !error">正在读取文件…</p>
      <template v-if="preview && fallback">
        <div v-if="preview.content.kind === 'image'" class="stage checker">
          <img :src="preview.content.dataUrl" :alt="leaf(row.path)" @click="emit('expand')">
        </div>
        <MeshView v-else-if="preview.content.kind === 'mesh' && preview.content.lines.length" :lines="preview.content.lines" />
        <div v-else-if="preview.content.kind === 'video' || preview.content.kind === 'audio'" class="stage">
          <component v-if="src" :is="preview.content.kind" :src="src" controls preload="metadata"
            @error="error = '当前系统无法解码此媒体，请在原工具中查看。'" />
          <button v-else class="md-btn md-btn-primary" :disabled="percent !== null" @click="loadMedia">
            <Play />{{ percent !== null ? '正在载入 ' + percent + '%' : '载入预览 · ' + bytes(preview.content.size) }}
          </button>
        </div>
        <pre v-else-if="preview.content.kind === 'text'" class="md-scroll">{{ preview.content.text }}</pre>
        <p v-if="preview.content.message" class="hint">{{ preview.content.message }}</p>
      </template>
      <template v-if="entry">
        <p v-if="row.size !== entry.size || row.mtime !== entry.mtime" class="hint">文件已更新，当前显示磁盘上的版本。</p>
        <dl>
          <dt>类型</dt><dd>{{ categories[entry.category][0] }}</dd>
          <dt>文件大小</dt><dd>{{ bytes(entry.size) }}</dd>
          <template v-for="(value, key) in fallback && preview ? preview.content.facts : {}" :key="key">
            <dt>{{ key }}</dt><dd>{{ value }}</dd>
          </template>
          <dt>修改时间</dt><dd>{{ date(entry.mtime) }}</dd>
          <dt>文件属性</dt><dd>{{ entry.readonly ? '只读' : '未设只读' }} · {{ entry.links }} 个硬链接</dd>
          <template v-if="entry.meta">
            <dt>Unity .meta</dt><dd>{{ entry.meta }}</dd>
            <template v-if="entry.guid"><dt>GUID</dt><dd class="mono">{{ entry.guid }}</dd></template>
          </template>
        </dl>
        <p v-if="entry.links > 1" class="hint">多个路径指向同一文件。编辑前请核对共享关系。</p>
      </template>
      <p class="asset-path" title="选中后可复制路径">{{ absolute(root, row.path) }}</p>
      <div class="actions">
        <button class="md-btn" @click="emit('locate')">所在目录</button>
        <button class="md-btn" @click="reveal"><FolderOpen />在资源管理器定位</button>
      </div>
    </div>
  </aside>
</template>

<style scoped>
.inspector { width: clamp(300px, 30vw, 420px); overflow: auto; }
@media(min-width: 971px) { .inspector.scene { width: clamp(342px, 36vw, 540px); } }
.inspector.expanded { position: absolute; inset: 0; width: auto; z-index: 5; background: var(--bg-ambient); }
.section-title { padding: 12px 14px; border-bottom: 1px solid var(--border); }
.inspector-content { padding: 16px; }
h2 { font-size: 15px; margin: 0 0 14px; overflow-wrap: anywhere; }
.stage, pre { display: grid; place-items: center; background-color: var(--surface-soft); border-radius: 10px; min-height: 165px; overflow: hidden; border: 1px solid var(--border); }
pre { display: block; overflow: auto; height: clamp(175px, 33vh, 350px); padding: 12px; line-height: 1.65; font-size: 12px; white-space: pre-wrap; word-break: break-all; }
.expanded pre { height: 56vh; }
img, video, audio { max-width: 100%; max-height: 35vh; }
audio { width: 95%; }
img { cursor: zoom-in; }
.expanded img, .expanded video { max-height: 66vh; cursor: zoom-out; }
.expanded :deep(.mesh canvas) { height: 55vh; }
.hint { color: var(--muted); font-size: 12px; line-height: 1.65; }
dl { display: grid; gap: 10px; grid-template-columns: max-content 1fr; padding: 14px 0; margin: 0; font-size: 12px; line-height: 1.55; }
dt { color: var(--muted); }
dd { margin: 0; overflow-wrap: anywhere; text-align: right; }
.mono { font-family: Consolas, monospace; }
.asset-path { white-space: normal; overflow-wrap: anywhere; padding: 10px; background: var(--surface-soft); border-radius: 8px; color: var(--muted); user-select: all; font-size: 12px; }
.actions { display: flex; flex-wrap: wrap; gap: 6px; }
@media(max-width: 970px) {
  .inspector { position: absolute; inset: 0 0 0 auto; width: min(395px,100%); z-index: 4; background: var(--bg-ambient); }
}
</style>
