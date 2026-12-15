import { describe, expect, it } from 'vitest';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import SmartSettings from '../../apps/framework/frontend/src/companions/SmartSettings.vue';
import SmartPanel from '../../apps/framework/frontend/src/companions/SmartPanel.vue';
import { smartDefaults, smartKinds, smartPreset, type SmartEvent, type SmartSnapshot } from '../../apps/framework/frontend/src/companions/smart';

const live: SmartEvent = {
  id: 'run', title: '正在阅读', source: 'bilibili', stage: '阅读中', kind: 'outing', at: 100, text: '阶段详情',
};
const share: SmartEvent = {
  id: 'event', title: '星轨', kind: 'share', at: 99, text: '刚看完 <星轨>。', url: 'https://example.invalid/', episodeId: 'episode',
};
const snapshot: SmartSnapshot = {
  v: 1, name: '阿沐', summary: '', topicId: 'topic', topics: [{ id: 'topic', title: '星空' }],
  messages: [
    { id: '1', role: 'assistant', text: '今晚有流星。', kind: 'proactive' },
    { id: '2', role: 'user', text: '几点开始？' },
    { id: '3', role: 'assistant', text: '晚上八点。', kind: 'reply' },
  ],
  live,
  events: [share, live, { id: 'a', kind: 'proactive', title: '聊天提醒', text: '今晚有流星。', at: 98, messageId: '1', topicId: 'topic' }],
};

function panel(overrides: Record<string, unknown> = {}) {
  return renderToString(createSSRApp(SmartPanel, {
    snapshot, view: 'chat', selectedId: '', unread: ['event', 'a'], pinned: false, busy: false, failure: '', sentRequestId: '',
    ...overrides,
  }));
}

describe('desktop feedback preferences', () => {
  it('starts disabled and only exposes feedback controls when enabled', async () => {
    const settings = smartDefaults();
    const html = await renderToString(createSSRApp(SmartSettings, { settings, summary: 'private settings', busy: false, failure: '' }));
    expect(html).toContain('aria-label="智能陪伴"');
    expect(html).not.toContain('private settings');
    expect(html).not.toContain('按活动调整反馈');
    expect(html).not.toContain(' checked');
  });

  it('renders all five channels for each category and recognizes a custom profile', async () => {
    const settings = { ...smartDefaults(), enabled: true, levels: { ...smartPreset('daily'), share: 'panel' } };
    const html = await renderToString(createSSRApp(SmartSettings, { settings, summary: '', busy: true, failure: '保存失败' }));
    expect(html).toContain('<fieldset disabled');
    expect(html).toContain('保存失败');
    expect(html).toContain('自定义');
    for (const channel of ['record', 'status', 'badge', 'bubble', 'panel']) {
      expect(html.match(new RegExp('<option[^>]*value="' + channel + '"', 'g'))).toHaveLength(smartKinds.length);
    }
    for (const option of ['静音来源', '自动提醒间隔', '全屏游戏', '隐藏消息预览', '气泡阅读方式', '大泡直读', '双态展开', '摘要跳小窗', '桌面聊天栏透明与磨砂', '启用磨砂玻璃质感', '聊天栏不透明度']) {
      expect(html).toContain(option);
    }
  });
});

describe('smart companion transparency and frosted glass', () => {
  it('supports independent opacity, frosted glass, and frameless resize handles on SmartPanel', async () => {
    const clearHtml = await panel({ chatOpacity: 60, chatFrosted: false });
    expect(clearHtml).toContain('data-frosted="false"');
    expect(clearHtml).toContain('--panel-bg-pct:60%');
    expect(clearHtml).toContain('aria-label="通透与磨砂设置"');
    expect(clearHtml).toContain('resize-corner is-se');

    const frostedHtml = await panel({ chatOpacity: 70, chatFrosted: true });
    expect(frostedHtml).toContain('data-frosted="true"');
    expect(frostedHtml).toContain('--panel-bg-pct:55%');
  });
});

describe('smart companion panel', () => {
  it('shows the current topic, existing chat and in-progress text without the feed', async () => {
    const html = await panel({ snapshot: { ...snapshot, reply: { status: 'running', text: '继续观测' } } });
    for (const word of ['阿沐', '星空', '主动', '回答', '几点开始', '继续观测', '回答中…']) expect(html).toContain(word);
    expect(html).toContain('maxlength="4000"');
    expect(html).not.toContain('星轨');
    expect(html).not.toContain('autofocus');
  });

  it('does not present a failed answer as a successful one', async () => {
    const html = await panel({ snapshot: { ...snapshot, reply: { status: 'failed', error: '连接失败', text: '草稿' } } });
    expect(html).toContain('连接失败');
    expect(html).not.toContain('草稿');
    expect(html).not.toContain('回答中…');
  });

  it('deduplicates the live activity, keeps private chat out of the list, and does not embed remote pages', async () => {
    const html = await panel({ view: 'feed' });
    expect(html.match(/正在阅读/g)).toHaveLength(1);
    expect(html).toContain('未读');
    expect(html).toContain('阅读中');
    expect(html).not.toContain('今晚有流星');
    expect(html).not.toContain('example.invalid');
  });

  it('allows explicit discussion and source actions on an expanded episode only', async () => {
    const html = await panel({ view: 'feed', selectedId: 'event' });
    expect(html).toContain('刚看完 &lt;星轨&gt;');
    expect(html).toContain('围绕它聊');
    expect(html).toContain('打开原文');
    expect(html).not.toContain('example.invalid');
    const active = await panel({ view: 'feed', selectedId: 'run' });
    expect(active).toContain('阶段详情');
    expect(active).not.toContain('围绕它聊');
    expect(active).not.toContain('打开原文');
  });

  it('offers a recovery path when the provider is offline', async () => {
    const html = await panel({ snapshot: null, failure: '连接失败 <重试>' });
    expect(html).toContain('连接失败 &lt;重试&gt;');
    expect(html).toContain('打开主界面');
    expect(html).toContain('收起小窗');
    expect(html).not.toContain('正在连接伙伴');
  });
});
