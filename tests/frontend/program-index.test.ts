import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc';
import ts from 'typescript';
import * as Vue from 'vue';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import ProgramIndexPage from '../../apps/features/program_index/frontend/ProgramIndexPage.vue';
import ScopeDialog from '../../apps/features/program_index/frontend/ScopeDialog.vue';
import ProgramLauncher from '../../apps/features/program_index/frontend/ProgramLauncher.vue';
import { categoryIcon, categoryIconKey } from '../../apps/features/program_index/frontend/categories';
import type { LimitedHost } from '../../apps/framework/module-sdk/src';

beforeAll(() => {
  for (const [name, component] of Object.entries({ ProgramIndexPage, ScopeDialog, ProgramLauncher })) {
    const filename = resolve('apps/features/program_index/frontend', name + '.vue');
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

class NodeStub {
  children: NodeStub[] = [];
  attrs: Record<string, unknown> = {};
  text = '';
  value = '';
  selected = false;
  parent: NodeStub | null = null;
  constructor(public readonly tag: string) {}
  get options(): NodeStub[] {
    return this.children.filter(child => child.tag === 'option');
  }
  addEventListener() {}
  removeEventListener() {}
  all(): NodeStub[] {
    return [this, ...this.children.flatMap(child => child.all())];
  }
}

const renderer = Vue.createRenderer<NodeStub, NodeStub>({
  patchProp(el, key, _prev, next) {
    el.attrs[key] = next;
  },
  insert(child, parent, anchor) {
    if (child.parent) {
      const prevIndex = child.parent.children.indexOf(child);
      if (prevIndex >= 0) child.parent.children.splice(prevIndex, 1);
    }
    child.parent = parent;
    const index = anchor ? parent.children.indexOf(anchor) : -1;
    if (index >= 0) parent.children.splice(index, 0, child);
    else parent.children.push(child);
  },
  remove(child) {
    if (!child.parent) return;
    const index = child.parent.children.indexOf(child);
    if (index >= 0) child.parent.children.splice(index, 1);
    child.parent = null;
  },
  createElement: tag => new NodeStub(tag),
  createText: text => {
    const node = new NodeStub('#text');
    node.text = text;
    return node;
  },
  createComment: text => {
    const node = new NodeStub('#comment');
    node.text = text;
    return node;
  },
  setText(node, text) {
    node.text = text;
  },
  setElementText(el, text) {
    el.children = [];
    el.text = text;
  },
  parentNode: node => node.parent,
  nextSibling(node) {
    if (!node.parent) return null;
    const index = node.parent.children.indexOf(node);
    return index >= 0 ? (node.parent.children[index + 1] ?? null) : null;
  },
});

const flush = async () => {
  await Promise.resolve();
  await Vue.nextTick();
  await Promise.resolve();
  await Vue.nextTick();
};

function singleFamily<T extends { id: string; name: string }>(representative: T) {
  return { id: representative.id, name: representative.name, knownVersionCount: 0, installationCount: 1, matchedCount: 1, representative };
}

describe('program index category icons', () => {
  it('assigns distinct semantic icons to every built-in category including uninstallers', () => {
    const builtIns: [string, string][] = [
      ['开发工具', 'dev'],
      ['网页浏览', 'browser'],
      ['办公学习', 'office'],
      ['影音图像', 'media'],
      ['社交通讯', 'social'],
      ['游戏娱乐', 'game'],
      ['系统工具', 'system'],
      ['卸载程序', 'uninstall'],
      ['未分类', 'uncategorized'],
    ];
    const components = new Set();
    for (const [name, key] of builtIns) {
      expect(categoryIconKey(name)).toBe(key);
      components.add(categoryIcon(name));
    }
    expect(components.size).toBe(builtIns.length);
  });

  it('matches custom categories semantically and falls back cleanly for arbitrary labels', () => {
    expect(categoryIconKey('')).toBe('all');
    expect(categoryIconKey('卸载工具')).toBe('uninstall');
    expect(categoryIconKey('常用软件')).toBe('favorite');
    expect(categoryIconKey('AI 助手')).toBe('ai');
    expect(categoryIconKey('云盘下载')).toBe('cloud');
    expect(categoryIconKey('财务专用')).toBe('custom');
  });
});

describe('ProgramIndexPage icon loading and category rendering', () => {
  it('renders cached desktop icons, fetches pending icons asynchronously, and applies semantic category icons', async () => {
    let resolveIcons!: (value: { icons: Record<string, string | null> }) => void;
    const iconsPromise = new Promise<{ icons: Record<string, string | null> }>(resolveFn => {
      resolveIcons = resolveFn;
    });
    const cachedUrl = 'data:image/png;base64,cached';
    const loadedUrl = 'data:image/png;base64,loaded';
    const callWorker = vi.fn(async (method: string) => {
      if (method === 'programs.state') {
        return {
          roots: [],
          fixedDrives: ['C:\\'],
          count: 2,
          updatedAt: '2026-12-03T07:00:00Z',
          warnings: [],
          scan: { status: 'idle', stage: '', found: 0, error: null },
        };
      }
      if (method === 'programs.families') {
        return {
          items: [
            {
              id: 'a'.repeat(64),
              name: 'Google Chrome',
              target: 'C:\\Apps\\chrome.exe',
              sources: ['desktop'],
              category: '网页浏览',
              manual: false,
              icon: cachedUrl,
              iconPending: false,
            },
            {
              id: 'b'.repeat(64),
              name: '卸载微信',
              target: 'C:\\Apps\\WeChat\\Uninstall.exe',
              sources: ['start-menu'],
              category: '卸载程序',
              manual: false,
              icon: null,
              iconPending: true,
            },
          ].map(singleFamily),
          total: 2,
          categories: [
            { name: '网页浏览', count: 1 },
            { name: '卸载程序', count: 1 },
          ],
        };
      }
      if (method === 'programs.icons') return iconsPromise;
      throw new Error('Unexpected method: ' + method);
    });

    const host = { callWorker } as unknown as LimitedHost;
    const root = new NodeStub('div');
    const app = renderer.createApp(ProgramIndexPage, { host });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    await flush();

    // Cached icon renders immediately; pending item triggers programs.icons with only its ID.
    expect(callWorker).toHaveBeenCalledWith('programs.icons', { ids: ['b'.repeat(64)] });
    const imgsBefore = root.all().filter(node => node.tag === 'img');
    expect(imgsBefore.map(img => img.attrs.src)).toEqual([cachedUrl]);

    // Sidebar filter buttons and row category tags expose matching semantic icon keys.
    const filterKeys = root
      .all()
      .filter(node => node.tag === 'button' && node.attrs.class === 'category-filter')
      .map(node => node.attrs['data-icon-key']);
    expect(filterKeys).toEqual(['all', 'browser', 'uninstall']);

    const tagKeys = root
      .all()
      .filter(node => node.tag === 'button' && node.attrs.class === 'category-tag')
      .map(node => node.attrs['data-icon-key']);
    expect(tagKeys).toEqual(['browser', 'uninstall']);

    // Once programs.icons resolves, the second program renders its real desktop icon.
    resolveIcons({ icons: { ['b'.repeat(64)]: loadedUrl } });
    await flush();
    const imgsAfter = root.all().filter(node => node.tag === 'img');
    expect(imgsAfter.map(img => img.attrs.src)).toEqual([cachedUrl, loadedUrl]);

    app.unmount();
  });

  it('ignores stale icon responses after switching category filters', async () => {
    vi.useFakeTimers();
    try {
      let resolveFirstIcons!: (value: { icons: Record<string, string | null> }) => void;
      const firstIcons = new Promise<{ icons: Record<string, string | null> }>(resolveFn => {
        resolveFirstIcons = resolveFn;
      });
      const id = 'c'.repeat(64);
      const staleUrl = 'data:image/png;base64,stale';
      let queryCount = 0;
      const callWorker = vi.fn(async (method: string) => {
        if (method === 'programs.state') {
          return {
            roots: [],
            fixedDrives: [],
            count: 1,
            updatedAt: '2026-12-03T07:00:00Z',
            warnings: [],
            scan: { status: 'idle', stage: '', found: 0, error: null },
          };
        }
        if (method === 'programs.families') {
          queryCount++;
          return {
            items: [{
              id,
              name: '卸载工具',
              target: 'C:\\Apps\\unins000.exe',
              sources: ['desktop'],
              category: '卸载程序',
              manual: false,
              icon: null,
              iconPending: queryCount === 1,
            }].map(singleFamily),
            total: 1,
            categories: [{ name: '卸载程序', count: 1 }],
          };
        }
        if (method === 'programs.icons') return firstIcons;
        throw new Error('Unexpected method: ' + method);
      });

      const root = new NodeStub('div');
      const app = renderer.createApp(ProgramIndexPage, { host: { callWorker } as unknown as LimitedHost });
      app.provide(Vue.ssrContextKey, { modules: new Set() });
      app.mount(root);
      await flush();

      const uninstallButton = root.all().find(node => node.tag === 'button' && node.attrs['data-icon-key'] === 'uninstall');
      expect(uninstallButton).toBeTruthy();
      (uninstallButton!.attrs.onClick as () => void)();
      vi.advanceTimersByTime(200);
      await flush();

      resolveFirstIcons({ icons: { [id]: staleUrl } });
      await flush();

      expect(root.all().filter(node => node.tag === 'img')).toHaveLength(0);
      app.unmount();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('version and entry selection', () => {
  it('retains a page-two installation and entry across stale replies, collapse and a refreshed family summary', async () => {
    const installation = (id: string, versionLabel: string) => ({
      id, versionLabel, name: '示例编辑器', target: 'D:\\Apps\\' + id + '\\editor.exe',
      sources: ['install-directory'], category: '开发工具', manual: false, entryCount: 2, defaultEntryId: id + '-default',
    });
    const newest = installation('new', '2.0');
    const older = installation('old', '1.0');
    const installs = [newest, ...Array.from({ length: 11 }, (_, i) => installation('copy-' + i, '1.5')), older];
    const family = Vue.ref({ id: 'editor-family', name: '示例编辑器', knownVersionCount: 3, installationCount: installs.length, matchedCount: installs.length, representative: newest });
    function options(id: string) {
      return { total: 2, items: ['default', 'portable'].map(suffix => ({
        id: id + '-' + suffix, name: suffix, kind: 'shortcut', path: id + '\\' + suffix + '.lnk', sources: ['desktop'],
      })) };
    }
    let finishNewest!: (value: ReturnType<typeof options>) => void;
    const firstEntries = new Promise<ReturnType<typeof options>>(resolve => { finishNewest = resolve; });
    const callWorker = vi.fn(async (method: string, params: Record<string, unknown>) => {
      if (method === 'programs.installations') {
        const offset = params.offset as number;
        return { items: installs.slice(offset, offset + 12).map(item => ({ ...item })), total: installs.length };
      }
      if (method === 'programs.entries') return params.id === newest.id ? firstEntries : options(older.id);
      if (method === 'programs.launch') return { status: 'requested' };
      throw Error('Unexpected worker method: ' + method);
    });
    const root = new NodeStub('div');
    const expanded = Vue.ref(true);
    const app = renderer.createApp({
      setup: () => () => Vue.h(ProgramLauncher, {
        host: { callWorker } as unknown as LimitedHost, family: family.value, expanded: expanded.value,
        filters: { search: '示例', category: '', source: '' }, disabled: false,
      }),
    });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    await flush();
    const selects = () => root.all().filter(node => node.tag === 'select');
    const change = (node: NodeStub, value: string) => (node.attrs.onChange as (event: unknown) => void)({ target: { value } });
    expect(callWorker).toHaveBeenCalledWith('programs.installations', { id: family.value.id, offset: 0, limit: 12, search: '示例', category: '', source: '' });
    const more = root.all().find(node => node.tag === 'button' && node.text.includes('更多安装位置'))!;
    await (more.attrs.onClick as () => Promise<void>)();
    await flush();
    change(selects()[0], older.id);
    await flush();
    change(selects()[1], older.id + '-portable');
    finishNewest(options(newest.id));
    await flush();
    expect(selects()[1].attrs.value).toBe(older.id + '-portable');
    older.category = '我的编辑器';
    family.value = { ...family.value, representative: { ...newest } };
    await flush();
    expect(selects().map(node => node.attrs.value)).toEqual([older.id, older.id + '-portable']);
    expanded.value = false;
    await flush();
    const launch = root.all().find(node => node.attrs['aria-label'] === '启动 示例编辑器')!;
    expect(launch.attrs.disabled).toBe(false);
    await (launch.attrs.onClick as () => Promise<void>)();
    expect(callWorker).toHaveBeenCalledWith('programs.launch', { id: older.id, entryId: older.id + '-portable' });
    expanded.value = true;
    await flush();
    expect(selects().map(node => node.attrs.value)).toEqual([older.id, older.id + '-portable']);
    app.unmount();
  });
});
