import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc';
import ts from 'typescript';
import * as Vue from 'vue';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import PartnerApp from '../../apps/features/virtual_partner/frontend/PartnerApp.vue';
import PartnerAvatar from '../../apps/features/virtual_partner/frontend/PartnerAvatar.vue';
import PartnerAvatarEditor from '../../apps/features/virtual_partner/frontend/PartnerAvatarEditor.vue';
import PartnerReply from '../../apps/features/virtual_partner/frontend/PartnerReply.vue';
import BehaviorClock from '../../apps/features/virtual_partner/frontend/BehaviorClock.vue';
import EvaluationBar from '../../apps/features/virtual_partner/frontend/EvaluationBar.vue';
import BilibiliActionBar from '../../apps/features/virtual_partner/frontend/BilibiliActionBar.vue';
import AcfunActionBar from '../../apps/features/virtual_partner/frontend/AcfunActionBar.vue';
import BilibiliBooklet from '../../apps/features/virtual_partner/frontend/BilibiliBooklet.vue';
import FeedTagButton from '../../apps/features/virtual_partner/frontend/FeedTagButton.vue';
import BilibiliAccountPanel from '../../apps/features/virtual_partner/frontend/BilibiliAccountPanel.vue';
import AcfunAccountPanel from '../../apps/features/virtual_partner/frontend/AcfunAccountPanel.vue';
import ChatWorkspace from '../../apps/features/virtual_partner/frontend/ChatWorkspace.vue';
import ChatModelPicker from '../../apps/features/virtual_partner/frontend/ChatModelPicker.vue';
import MindSidePanel from '../../apps/features/virtual_partner/frontend/MindSidePanel.vue';
import MemoryWorkspace from '../../apps/features/virtual_partner/frontend/MemoryWorkspace.vue';
import BehaviorWorkspace from '../../apps/features/virtual_partner/frontend/BehaviorWorkspace.vue';
import SettingsWorkspace from '../../apps/features/virtual_partner/frontend/SettingsWorkspace.vue';
import { encodeQrMatrix, qrSvgPath } from '../../apps/features/virtual_partner/frontend/qrcode';
import { resolveSourceBadge, type BootstrapSnapshot, type Episode, type MemoryOverview } from '../../apps/features/virtual_partner/frontend/types';
import type { LimitedHost } from '../../apps/framework/module-sdk/src';

beforeAll(() => {
  const components = {
    PartnerApp, PartnerAvatar, PartnerAvatarEditor, PartnerReply, BehaviorClock,
    EvaluationBar, BilibiliActionBar, AcfunActionBar, BilibiliBooklet, FeedTagButton, BilibiliAccountPanel, AcfunAccountPanel,
    ChatModelPicker, ChatWorkspace, MindSidePanel, MemoryWorkspace, BehaviorWorkspace, SettingsWorkspace,
  };
  for (const [name, component] of Object.entries(components)) {
    const filename = resolve('apps/features/virtual_partner/frontend', name + '.vue');
    const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename });
    const bindings = compileScript(descriptor, { id: name }).bindings;
    const { code, errors } = compileTemplate({
      source: descriptor.template!.content,
      filename,
      id: name,
      compilerOptions: { bindingMetadata: bindings, hoistStatic: false },
    });
    if (errors.length) throw new Error(errors.join('\n'));
    const js = ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
    const exports = {};
    new Function('require', 'exports', js.outputText)((id: string) => {
      if (id !== 'vue') throw new Error(id);
      return Vue;
    }, exports);
    Object.assign(component, exports);
  }
});

class StubEl {
  children: StubEl[] = [];
  parent: StubEl | null = null;
  props: Record<string, any> = {};
  value = '';
  selected = false;
  getRootNode() { return { activeElement: null }; }
  constructor(public readonly tag: string, public text = '') {}
  get options() { return this.children.filter(c => c.tag === 'option'); }
  get label(): string { return this.text + this.children.map(c => c.label).join(''); }
  get nodes(): StubEl[] { return [this, ...this.children.flatMap(c => c.nodes)]; }
  get disabled() { return Boolean(this.props.disabled); }
  addEventListener() {}
  removeEventListener() {}
  focus() {}
  select() {}
  click() { if (!this.disabled && typeof this.props.onClick === 'function') this.props.onClick({ currentTarget: this, target: this }); }
}

const renderer = Vue.createRenderer<StubEl, StubEl>({
  createElement: tag => new StubEl(tag),
  createText: text => new StubEl('#text', text),
  createComment: () => new StubEl('#comment'),
  setText: (el, text) => { el.text = text; },
  setElementText: (el, text) => { el.text = text; el.children = []; },
  parentNode: el => el.parent,
  nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
  patchProp(el, key, _prev, value) { el.props[key] = value; if (key === 'value') el.value = value; },
  insert(el, parent, anchor) {
    if (el.parent) el.parent.children.splice(el.parent.children.indexOf(el), 1);
    el.parent = parent;
    parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, el);
  },
  remove(el) {
    if (el.parent) el.parent.children.splice(el.parent.children.indexOf(el), 1);
    el.parent = null;
  },
});

