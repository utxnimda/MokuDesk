import { ref } from 'vue';
import type { RequestMedia, MediaResult } from './smart';

export function viewLabel(views?: number) {
  if (!Number.isSafeInteger(views) || views === undefined || views < 0) return '';
  return new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 1 }).format(views) + ' 播放';
}

// One cache per panel, shared across chat, list and detail. A single pending
// cover request keeps slow legacy cover lookups from flooding the worker.
export function createPanelMedia(request: RequestMedia) {
  const playing = ref<symbol>();
  const cache = new Map<string, MediaResult>();
  let generation = 0;
  let queue = Promise.resolve();
  function cover(id: string, needed: () => boolean): Promise<MediaResult | null> {
    const current = generation;
    const load = queue.then(async () => {
      if (!needed() || generation !== current) return null;
      const hit = cache.get(id);
      if (hit) return hit;
      const result = await request(id, 'cover');
      if (generation !== current) return null;
      cache.set(id, result);
      if (cache.size > 32) cache.delete(cache.keys().next().value!);
      return result;
    });
    // The returned promise reports errors to the card. Let later items proceed.
    queue = load.then(() => undefined, () => undefined);
    return load;
  }
  return {
    playing, request, cover, forget: (id: string) => cache.delete(id),
    clear: () => { generation++; playing.value = undefined; cache.clear(); },
  };
}
export type PanelMedia = ReturnType<typeof createPanelMedia>;
