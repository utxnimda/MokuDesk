import { createSSRApp, h } from 'vue';
import { renderToString } from 'vue/server-renderer';
import { expect, it } from 'vitest';
import PartnerReply from '../../apps/features/virtual_partner/frontend/PartnerReply.vue';
import { renderPartnerMarkdown } from '../../apps/features/virtual_partner/frontend/markdown';

const screenshot = '这次“外出”记录里，我读到的是一条 B 站视频的**公开标题和简介**，没有播放视频，也没有发表评论。';

it('renders assistant markdown cleanly through PartnerReply', async () => {
  const html = await renderToString(createSSRApp({ render: () => h(PartnerReply, { text: screenshot }) }));
  expect(html).toContain('<strong>公开标题和简介</strong>');
});

it('renders lists, quotes, tables and code and preserves literal markdown escapes', () => {
  const html = renderPartnerMarkdown('# 标题\n\n- 一级\n  - 二级\n\n> *引述*\n\n| 项 | 值 |\n| --- | --- |\n| A | 2 |\n\n`**字面值**` 与 \\*\\*星号\\*\\*');
  expect(html).toContain('<h1>标题</h1>');
  expect(html.match(/<ul>/g)).toHaveLength(2);
  expect(html).toContain('<blockquote>');
  expect(html).toContain('<em>引述</em>');
  expect(html).toContain('<table>');
  expect(html).toContain('<code>**字面值**</code> 与 **星号**');
});

it('highlights streamed fences without a closing marker and escapes source even for unknown languages', () => {
  const partial = '~~~js\nconst tag = "<script>";\n';
  const html = renderPartnerMarkdown(partial);
  expect(html).toContain('hljs-keyword');
  expect(html).toContain('&lt;script&gt;');
  expect(renderPartnerMarkdown(partial + '~~~')).toBe(html);
  const plain = renderPartnerMarkdown('~~~unknown\n<img src=x onerror=run()>\n~~~');
  expect(plain).not.toContain('<img');
  expect(plain).toContain('&lt;img');
});

it('shows HTTP(S) targets only on request without navigations or remote image loads', () => {
  const html = renderPartnerMarkdown('<img src=x onerror=run()> ![像素](https://track.invalid/x)\n\n[**站点**](https://example.org/?x=1&y=2)\n\n[JS](jav&#x61;script:alert(1)) [相对](../admin) [登录](https://user:secret@example.org/)');
  expect(html).toContain('&lt;img');
  expect(html).toContain('[图片：像素]');
  expect(html).not.toMatch(/<(?:img|iframe|script|a)\b|\bhref=/i);
  expect(html).toContain('data-address="https://example.org/?x=1&amp;y=2"');
  expect(html).toContain('<strong>站点</strong></button>');
  expect(html).not.toMatch(/data-address="(?:javascript:|\.\.|https:\/\/user:)/i);
});
