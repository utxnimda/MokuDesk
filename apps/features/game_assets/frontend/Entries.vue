<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { ChevronRight, Folder, FolderSymlink, Star } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import { bytes, categories, date, leaf, parent, type Entry, type Mode, type Root } from './assets';

const props = defineProps<{
  host: LimitedHost; root: Root; rows: Entry[]; grid: boolean; mode: Mode; selected?: string;
}>();
const emit = defineEmits<{ choose: [row: Entry]; star: [row: Entry] }>();
const stars = computed(() => new Set(props.root.stars));
const thumbs = ref<Record<string, string>>(Object.create(null));
const errors = ref<Record<string, string>>(Object.create(null));
const supported = /\.(png|jpe?g|bmp|tga|dds|psd|gif|webp|tiff?)$/i;
let active = true;

// One in-flight preview per gallery. Never queue an entire page on the RPC channel.
onMounted(async () => {
  if (!props.grid) return;
  for (const row of props.rows) {
    if (!active) return;
    if (row.category === 'folder' || row.missing || !supported.test(row.path)) continue;
    try {
      const image = await props.host.callWorker<string>('gameassets.thumbnail', { root: props.root.id, path: row.path });
      if (active) thumbs.value[row.path] = image;
    } catch (cause) { errors.value[row.path] = errorMessage(cause); }
  }
});
onBeforeUnmount(() => { active = false; });
</script>

<template>
  <div class="entries md-scroll" :class="grid ? 'gallery' : 'rows'">
    <article v-for="row in rows" :key="row.path" :class="{ selected: selected === row.path, directory: row.category === 'folder' }">
      <button class="entry" :disabled="row.missing" :title="row.path" @click="emit('choose', row)">
        <div class="symbol" :class="[row.category, { checker: thumbs[row.path] }]">
          <img v-if="thumbs[row.path]" :src="thumbs[row.path]" alt="">
          <FolderSymlink v-else-if="row.junction" />
          <Folder v-else-if="row.category === 'folder'" />
          <component v-else :is="categories[row.category][1]" />
        </div>
        <div class="entry-name">
          <strong>{{ leaf(row.path) }}</strong>
          <span v-if="mode !== 'live' && parent(row.path)" class="clip">{{ parent(row.path) }}</span>
        </div>
        <span class="details clip" :title="errors[row.path]">
          {{ row.junction ? '前往实际目录' : row.missing ? '路径失效' : errors[row.path] ? '无缩略图' : categories[row.category][0] }}
          <template v-if="grid && row.category !== 'folder' && !row.missing"> · {{ bytes(row.size) }}</template>
        </span>
        <template v-if="!grid">
          <span class="size">{{ row.category === 'folder' || row.missing ? '—' : bytes(row.size) }}</span>
          <span class="time">{{ row.mtime ? date(row.mtime) : '—' }}</span>
        </template>
        <ChevronRight v-if="grid && row.category === 'folder'" class="chevron" />
      </button>
      <button v-if="!row.junction" class="icon pin" :class="{ highlighted: stars.has(row.path) }"
        :title="stars.has(row.path) ? '取消收藏' : '收藏'" @click="emit('star', row)">
        <Star :fill="stars.has(row.path) ? 'currentColor' : 'none'" />
      </button>
    </article>
  </div>
</template>

<style scoped>
.entries { overflow: auto; min-height: 0; padding: 12px 16px 18px; }
.gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(145px, 100%), 1fr)); gap: 10px; align-content: start; }
article { position: relative; min-width: 0; border: 1px solid var(--border); border-radius: 11px; background: var(--surface-soft); }
article:hover { border-color: var(--control-border); background: var(--surface); }
article.selected { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); background: var(--accent-soft); }
.entry { width: 100%; height: 100%; display: flex; align-items: center; color: var(--text); text-align: left; }
.gallery .entry { flex-direction: column; padding: 7px 7px 11px; gap: 4px; }
.entry-name { min-width: 0; align-self: stretch; }
.entry-name strong { font-size: 13px; font-weight: 600; overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.gallery .entry-name { padding: 4px 4px 0; }
.gallery .details { align-self: flex-start; max-width: 100%; margin-top: auto; padding-left: 4px; }
.entry span { color: var(--muted); font-size: 11px; }
.symbol { display: grid; place-items: center; color: var(--accent); background: var(--accent-soft); flex-shrink: 0; }
.symbol img { width: 100%; height: 100%; object-fit: contain; min-height: 0; }
.gallery .symbol { width: 100%; height: 104px; border-radius: 7px; overflow: hidden; grid-template-rows: minmax(0,1fr); }
.gallery .symbol svg { width: 35px; height: 35px; stroke-width: 1.4; }
.gallery .folder { background: linear-gradient(140deg, var(--accent-soft), transparent); place-items: center start; padding-left: 12px; height: 72px; }
.gallery .folder svg { width: 46px; height: 46px; stroke-width: 1.3; fill: var(--accent-soft); filter: drop-shadow(0 5px 7px var(--accent-glow)); }
.gallery .chevron { position: absolute; right: 10px; bottom: 10px; color: var(--muted); }
.pin { position: absolute; right: 9px; top: 9px; width: 26px; height: 26px; color: var(--muted); }
.gallery .pin { background: var(--surface); }
.pin:not(.highlighted) { opacity: 0; }
article:hover .pin, .pin:focus-visible { opacity: 1; }
.rows { container-type: inline-size; padding-top: 4px; }
.rows article { background: transparent; border-color: transparent; border-bottom-color: var(--border); border-radius: 0; }
.rows article:hover, .rows article.selected { background: var(--accent-soft); border-radius: 7px; }
.rows .entry { padding: 8px 40px 8px 6px; gap: 10px; }
.rows .entry-name { align-self: center; flex: 1; }
.rows .entry-name strong { -webkit-line-clamp: 1; }
.rows .symbol { width: 30px; height: 30px; border-radius: 6px; }
.rows .details { width: 92px; }
.size { width: 76px; text-align: right; }
.time { width: 121px; text-align: right; }
@container(max-width: 615px) { .time { display: none; } }
@container(max-width: 470px) { .rows .details { display: none; } }
@container(max-width: 320px) { .size { display: none; } }
@media(hover: none) { .pin:not(.highlighted) { opacity: 1; } }
</style>
