import { describe, expect, it } from 'vitest';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { Feedback } from '../../apps/framework/frontend/src/companions/feedback';
import { emptyReceipt, quickMessage, quickPet } from '../../apps/framework/frontend/src/companions/pet-quick';
import PetBubble from '../../apps/framework/frontend/src/companions/PetBubble.vue';
import {
  smartDefaults, smartPreset, type SmartEvent, type SmartSend, type SmartSettings, type SmartSnapshot,
} from '../../apps/framework/frontend/src/companions/smart';

const settings: SmartSettings = { ...smartDefaults(), enabled: true, levels: smartPreset('bubbles') };
const context = { visible: true, fullscreen: false, locked: false, panelVisible: false };
const chat: SmartEvent = {
  id: 'notice', messageId: 'm', topicId: 'today', kind: 'reply', title: '回答', text: '八点出发。', at: 2,
};
const share: SmartEvent = {
  id: 'trip', kind: 'share', shared: true, episodeId: 'episode', source: 'site', url: 'https://example.invalid/',
  title: '天文馆', text: '今天有展览。', at: 1,
};
const live: SmartEvent = { id: 'live', kind: 'outing', title: '外出', stage: '外出中', text: '正在浏览', at: 3 };
const snapshot: SmartSnapshot = {
  v: 1, name: '阿沐', topicId: 'today', summary: '私人设置',
  topics: [{ id: 'today', title: '今天' }, { id: 'yesterday', title: '昨天' }],
  messages: [
    { id: 'user', role: 'user', text: '私人提问' },
    { id: 'm', role: 'assistant', kind: 'reply', text: chat.text },
  ],
  events: [chat, share],
};
const input: SmartSend = { text: '  要带什么？  ', requestId: 'request', topicId: 'today' };

describe('头像气泡预设', () => {
  it.each([
    [{ ...chat, kind: 'proactive' as const }, 'dialogue', '回一句'],
    [chat, 'dialogue', '回一句'],
    [live, 'cloud', '查看详情'],
    [share, 'cloud', '聊这条'],
    [{ ...share, kind: 'receipt' as const }, 'round', '查看详情'],
  ] as const)('routes $0.kind to a $1 bubble without opening the panel', async (event, shape, action) => {
    const queue = new Feedback();
    queue.update({ ...snapshot, events: [] }, context, settings, 0);
    const next = event === live ? { ...snapshot, events: [], live } : { ...snapshot, events: [event] };
    expect(queue.update(next, context, settings, 1)).toBeUndefined();
    const pet = queue.pet(next, context, settings, 1);
    expect(pet.bubbleStyle).toBe('auto');
    const smart = { ...pet, quick: quickPet(next, context, settings, emptyReceipt(), false) };
    const html = await renderToString(createSSRApp(PetBubble, { smart, active: true, greeting: '', canPlay: true, actions: [] }));
    expect(html).toContain(`data-shape="${shape}"`);
    expect(html).toContain(action);
    expect(html).toContain('展开独立小窗');
    if (event === live) expect(pet.status).toBe('外出中');
  });

  it('preserves a fixed style but conceals the event category in private previews', () => {
    const p: SmartSettings = { ...settings, privacy: true, bubbleStyle: 'round' };
    const queue = new Feedback();
    queue.update({ ...snapshot, events: [] }, context, p, 0);
    queue.update(snapshot, context, p, 1);
    const pet = queue.pet(snapshot, context, p, 1);
    expect(pet.bubbleStyle).toBe('round');
    expect(pet.bubbleLayout).toBe('expanded');
    expect(pet.bubble).toMatchObject({ chat: false, canAsk: false });
    expect(pet.bubble?.kind).toBeUndefined();
    expect(pet.bubble?.text).not.toContain(chat.text);
  });

  it.each([
    ['expanded', 'expanded', null],
    ['expandable', 'expandable', '展开全部'],
    ['summary', 'summary', '查看全文'],
  ] as const)('renders %s bubble reading layout with appropriate overflow affordance', async (bubbleLayout, attr, cue) => {
    const longEvent: SmartEvent = { ...chat, id: 'long-' + bubbleLayout, text: '这是一条比较长的推送内容，用来测试不同气泡阅读方式在桌面上的展示与展开交互。'.repeat(3) };
    const p: SmartSettings = { ...settings, bubbleLayout };
    const queue = new Feedback();
    queue.update({ ...snapshot, events: [] }, context, p, 0);
    queue.update({ ...snapshot, events: [longEvent] }, context, p, 1);
    const pet = queue.pet({ ...snapshot, events: [longEvent] }, context, p, 1);
    expect(pet.bubbleLayout).toBe(bubbleLayout);
    expect(pet.bubble?.text.length).toBeGreaterThan(100);
    const smart = { ...pet, quick: quickPet({ ...snapshot, events: [longEvent] }, context, p, emptyReceipt(), false) };
    const html = await renderToString(createSSRApp(PetBubble, { smart, active: true, greeting: '', canPlay: true, actions: [] }));
    expect(html).toContain(`data-layout="${attr}"`);
    if (cue) expect(html).toContain(cue);
    else expect(html).not.toContain('展开全部');
  });
});