const mounted: Vue.App[] = [];
afterEach(() => { mounted.splice(0).forEach(a => a.unmount()); vi.unstubAllGlobals(); });
const flush = async () => { await Promise.resolve(); await Vue.nextTick(); await Promise.resolve(); await Vue.nextTick(); };

function sampleEpisode(): Episode {
  return {
    id: 'ep.1',
    kind: 'bilibili',
    title: '水彩雨景速写技巧',
    summary: '演示窗面晕染层次',
    detail: '完整简介内容',
    importance: 7,
    emotion: '好奇',
    sourceUrl: 'https://www.bilibili.com/video/BV1xx411c7mD/',
    sourceRef: 'BV1xx411c7mD',
    meta: { author: '画室笔记', draft: '非常实用的晕染手法！' },
    evaluation: {
      partnerScore: 5,
      partnerAssessment: '步骤清晰',
      partnerLikeIntent: true,
      userLiked: false,
      userScore: null,
      userNote: '',
      updatedAt: null,
    },
    recallCount: 1,
    lastRecalledAt: null,
    consolidated: false,
    archived: false,
    createdAt: 1_796_600_000_000,
    updatedAt: 1_796_600_000_000,
  };
}

function sampleBootstrap(): BootstrapSnapshot {
  const ep = sampleEpisode();
  return {
    identity: {
      id: 'partner-1',
      name: '小满',
      personality: '温和又好奇',
      examples: [],
      avatar: null,
      mood: '好奇',
      energy: 92,
      focus: '水彩折痕',
      interests: ['绘画'],
      quietStart: '23:00',
      quietEnd: '08:00',
      currentTopicId: 'topic-1',
      epoch: 1,
    },
    coreBlocks: [
      { key: 'persona', title: '伙伴自我', content: '温和又好奇', locked: false, version: 1, revisionCount: 0, updatedBy: 'system', updatedAt: 1 },
      { key: 'user_profile', title: '关于你', content: '喜欢画画', locked: false, version: 1, revisionCount: 0, updatedBy: 'user', updatedAt: 1 },
      { key: 'relationship', title: '我们之间', content: '默契伙伴', locked: false, version: 1, revisionCount: 0, updatedBy: 'system', updatedAt: 1 },
    ],
    topics: [{ id: 'topic-1', title: '初次见面' }],
    currentTopicId: 'topic-1',
    messages: [{
      id: 'msg.p1',
      seq: 1,
      topicId: 'topic-1',
      role: 'assistant',
      kind: 'proactive',
      status: 'completed',
      text: '刚去 B 站逛了一圈，看到一条水彩视频。',
      episodeId: ep.id,
      episode: ep,
      refs: { kind: 'bilibili' },
      createdAt: 1_796_600_000_000,
      updatedAt: 1_796_600_000_000,
    }],
    hasOlder: false,
    oldestSeq: 1,
    activeReply: null,
    behaviors: {
      items: [
        {
          id: 'bilibili_explore', title: '逛 B 站', category: '探索发现', summary: '按兴趣发现热门视频',
          enabled: true, autoEnabled: true, postToChat: true, triggerMode: 'random',
          intervalMinutes: 60, randomMinMinutes: 30, randomMaxMinutes: 90,
          dailyTimes: ['12:30'], dailyLimit: 3, attemptsToday: 1, nextAt: 1_800_000_000_000,
          lastRunAt: null, lastStatus: 'completed', lastMessage: '读了《水彩雨景速写技巧》',
        },
        {
          id: 'memory_consolidate', title: '记忆整理与反思', category: '心智沉淀', summary: '提炼事实并写日记',
          enabled: true, autoEnabled: false, postToChat: false, triggerMode: 'daily',
          intervalMinutes: 180, randomMinMinutes: 120, randomMaxMinutes: 240,
          dailyTimes: ['22:30'], dailyLimit: 2, attemptsToday: 0, nextAt: null,
          lastRunAt: null, lastStatus: '', lastMessage: '',
        },
      ],
      activeAutoCount: 1,
      nextAt: 1_800_000_000_000,
      quietHoursActive: false,
      quietStart: '23:00',
      quietEnd: '08:00',
      logs: [],
    },
    memoryStats: { factsCount: 1, episodesCount: 1, goalsCount: 0, coreBlocksCount: 3 },
    recentFacts: [{
      id: 'fact.1', category: 'preference', subject: '颜色', content: '喜欢浅青色',
      confidence: 0.9, importance: 8, sourceEpisodeId: null, supersededBy: null,
      pinned: true, recallCount: 2, createdAt: 1, updatedAt: 1,
    }],
    connection: { source: 'shared', ready: true, hasKey: false, baseUrl: '', model: 'gpt-6.2-astra', sharedProvider: 'codex' },
  };
}

