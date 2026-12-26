import { computed, ref, shallowRef } from 'vue';
import type { Group } from 'three';
import { errorMessage, type LimitedHost } from '../../../../framework/module-sdk/src/index';
import { leaf } from '../assets';
import { bindFbx, bindUnity, type BoundClip } from './animation';
import { loadMotion } from './model';
import type { Asset } from './source';

type Source = { tree: Group; dispose(): void };
export type Choice = {
  id: string; name: string; format: '内置' | 'FBX' | 'Unity' | 'PSA' | 'UE · FBX';
  reason: string; asset?: Asset; index?: number;
};
type Page = {
  items: { path: string; reason: string }[]; next: number | null; total: number; warnings: string[];
};

export function fileChoice(asset: Asset, reason: string): Choice {
  const path = asset.path;
  const format = /\.anim$/i.test(path) ? 'Unity' : /\.psa$/i.test(path) ? 'PSA'
    : reason === 'UE Skeleton' || /(?:^|\/)Saved\/MokuDesk\/UE\//i.test(path) ? 'UE · FBX' : 'FBX';
  const stem = leaf(path).replace(/\.[^.]+$/, '');
  return { asset, id: asset.root + '/' + path, reason, format, name: stem.split('@').at(-1) || stem };
}

/** Keep only metadata until playback. Pages for a replaced model must never enter the current list. */
export async function discoverMotions(host: LimitedHost, file: Asset, signal: AbortSignal,
  append: (choices: Choice[], warnings: string[]) => void) {
  let offset = 0, total: number | undefined;
  const seen = new Set<string>();
  for (;;) {
    signal.throwIfAborted();
    const page: Page = await host.callWorker('gameassets.scene.motions', { ...file, offset });
    signal.throwIfAborted();
    const end = offset + page.items.length;
    if (!Number.isSafeInteger(page.total) || page.total < end || page.total > 16384 ||
      (total !== undefined && page.total !== total) ||
      (page.next === null ? end !== page.total : page.next !== end || end <= offset || end >= page.total)) {
      throw new Error('动作目录已变化或分页异常，请刷新动作列表。');
    }
    total = page.total;
    const rows = page.items.map(({ path, reason }) => {
      if (seen.has(path) || path === file.path || !/\.(anim|fbx|psa)$/i.test(path)) {
        throw new Error('动作目录有重复或无效的文件，请刷新动作列表。');
      }
      seen.add(path);
      return fileChoice({ root: file.root, path }, reason);
    });
    append(rows, page.warnings);
    if (page.next === null) return;
    offset = page.next;
  }
}

/** One model session. Discovery and loading a clip are independent, cancellable operations. */
export function useMotions(host: LimitedHost, apply: (clip?: BoundClip) => void) {
  const embedded = shallowRef<Choice[]>([]), linked = shallowRef<Choice[]>([]), added = shallowRef<Choice[]>([]);
  const choices = computed(() => {
    const items = new Map<string, Choice>();
    for (const c of [...embedded.value, ...linked.value, ...added.value]) if (!items.has(c.id)) items.set(c.id, c);
    return [...items.values()];
  });
  const selected = ref(''), pending = ref(''), problem = ref(''), listing = ref(false);
  const advisory = ref<string[]>([]);
  const takeNames = ref<string[]>([]), take = ref(0);
  const current = computed(() => choices.value.find(c => c.id === selected.value));
  let scan: AbortController | undefined, load: AbortController | undefined;
  let external: Source | undefined, tree: Group | undefined, model: Asset | undefined;

  function reset() {
    scan?.abort();
    load?.abort();
    external?.dispose();
    external = tree = model = undefined;
    embedded.value = linked.value = added.value = [];
    selected.value = pending.value = problem.value = '';
    takeNames.value = advisory.value = [];
    listing.value = false;
    take.value = 0;
  }

  async function refresh() {
    if (!model || pending.value) return;
    scan?.abort();
    scan = new AbortController();
    const { signal } = scan;
    listing.value = true;
    advisory.value = [];
    // Preserve a currently playing file if it disappears during a refresh.
    const previous = current.value;
    added.value = added.value.filter(c => c.reason !== '上次播放');
    if (previous?.asset && !added.value.some(c => c.id === previous.id)) {
      added.value = [...added.value, { ...previous, reason: '上次播放' }];
    }
    linked.value = [];
    try {
      await discoverMotions(host, model, signal, (rows, warnings) => {
        linked.value = [...linked.value, ...rows];
        advisory.value = [...new Set([...advisory.value, ...warnings])];
      });
    } catch (error) {
      if (!signal.aborted) advisory.value.push('动作列表读取失败 · ' + errorMessage(error));
    } finally {
      if (!signal.aborted) {
        const ids = new Set(linked.value.map(c => c.id));
        added.value = added.value.filter(c => !ids.has(c.id));
        listing.value = false;
      }
    }
  }

  function start(file: Asset, target: Group) {
    reset();
    model = file;
    tree = target;
    embedded.value = target.animations.map((clip, index) => ({
      id: 'internal:' + index, index, name: clip.name || '片段 ' + (index + 1), format: '内置', reason: '模型自带',
    }));
    void refresh();
  }

  function bindTake(source: Source, index: number) {
    const clip = source.tree.animations[index];
    if (!clip) throw new Error('此文件没有可播放的动作片段。');
    return bindFbx(tree!, clip, source.tree);
  }

  function chooseTake(index: number) {
    if (!external || !tree || pending.value) return;
    problem.value = '';
    try {
      apply(bindTake(external, index));
      take.value = index;
    } catch (error) { problem.value = errorMessage(error); }
  }

  async function select(id: string) {
    if (!tree) return;
    const item = choices.value.find(c => c.id === id);
    if (id && !item) return;
    load?.abort();
    load = new AbortController();
    const { signal } = load;
    problem.value = '';
    pending.value = id;
    let next: Source | undefined;
    try {
      let clip: BoundClip | undefined;
      if (item?.index !== undefined) clip = bindFbx(tree, tree.animations[item.index], tree);
      else if (item?.asset) {
        const data = await loadMotion(host, item.asset, signal);
        if (typeof data !== 'string') next = data;
        signal.throwIfAborted();
        clip = typeof data === 'string' ? bindUnity(tree, data) : bindTake(data, 0);
      }
      // Commit only after the new clip has actually bound to the current model.
      apply(clip);
      external?.dispose();
      external = next;
      next = undefined;
      takeNames.value = external?.tree.animations.map((v, i) => v.name || '片段 ' + (i + 1)) ?? [];
      take.value = 0;
      selected.value = id;
    } catch (error) {
      if (!signal.aborted) problem.value = (item?.name ?? '动作') + ' · ' + errorMessage(error);
    } finally {
      next?.dispose();
      if (!signal.aborted) pending.value = '';
    }
  }

  function open(file: Asset, reason = '手动选择') {
    const item = fileChoice(file, reason);
    if (!choices.value.some(c => c.id === item.id)) added.value = [...added.value, item];
    return select(item.id);
  }

  return { choices, selected, current, listing, pending, problem, advisory, takeNames, take,
    start, reset, refresh, select, chooseTake, open };
}