describe('头像窗口数据边界', () => {
  it('sends only the matching read ID, abbreviated answer and recent visible activities', () => {
    const entries = Array.from({ length: 9 }, (_, at) => ({ ...share, at, id: 'entry-' + at }));
    const s: SmartSnapshot = {
      ...snapshot, live, events: [
        live, chat, ...entries, { ...share, id: 'unshared', at: 10, shared: false },
        { ...share, id: 'muted', at: 11, source: 'muted' },
      ],
      messages: [...snapshot.messages.slice(0, 1), { id: 'm', role: 'assistant', kind: 'reply', text: '答'.repeat(241) }],
    };
    const pet = quickPet(s, context, { ...settings, mutedSources: ['muted'] }, emptyReceipt(), false)!;
    expect(pet.replyId).toBe(chat.id);
    expect(pet.reply).toBe('答'.repeat(240));
    expect(pet.feed.map(e => e.id)).toEqual(['live', 'entry-8', 'entry-7', 'entry-6', 'entry-5', 'entry-4']);
    expect(pet.feed[0].canAsk).toBe(false);
    expect(pet.feed[1]).toEqual({ id: 'entry-8', title: share.title, text: share.text, canAsk: true });
    expect(JSON.stringify(pet)).not.toMatch(/私人设置|私人提问|example\.invalid|episode/);
  });

  it('withdraws the view when disabled, locked, hidden or missing a topic', () => {
    for (const ctx of [{ ...context, visible: false }, { ...context, locked: true }]) {
      expect(quickPet(snapshot, ctx, settings, emptyReceipt(), false)).toBeNull();
    }
    expect(quickPet(snapshot, context, smartDefaults(), emptyReceipt(), false)).toBeNull();
    expect(quickPet({ ...snapshot, topicId: '' }, context, settings, emptyReceipt(), false)).toBeNull();
  });

  it('hides previews including streamed text during privacy and fullscreen suppression', () => {
    const s = { ...snapshot, live, reply: { status: 'running', text: '回答片段' } };
    for (const mode of [snapshot, s]) {
      for (const preview of [
        quickPet(mode, context, { ...settings, privacy: true }, emptyReceipt(), false),
        quickPet(mode, { ...context, fullscreen: true }, settings, emptyReceipt(), false),
      ]) {
        expect(preview).toMatchObject({ reply: '', feed: [] });
        expect(preview?.replyId).toBeUndefined();
      }
    }
  });

  it('never marks an unrelated or record-only message as read', () => {
    const restricted: SmartSettings = { ...settings, levels: { ...settings.levels, reply: 'record' } };
    const linked = { ...snapshot, events: [{ ...share, messageId: 'm' }] };
    for (const pet of [
      quickPet(snapshot, context, restricted, emptyReceipt(), false),
      quickPet(linked, context, settings, emptyReceipt(), false),
    ]) {
      expect(pet?.reply).toBe('');
      expect(pet?.replyId).toBeUndefined();
    }
  });

  it('distinguishes pending sends, acknowledgements, streaming and safe failure text', () => {
    const receipt = { ...emptyReceipt(), sentRequestId: 'request', awaitingSnapshot: true };
    expect(quickPet(snapshot, context, settings, emptyReceipt(), true)).toMatchObject({ busy: true, reply: '', sentRequestId: '' });
    expect(quickPet(snapshot, context, settings, receipt, false)).toMatchObject({ busy: true, reply: '', sentRequestId: 'request' });
    const reply = { status: 'running', text: '前文' + '尾'.repeat(240) };
    const streaming = quickPet({ ...snapshot, reply }, context, settings, emptyReceipt(), false);
    expect(streaming).toMatchObject({ busy: true, reply: '尾'.repeat(240) });
    expect(streaming?.replyId).toBeUndefined();
    const failed = { ...snapshot, reply: { status: 'failed', text: '草稿', error: '内部错误' } };
    const pet = quickPet(failed, context, settings, emptyReceipt(), false);
    expect(pet?.failure).toContain('回答未完成');
    expect(JSON.stringify(pet)).not.toMatch(/内部错误|草稿/);
  });
});

describe('头像快捷发送', () => {
  it('resolves the original topic and episode from trusted events only', () => {
    const forged = { ...input, focusEpisodeId: 'untrusted' };
    const plain = { ...input, text: '要带什么？' };
    expect(quickMessage(forged, '', undefined, snapshot, settings)).toEqual(plain);
    const old = { ...chat, topicId: 'yesterday' };
    expect(quickMessage(forged, old.id, old, snapshot, settings)).toEqual({ ...plain, topicId: old.topicId });
    expect(quickMessage(forged, share.id, share, snapshot, settings)).toEqual({ ...plain, focusEpisodeId: share.episodeId });
  });

  it('rejects stale drafts, hidden or unavailable references, and non-discussable activities', () => {
    expect(() => quickMessage({ ...input, topicId: 'yesterday' }, '', undefined, snapshot, settings)).toThrow('话题已切换');
    expect(() => quickMessage(input, chat.id, { ...chat, topicId: 'deleted' }, snapshot, settings)).toThrow('原话题已不可用');
    for (const event of [undefined, chat, { ...share, shared: false }]) {
      expect(() => quickMessage(input, share.id, event, snapshot, settings)).toThrow('提醒已失效');
    }
    for (const event of [live, { ...share, kind: 'receipt' as const }, { ...share, episodeId: undefined }]) {
      expect(() => quickMessage(input, event.id, event, snapshot, settings)).toThrow('不能追问');
    }
  });

  it('requires a request ID and a non-empty message of at most 4000 characters', () => {
    const send = (message?: SmartSend) => quickMessage(message, '', undefined, snapshot, settings);
    for (const invalid of [undefined, { ...input, text: '   ' }, { ...input, requestId: '' }, { ...input, text: '问'.repeat(4001) }]) {
      expect(() => send(invalid)).toThrow();
    }
    expect(send({ ...input, text: '问'.repeat(4000) }).text).toHaveLength(4000);
  });
});