describe('Virtual Partner v1.0.0 rebuilt UI', () => {
  it('keeps rejected drafts and clears only the acknowledged topic and revision', async () => {
    vi.stubGlobal('document', new EventTarget());
    vi.stubGlobal('Document', EventTarget);
    vi.stubGlobal('ShadowRoot', EventTarget);
    const snap = sampleBootstrap();
    const submitted: { topicId: string; text: string; requestId: string }[] = [];
    let reply!: (value: unknown) => void;
    const callWorker = vi.fn(async (method: string, params: any) => {
      if (method === 'partner.bootstrap' || method === 'partner.topic.switch')
        return { ...snap, currentTopicId: params.topicId || snap.currentTopicId };
      if (method === 'partner.chat.send') {
        submitted.push(params);
        if (submitted.length === 1) throw new Error('智能面板正在回复');
        return new Promise(resolve => { reply = resolve; });
      }
      throw new Error('Unexpected RPC: ' + method);
    });
    const root = new StubEl('div');
    const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();
    const el = (label: string) => root.nodes.find(n => n.props['aria-label'] === label)!;
    const input = () => el('给伙伴写消息');
    const type = async (text: string) => {
      input().value = text;
      input().props['onUpdate:modelValue'](text);
      await flush();
    };
    const switchTo = async (value: string) => {
      el('切换话题').props.onChange({ target: { value } });
      await flush();
    };
    await type('保留内容');
    el('发送消息').click();
    await flush();
    expect(input().value).toBe('保留内容');
    expect(root.label).toContain('智能面板正在回复');
    el('发送消息').click();
    await flush();
    await type('新草稿');
    await switchTo('topic-2');
    expect(input().value).toBe('');
    await type('另一话题');
    reply({ status: 'completed', id: 'answer-2' });
    await flush();
    expect(input().value).toBe('另一话题');
    await switchTo(snap.currentTopicId);
    expect(input().value).toBe('新草稿');
    el('发送消息').click();
    await flush();
    expect(input().value).toBe('新草稿');
    reply({ status: 'completed', id: 'answer-3' });
    await flush();
    expect(input().value).toBe('');
    expect(new Set(submitted.map(s => s.requestId)).size).toBe(3);
  });

  it('filters activity by the exact card label across layouts, categories and earlier pages', async () => {
    vi.stubGlobal('document', new EventTarget());
    const snap = sampleBootstrap();
    const base = snap.messages[0];
    const card = (seq: number, kind: Episode['kind'], meta: Episode['meta']) => {
      const episode = { ...sampleEpisode(), id: 'ep' + seq, kind, meta: { ...meta, coverDataUrl: 'data:,' } };
      return { ...base, id: 'msg' + seq, seq, episode, episodeId: episode.id, refs: { kind } };
    };
    snap.messages = [
      card(3, 'bilibili', { cvid: 123 }), card(4, 'acfun', { contentType: 'article' }),
      card(5, 'reflection', {}), card(6, 'bilibili', { contentType: 'inbox' }),
    ];
    snap.hasOlder = true;
    snap.oldestSeq = 3;
    const callWorker = vi.fn(async (method: string) => {
      if (method === 'partner.bootstrap') return snap;
      if (method === 'partner.chat.earlier') return { messages: [card(1, 'bilibili', { contentType: 'article' }), card(2, 'acfun', { contentType: 'moment' })], oldestSeq: 1, hasOlder: false };
      throw new Error('Unexpected RPC: ' + method);
    });
    const root = new StubEl('div');
    const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();
    const byLabel = (parent: StubEl, label: string) => parent.nodes.find(el => el.props['aria-label'] === label)!;
    const button = (parent: StubEl, name: string) => parent.nodes.find(el => el.tag === 'button' && el.label === name)!;
    const click = async (el: StubEl) => { el.click(); await flush(); };
    await click(byLabel(root, '筛选标签：专栏'));
    const feed = byLabel(root, '伙伴动态独立栏目');
    const tags = () => byLabel(feed, '按标签筛选');
    const cards = () => feed.nodes.filter(el => String(el.props.class ?? '').split(' ').includes('vp-feed-item'));
    expect(cards()).toHaveLength(1);
    expect(byLabel(tags(), '筛选标签：专栏').props['aria-pressed']).toBe(true);
    await click(button(feed, '加载更早记录'));
    expect(callWorker).toHaveBeenCalledWith('partner.chat.earlier', { topicId: 'topic-1', beforeSeq: 3 });
    expect(cards()).toHaveLength(2);
    await click(button(byLabel(feed, '动态分类'), '视频/专栏'));
    expect(cards()).toHaveLength(4);
    expect(byLabel(tags(), '筛选标签：消息回复')).toBeUndefined();
    await click(byLabel(tags(), '筛选标签：A站文章'));
    await click(byLabel(feed, '单列横卡视图'));
    expect(cards()).toHaveLength(1);
    expect(cards()[0].nodes.some(el => String(el.props.class ?? '').includes('vp-brow-head'))).toBe(true);
    await click(byLabel(cards()[0], '筛选标签：A站文章'));
    expect(cards()).toHaveLength(4);
    await click(button(byLabel(feed, '动态分类'), '其他'));
    expect(byLabel(cards()[0], '筛选标签：记忆反思日记')).toBeDefined();
    await click(button(byLabel(feed, '动态分类'), '全部'));
    expect(cards()).toHaveLength(6);
  });
  it('observes desktop chat without a second scheduler and retains the visible topic', async () => {
    vi.useFakeTimers();
    try {
      const doc = Object.assign(new EventTarget(), { hasFocus: () => true, hidden: false });
      vi.stubGlobal('document', doc);
      const snap = sampleBootstrap();
      snap.desktopEnabled = true;
      snap.behaviors.nextAt = Date.now();
      snap.messages = [];
      const answer = { ...sampleBootstrap().messages[0], id: 'answer', seq: 2, kind: 'reply' as const,
        episode: null, episodeId: null, refs: {}, text: '桌面消息同步成功' };
      let arrived = false;
      const callWorker = vi.fn(async (method: string) => {
        if (method === 'partner.bootstrap') return { ...snap, messages: arrived ? [answer] : [] };
        if (method === 'partner.desktop.presence') return { enabled: true, messageId: arrived ? answer.id : null,
          status: arrived ? answer.status : null, logId: null, runId: null };
        throw new Error('Unexpected RPC: ' + method);
      });
      const root = new StubEl('div');
      const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
      app.provide(Vue.ssrContextKey, { modules: new Set() });
      app.mount(root);
      mounted.push(app);
      await flush();
      arrived = true;
      await vi.advanceTimersByTimeAsync(1900);
      await flush();
      expect(callWorker).toHaveBeenCalledWith('partner.desktop.presence', { topicId: snap.currentTopicId, reading: true });
      expect(callWorker).toHaveBeenCalledWith('partner.bootstrap', { topicId: snap.currentTopicId });
      expect(callWorker).not.toHaveBeenCalledWith('partner.behaviors.tick', {});
      expect(root.nodes.some(el => String(el.props.innerHTML ?? '').includes(answer.text))).toBe(true);
      doc.hidden = true;
      doc.dispatchEvent(new Event('visibilitychange'));
      await flush();
      expect(callWorker).toHaveBeenCalledWith('partner.desktop.presence', { topicId: snap.currentTopicId, reading: false });
      const count = callWorker.mock.calls.length;
      await vi.advanceTimersByTimeAsync(8000);
      expect(callWorker.mock.calls).toHaveLength(count);
    } finally {
      vi.useRealTimers();
    }
  });

  it('delivers a scheduled check-in as a chat turn in both feed layouts', async () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal('document', new EventTarget());
      vi.stubGlobal('localStorage', {
        getItem: (key: string) => key.endsWith('.splitFeed') ? '1' : null,
        setItem: vi.fn(),
      });
      const snap = sampleBootstrap();
      const base = snap.messages[0];
      const answer = { ...base, id: 'answer', seq: 2, kind: 'reply' as const, episode: null, episodeId: null, refs: {}, text: '明天有空。' };
      const greeting = { ...answer, id: 'checkin', seq: 3, kind: 'proactive' as const, refs: { kind: 'checkin' }, text: '上次说的那幅画，画得怎么样了？' };
      snap.messages.push(answer);
      snap.behaviors.nextAt = Date.now();
      let greeted = false;
      const callWorker = vi.fn(async (method: string) => {
        if (method === 'partner.bootstrap') return { ...snap, messages: greeted ? [...snap.messages, greeting] : [...snap.messages] };
        if (method === 'partner.behaviors.tick') {
          greeted = true;
          return { startedId: 'scheduled-run', startedBehaviorId: 'proactive_checkin', behaviors: { ...snap.behaviors, activeAutoCount: 0 } };
        }
        if (method === 'partner.behaviors.live') return { live: null, behaviors: { ...snap.behaviors, activeAutoCount: 0 } };
        if (method === 'partner.bilibili.cover') return { episode: sampleEpisode(), coverDataUrl: '' };
        throw new Error('Unexpected RPC: ' + method);
      });
      const root = new StubEl('div');
      const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
      app.provide(Vue.ssrContextKey, { modules: new Set() });
      app.mount(root);
      mounted.push(app);
      await flush();
      const transcript = () => root.nodes.find(el => el.props['aria-label'] === '对话消息流')!;
      const hasBody = (el: StubEl, text: string) => el.nodes.some(node => String(node.props.innerHTML ?? '').includes(text));
      expect(transcript().label).toContain('回答');
      expect(hasBody(transcript(), greeting.text)).toBe(false);
      const assertGreeting = () => {
        const turns = transcript().nodes.filter(el => el.tag === 'article' && hasBody(el, greeting.text));
        expect(turns).toHaveLength(1);
        expect(turns[0].nodes.find(el => el.tag === 'small')?.label).toBe('主动');
        expect(turns[0].nodes.some(el => el.props['aria-expanded'] !== undefined)).toBe(false);
      };
      await vi.advanceTimersByTimeAsync(1);
      await flush();
      assertGreeting();
      expect(transcript().label).not.toContain(base.text);
      root.nodes.find(el => el.props['aria-label'] === '切换非直接对话独立栏目')!.click();
      await flush();
      assertGreeting();
    } finally {
      vi.useRealTimers();
    }
  });

  it('renders left identity rail, proactive chat card with like/rating, split right Mind/Behaviors panel, and switches workspaces', async () => {
    vi.stubGlobal('document', new EventTarget());
    const snap = sampleBootstrap();
    const overview: MemoryOverview = {
      coreBlocks: snap.coreBlocks,
      facts: snap.recentFacts,
      episodes: [sampleEpisode()],
      stats: snap.memoryStats,
    };
    const callWorker = vi.fn(async (method: string, args: Record<string, unknown> = {}) => {
      if (method === 'partner.bootstrap') return snap;
      if (method === 'partner.memory.overview') return overview;
      if (method === 'partner.connections') return { activeId: null, profiles: [] };
      if (method === 'partner.bilibili.cover') return { episode: sampleEpisode(), coverDataUrl: 'data:image/webp;base64,UklGRh4AAABXRUJQVlA4' };
      if (method === 'partner.memory.episode.evaluate') {
        const ep = sampleEpisode();
        if (args.liked !== undefined) ep.evaluation.userLiked = Boolean(args.liked);
        if (args.score !== undefined) ep.evaluation.userScore = args.score as number | null;
        return { episode: ep };
      }
      if (method === 'partner.behaviors.configure') return snap.behaviors;
      throw new Error('Unexpected RPC: ' + method);
    });

    const root = new StubEl('div');
    const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();

    // Left rail displays living identity state and 4 main workspaces
    expect(root.label).toContain('小满');
    expect(root.label).toContain('好奇 · 精力 92');
    expect(root.label).toContain('水彩雨景速写技巧');
    expect(root.label).toContain('评 5/5');

    // Expand Plan 4 collapsible booklet strip inside chat before interacting with EvaluationBar
    const bookletBtn = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('展开小册子'));
    expect(bookletBtn).toBeTruthy();
    bookletBtn!.click();
    await flush();
    expect(root.label).toContain('伙伴评 5/5');

    // Like directly inside expanded booklet card
    const likeBtn = root.nodes.find(el => el.tag === 'button' && el.props['aria-label'] === '本地点赞');
    expect(likeBtn).toBeTruthy();
    likeBtn!.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.memory.episode.evaluate', { id: 'ep.1', liked: true });
    expect(root.label).toContain('已点赞');

    // Open split right Mind & Behaviors panel beside Chat
    const splitBtn = root.nodes.find(el => el.tag === 'button' && el.props['aria-label'] === '自主行为');
    expect(splitBtn).toBeTruthy();
    splitBtn!.click();
    await flush();
    expect(root.nodes.some(el => el.tag === 'aside' && el.props['aria-label'] === '自主行为与实时心智面板')).toBe(true);
    expect(root.label).toContain('记忆整理与反思');
    expect(root.label).toContain('喜欢浅青色');

    // Switch to Three-Tier Memory Brain workspace
    const memoryNav = root.nodes.find(el => el.tag === 'button' && el.label.includes('记忆体'));
    memoryNav!.click();
    await flush();
    expect(root.label).toContain('一、核心记忆块（Core Memory）');
    expect(root.label).toContain('二、语义事实与念头');
    expect(root.label).toContain('三、情景记忆时间线');

    // Switch to Behavior Engine workspace
    const behNav = root.nodes.find(el => el.tag === 'button' && el.label.includes('行为引擎'));
    behNav!.click();
    await flush();
    expect(root.label).toContain('外出平台账号与验证');
    expect(root.label).toContain('免打扰');
    expect(root.label).toContain('最近行为轨迹');
    // Inline AcFun login panel expands directly inside Behavior Engine
    const acLoginBtn = root.nodes.find(el => el.tag === 'button' && el.label.includes('立即登录 AcFun'))!;
    expect(acLoginBtn).toBeTruthy();
    acLoginBtn.click();
    await flush();
    expect(root.label).toContain('生成 AcFun 登录二维码');
    // Accordion config drawer expands on demand
    const configBtn = root.nodes.find(el => el.tag === 'button' && el.label.includes('配置') && el.props['aria-expanded'] === false)!;
    expect(configBtn).toBeTruthy();
    configBtn.click();
    await flush();
    expect(root.label).toContain('保存配置');

    // Switch layout from Mode A (Topbar) to Mode B (Companion Side Rail)
    const companionSwitch = root.nodes.find(el => el.tag === 'button' && el.props['aria-label'] === '右侧伴随栏布局');
    expect(companionSwitch).toBeTruthy();
    companionSwitch!.click();
    await flush();
    expect(root.nodes.some(el => el.tag === 'aside' && el.props['aria-label'] === '右侧伴随栏')).toBe(true);
    // Mode B keeps chat open on left while switching right companion rail tabs
    expect(root.label).toContain('水彩雨景速写技巧');
    const railMemTab = root.nodes.find(el => el.tag === 'button' && el.label === '记忆');
    expect(railMemTab).toBeTruthy();
    railMemTab!.click();
    await flush();
    expect(root.label).toContain('一、核心记忆块（Core Memory）');
    expect(root.label).toContain('水彩雨景速写技巧');
  });

  it('fetches and lets user select shared OpenAI-compatible model right inside chat workspace', async () => {
    vi.stubGlobal('document', new EventTarget());
    vi.stubGlobal('Document', EventTarget);
    vi.stubGlobal('ShadowRoot', EventTarget);
    const snap = sampleBootstrap();
    snap.connection = {
      source: 'shared',
      sharedProvider: 'api',
      sharedConfigured: true,
      sharedModels: [],
      ready: false,
      hasKey: false,
      baseUrl: 'https://api.example.invalid/v1',
      model: '',
    };
    const callWorker = vi.fn(async (method: string, args: Record<string, unknown> = {}) => {
      if (method === 'partner.bootstrap') return snap;
      if (method === 'partner.connection.shared.models') {
        return {
          models: ['deepseek-chat', 'gpt-4.1-mini'],
          connection: { ...snap.connection, sharedModels: ['deepseek-chat', 'gpt-4.1-mini'] },
        };
      }
      if (method === 'partner.connection.shared.model') {
        return {
          ...snap.connection,
          sharedModels: ['deepseek-chat', 'gpt-4.1-mini'],
          model: String(args.model),
          ready: true,
        };
      }
      throw new Error('Unexpected RPC: ' + method);
    });

    const root = new StubEl('div');
    const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();

    expect(callWorker).toHaveBeenCalledWith('partner.connection.shared.models', {});
    const picker = root.nodes.find(el => el.props['aria-label'] === '选择通用 AI 模型')!;
    picker.click();
    await flush();
    const search = () => root.nodes.find(el => el.props.role === 'combobox')!;
    const options = () => root.nodes.filter(el => el.props.role === 'option');
    expect(options().map(el => el.label)).toEqual(['deepseek-chat', 'gpt-4.1-mini']);
    search().props['onUpdate:modelValue']('DEEP');
    await flush();
    expect(options().map(el => el.label)).toEqual(['deepseek-chat', '使用自定义 ID · DEEP']);
    search().props.onKeydown({ key: 'Enter', preventDefault() {} });
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.connection.shared.model', { model: 'deepseek-chat' });
    expect(picker.label).toContain('deepseek-chat');
    picker.click();
    await flush();
    expect(options()[0].props['aria-selected']).toBe(true);
    search().props['onUpdate:modelValue']('custom/small');
    await flush();
    options()[0].click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.connection.shared.model', { model: 'custom/small' });
  });

  it('encodes valid local SVG QR code and executes real Bilibili like, favorite, and comment reply from chat card', async () => {
    const sampleUrl = 'https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key=1234567890abcdef1234567890abcdef&from=';
    const qr = encodeQrMatrix(sampleUrl);
    expect(qr.size).toBeGreaterThanOrEqual(37);
    // Top-left 7x7 finder outer ring + center 3x3
    expect(qr.modules[0][0]).toBe(true);
    expect(qr.modules[1][1]).toBe(false);
    expect(qr.modules[3][3]).toBe(true);
    // Dark module at (size - 8, 8)
    expect(qr.modules[qr.size - 8][8]).toBe(true);
    expect(qrSvgPath(sampleUrl).path.length).toBeGreaterThan(200);

    vi.stubGlobal('document', new EventTarget());
    const snap = sampleBootstrap();
    snap.bilibiliAccount = {
      loggedIn: true,
      mid: 999,
      uname: '小满主人',
      defaultFavId: 501,
      favFolders: [{ id: 501, title: '默认收藏夹', mediaCount: 4 }],
      autoActions: { autoLike: false, autoFav: false, autoComment: false, minScore: 4 },
    };
    const callWorker = vi.fn(async (method: string, args: Record<string, unknown> = {}) => {
      if (method === 'partner.bootstrap') return snap;
      if (method === 'partner.bilibili.like') {
        const ep = sampleEpisode();
        ep.meta.remoteActions = { liked: Boolean(args.liked) };
        return { episode: ep, result: { liked: Boolean(args.liked), already: false } };
      }
      if (method === 'partner.bilibili.favorite') {
        const ep = sampleEpisode();
        ep.meta.remoteActions = { liked: true, favorited: Boolean(args.favorited), favFolderTitle: '默认收藏夹' };
        return { episode: ep, result: { favorited: Boolean(args.favorited), folderTitle: '默认收藏夹', already: false } };
      }
      if (method === 'partner.bilibili.comments') {
        return {
          aid: 123456,
          comments: [{ rpid: 8001, root: 8001, author: '画友A', message: '这段留白太棒了', likes: 18, ctime: 1 }],
        };
      }
      if (method === 'partner.bilibili.verify') {
        const ep = sampleEpisode();
        ep.meta.remoteActions = {
          liked: true,
          likeVerified: true,
          favorited: true,
          favVerified: true,
          comments: [{ rpid: 9001, text: '同感', isReply: true, verification: { status: 'public', label: '已核实公开可见', checkedAt: 2 }, createdAt: 1 }],
        };
        return { episode: ep, report: { liked: true, favorited: true, comments: ep.meta.remoteActions.comments } };
      }
      if (method === 'partner.bilibili.stream') {
        return { streamUrl: 'http://127.0.0.1:54321/stream/abc.mp4', bvid: 'BV1xx411c7mD', title: '水彩雨景速写技巧', durationText: '12:40', quality: '720P 高清' };
      }
      if (method === 'partner.bilibili.open') {
        return { opened: true, url: 'https://www.bilibili.com/video/BV1xx411c7mD/' };
      }
      if (method === 'partner.bilibili.cover') {
        const ep = sampleEpisode();
        ep.meta.coverDataUrl = 'data:image/webp;base64,UklGRh4AAABXRUJQVlA4';
        return { episode: ep, coverDataUrl: ep.meta.coverDataUrl };
      }
      throw new Error('Unexpected RPC: ' + method);
    });

    // Add a second proactive reflection card to verify accordion collapse & dedicated feed column toggle
    snap.messages.push({
      id: 'm.proactive.2',
      seq: 2,
      topicId: 't.1',
      role: 'assistant',
      kind: 'proactive',
      status: 'completed',
      text: '今天整理记忆后的简短反思内容。',
      episodeId: null,
      episode: null,
      refs: { kind: 'reflection' },
      createdAt: 2,
      updatedAt: 2,
    });

    const root = new StubEl('div');
    const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();

    // One-click open original Bilibili web page directly from collapsed strip
    const openExtBtn = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('打开原网页'))!;
    expect(openExtBtn).toBeTruthy();
    openExtBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.bilibili.open', { episodeId: 'ep.1' });

    // Both proactive cards start collapsed; expanding the first shows cover thumbnail preview -> click to play inline video
    expect(root.nodes.some(el => el.tag === 'video')).toBe(false);
    const bookletToggle = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('展开小册子'))!;
    bookletToggle.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.bilibili.cover', { episodeId: 'ep.1' });
    const thumbBtn = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('播放视频'))!;
    expect(thumbBtn).toBeTruthy();
    thumbBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.bilibili.stream', { episodeId: 'ep.1' });
    const videoEl = root.nodes.find(el => el.tag === 'video');
    expect(videoEl).toBeTruthy();
    expect(videoEl!.props.src).toBe('http://127.0.0.1:54321/stream/abc.mp4');

    // Expanding the second proactive card collapses the first (accordion behavior)
    const secondToggle = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('展开动态'))!;
    expect(secondToggle).toBeTruthy();
    secondToggle.click();
    await flush();
    expect(root.nodes.some(el => el.tag === 'video')).toBe(false);
    expect(root.label).toContain('今天整理记忆后的简短反思内容');

    // Verify timestamps render on proactive cards and direct messages
    expect(root.nodes.some(el => String(el.props.class || '').includes('vp-msg-time'))).toBe(true);
    // Verify draggable splitters exist when dedicated feed column is open
    const splitFeedBtn = root.nodes.find(el => el.tag === 'button' && el.props['aria-label'] === '切换非直接对话独立栏目')!;
    expect(splitFeedBtn).toBeTruthy();
    splitFeedBtn.click();
    await flush();
    expect(root.nodes.some(el => el.tag === 'aside' && el.props['aria-label'] === '伙伴动态独立栏目')).toBe(true);
    expect(root.nodes.some(el => el.props.role === 'separator' && String(el.props['aria-label'] || '').includes('伙伴动态栏'))).toBe(true);

    // Switch dedicated feed between Plan 1 (Bilibili cover grid) and Plan 2 (history-style horizontal row)
    const rowViewBtn = root.nodes.find(el => el.tag === 'button' && el.props['aria-label'] === '单列横卡视图')!;
    expect(rowViewBtn).toBeTruthy();
    rowViewBtn.click();
    await flush();
    expect(root.nodes.some(el => String(el.props.class || '').includes('vp-brow-head'))).toBe(true);
    const gridViewBtn = root.nodes.find(el => el.tag === 'button' && el.props['aria-label'] === '封面网格视图')!;
    gridViewBtn.click();
    await flush();
    expect(root.nodes.some(el => String(el.props.class || '').includes('vp-bgrid-card'))).toBe(true);

    // Re-expand the first booklet inside the dedicated column to test BilibiliActionBar
    const bookletInFeed = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('展开小册子'))!;
    bookletInFeed.click();
    await flush();

    const biliBar = root.nodes.find(el => el.props['aria-label'] === 'B 站真实互动操作')!;
    expect(biliBar).toBeTruthy();
    const likeBtn = biliBar.nodes.find(el => el.tag === 'button' && el.label.includes('点赞'))!;
    likeBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.bilibili.like', { episodeId: 'ep.1', liked: true });

    const favBtn = biliBar.nodes.find(el => el.tag === 'button' && el.label.includes('收藏'))!;
    favBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.bilibili.favorite', { episodeId: 'ep.1', favorited: true, mediaId: 501 });

    const repliesBtn = biliBar.nodes.find(el => el.tag === 'button' && el.label.includes('评论区'))!;
    repliesBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.bilibili.comments', { episodeId: 'ep.1' });
    expect(root.label).toContain('这段留白太棒了');

    const verifyBtn = biliBar.nodes.find(el => el.tag === 'button' && el.label.includes('确认状态'))!;
    verifyBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.bilibili.verify', { episodeId: 'ep.1' });
    expect(root.label).toContain('已核实公开可见');
  });

  it('renders AcFun outing booklet with banana throw, draft post, and moment post actions', async () => {
    vi.stubGlobal('document', new EventTarget());
    vi.stubGlobal('Document', class {});
    vi.stubGlobal('ShadowRoot', class {});
    const snap = sampleBootstrap();
    snap.acfunAccount = {
      loggedIn: true,
      uid: 778899,
      uname: '小猴',
      level: 6,
      banana: 42,
      bananaGold: 5,
      autoActions: { autoBanana: false, bananaCount: 2, autoComment: false, autoReply: false, autoPost: false, replyQuota: 1, minScore: 4 },
    };
    const acEpisode = {
      id: 'ep.ac.1',
      kind: 'acfun' as const,
      title: '手工做一台复古随身听',
      summary: '机械结构很扎实',
      detail: '节奏克制又细致',
      importance: 7,
      emotion: '开心',
      sourceUrl: 'https://www.acfun.cn/v/ac48123456',
      sourceRef: 'ac48123456',
      meta: {
        platform: 'acfun' as const,
        contentType: 'video' as const,
        acId: 48123456,
        author: '手工老猴',
        durationText: '06:20',
        remoteActions: { bananas: 0, comments: [], momentPost: null },
      },
      evaluation: sampleEpisode().evaluation,
      recallCount: 0,
      lastRecalledAt: null,
      consolidated: false,
      archived: false,
      createdAt: 3,
      updatedAt: 3,
    };
    snap.messages = [{
      id: 'msg.acfun.1',
      seq: 1,
      topicId: 'topic.default',
      role: 'assistant',
      text: '去 A 站逛了一圈，顺手投了两根香蕉。',
      kind: 'proactive',
      status: 'completed',
      refs: { behaviorId: 'acfun_explore' },
      episodeId: 'ep.ac.1',
      episode: acEpisode,
      createdAt: 3,
      updatedAt: 3,
    }];

    const callWorker = vi.fn(async (method: string, params?: Record<string, unknown>) => {
      if (method === 'partner.bootstrap') return snap;
      if (method === 'partner.pet.catalog') return { pets: [] };
      if (method === 'partner.pet.fallback') return { width: 1, height: 1, mime: 'image/png', dataUrl: 'data:image/png;base64,AA==' };
      if (method === 'partner.acfun.open') return { ok: true, url: 'https://www.acfun.cn/v/ac48123456' };
      if (method === 'partner.acfun.banana') {
        const count = Number(params?.count ?? 2);
        return {
          episode: { ...acEpisode, meta: { ...acEpisode.meta, remoteActions: { ...acEpisode.meta.remoteActions, bananas: count } } },
          result: { count, already: false },
          account: { ...snap.acfunAccount!, banana: 40 },
        };
      }
      if (method === 'partner.acfun.post.draft') {
        return { draft: '刚看完复古随身听，机械结构真扎实。' };
      }
      if (method === 'partner.acfun.post') {
        return {
          episode: {
            ...acEpisode,
            meta: {
              ...acEpisode.meta,
              remoteActions: {
                ...acEpisode.meta.remoteActions,
                momentPost: { momentId: 776655, url: 'https://www.acfun.cn/moment/am776655', text: String(params?.content || '') },
              },
            },
          },
        };
      }
      return {};
    });

    const root = new StubEl('div');
    const app = renderer.createApp(PartnerApp, { host: { available: true, callWorker } as unknown as LimitedHost });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();

    // Verify proactive behavior card in main chat stream shows speaker header row + leading source badge
    const proactiveHead = root.nodes.find(el => String(el.props.class || '').includes('vp-proactive-turn'));
    expect(proactiveHead).toBeTruthy();
    expect(proactiveHead!.label).toContain('小满');
    expect(proactiveHead!.label).toContain('AcFun 外出动态');
    const sourceBadgeEl = proactiveHead!.nodes.find(el => String(el.props.class || '').includes('vp-source-badge'));
    expect(sourceBadgeEl).toBeTruthy();
    expect(sourceBadgeEl!.label).toContain('AcFun');
    expect(resolveSourceBadge('bilibili').label).toBe('Bilibili');
    expect(resolveSourceBadge('GitHub').label).toBe('GitHub');

    const openBtn = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('打开原网页'))!;
    expect(openBtn).toBeTruthy();
    openBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.acfun.open', { episodeId: 'ep.ac.1' });

    const toggle = root.nodes.find(el => el.tag === 'button' && String(el.props['aria-label'] || '').startsWith('展开小册子'))!;
    toggle.click();
    await flush();

    const acBar = root.nodes.find(el => el.props['aria-label'] === 'AcFun 真实互动操作')!;
    expect(acBar).toBeTruthy();

    const bananaBtn = acBar.nodes.find(el => el.tag === 'button' && el.label.includes('送香蕉'))!;
    expect(bananaBtn).toBeTruthy();
    bananaBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.acfun.banana', { episodeId: 'ep.ac.1', count: 2 });

    const openPostBtn = acBar.nodes.find(el => el.tag === 'button' && el.label.includes('发动态贴'))!;
    openPostBtn.click();
    await flush();
    const draftBtn = acBar.nodes.find(el => el.tag === 'button' && el.label.includes('伙伴围绕此条拟帖'))!;
    draftBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.acfun.post.draft', { episodeId: 'ep.ac.1' });

    const submitPostBtn = acBar.nodes.find(el => el.tag === 'button' && el.label.includes('发帖到 AcFun'))!;
    submitPostBtn.click();
    await flush();
    expect(callWorker).toHaveBeenCalledWith('partner.acfun.post', {
      episodeId: 'ep.ac.1',
      content: '刚看完复古随身听，机械结构真扎实。',
    });
  });
});
