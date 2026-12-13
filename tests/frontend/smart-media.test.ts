import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { describe, expect, it, vi } from 'vitest';
import SmartPanel from '../../apps/framework/frontend/src/companions/SmartPanel.vue';
import { createPanelMedia, viewLabel } from '../../apps/framework/frontend/src/companions/panel-media';
import type { SmartMedia, SmartSnapshot, SmartView } from '../../apps/framework/frontend/src/companions/smart';

const media: SmartMedia = {
  type: 'video', title: '日落', author: '旅人', episodeId: 'demo', duration: '03:05', inline: true, views: 1234,
};
function render(view: SmartView, item: SmartMedia, selectedId = '') {
  const snapshot: SmartSnapshot = {
    v: 1, name: '阿沐', summary: '', topicId: 't', topics: [{id:'t',title:'初次见面'}],
    messages: [{id: 'post', role: 'assistant', kind: 'proactive', text: '一起看吧', media: item}],
    events: [{id: 'trip', kind: 'share', at: 1, title: '刚看完', text: '海边很美', media: item, episodeId: 'demo'}],
  };
  return renderToString(createSSRApp(SmartPanel, {
    snapshot, view, selectedId, unread: [], pinned: false, busy: false, sentRequestId: '', failure: '',
  }));
}

describe('独立小窗媒体', () => {
  it('offers one inline video action in each view, without preloading a stream', async () => {
    for (const html of [await render('chat',media), await render('feed',media), await render('feed',media,'trip')]) {
      expect(html).toContain('播放视频 日落');
      expect(html).toContain('03:05');
      expect(html).toContain('播放');
      expect(html).not.toContain('<video');
      expect(html).not.toContain('<iframe');
    }
  });

  it('uses external actions for articles and videos without a local stream', async () => {
    const article = await render('feed',{...media, type:'article',inline:false, duration:undefined, views:undefined});
    expect(article).toContain('打开文章 日落');
    expect(article).not.toContain('播放视频');
    expect(await render('chat',{...media,inline:false})).toContain('在原网页播放 日落');
    expect(viewLabel(undefined)).toBe('');
    expect(viewLabel(-1)).toBe('');
    expect(viewLabel(0)).toBe('0 播放');
    expect(viewLabel(12345)).toContain('万');
  });

  it('loads covers once across surfaces, skips invisible items, and clears playback on hide', async () => {
    const fetch = vi.fn(async () => ({coverDataUrl:'test'}));
    const session = createPanelMedia(fetch);
    await Promise.all([session.cover('demo',()=>true),session.cover('demo',()=>true),session.cover('offscreen',()=>false)]);
    expect(fetch.mock.calls).toEqual([['demo','cover']]);
    session.playing.value = Symbol();
    const stale = session.cover('other',()=>true);
    session.clear();
    expect(session.playing.value).toBeUndefined();
    expect(await stale).toBeNull();
    await session.cover('demo',()=>true);
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('allows retry without poisoning the queue after an unavailable cover', async () => {
    const fetch = vi.fn(async () => ({coverDataUrl:'valid'})).mockRejectedValueOnce(new Error('offline'));
    const session = createPanelMedia(fetch);
    await expect(session.cover('demo',()=>true)).rejects.toThrow('offline');
    expect(await session.cover('demo',()=>true)).toEqual({coverDataUrl:'valid'});
    session.forget('demo');
    await session.cover('demo',()=>true);
    expect(fetch).toHaveBeenCalledTimes(3);
  });
});
