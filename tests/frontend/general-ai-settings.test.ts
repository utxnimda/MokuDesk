import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc';
import ts from 'typescript';
import * as Vue from 'vue';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import GeneralAISettings from '../../apps/framework/frontend/src/components/GeneralAISettings.vue';
import LumenSelect from '../../apps/framework/frontend/src/components/LumenSelect.vue';
import type { HostAdapter } from '../../apps/framework/frontend/src/core/host';

function attachClientRender(component: object, relPath: string, id: string) {
  const filename = resolve(relPath);
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename });
  const bindings = compileScript(descriptor, { id }).bindings;
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id,
    compilerOptions: { bindingMetadata: bindings, hoistStatic: false },
  });
  if (errors.length) throw new Error(errors.join('\n'));
  const js = ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
  const exports = {};
  new Function('require', 'exports', js.outputText)((mod: string) => {
    if (mod !== 'vue') throw new Error(mod);
    return Vue;
  }, exports);
  Object.assign(component, exports);
}

beforeAll(() => {
  vi.stubGlobal('Document', class {});
  vi.stubGlobal('ShadowRoot', class {});
  attachClientRender(GeneralAISettings, 'apps/framework/frontend/src/components/GeneralAISettings.vue', 'GeneralAISettings');
  attachClientRender(LumenSelect, 'apps/framework/frontend/src/components/LumenSelect.vue', 'LumenSelect');
});

class StubEl {
  children: StubEl[] = [];
  parent: StubEl | null = null;
  props: Record<string, any> = {};
  value = '';
  selected = false;
  constructor(public readonly tag: string, public text = '') {}
  get options() { return this.children.filter(c => c.tag === 'option'); }
  get label(): string { return this.text + this.children.map(c => c.label).join(''); }
  get nodes(): StubEl[] { return [this, ...this.children.flatMap(c => c.nodes)]; }
  get disabled() { return Boolean(this.props.disabled); }
  addEventListener() {}
  removeEventListener() {}
  getRootNode() { return { activeElement: null }; }
  setInput(val: string) {
    this.value = val;
    this.props['onUpdate:modelValue']?.(val);
    this.props.onInput?.({ target: this });
  }
  click() {
    if (!this.disabled) this.props.onClick?.({ target: this, preventDefault() {}, stopPropagation() {} });
  }
  submit() {
    this.props.onSubmit?.({ target: this, preventDefault() {} });
  }
}

const renderer = Vue.createRenderer<StubEl, StubEl>({
  patchProp(el, key, _prev, next) { el.props[key] = next; if (key === 'value' && next != null) el.value = String(next); },
  insert(child, parent, anchor) {
    child.parent = parent;
    const i = anchor ? parent.children.indexOf(anchor) : -1;
    if (i >= 0) parent.children.splice(i, 0, child); else parent.children.push(child);
  },
  remove(child) { if (child.parent) child.parent.children = child.parent.children.filter(c => c !== child); child.parent = null; },
  createElement(tag) { return new StubEl(tag); },
  createText(text) { return new StubEl('#text', text); },
  createComment() { return new StubEl('#comment'); },
  setText(node, text) { node.text = text; },
  setElementText(el, text) { el.children = []; el.text = text; },
  parentNode(node) { return node.parent; },
  nextSibling(node) { if (!node.parent) return null; const i = node.parent.children.indexOf(node); return node.parent.children[i + 1] ?? null; },
});

const mounted: Vue.App[] = [];
afterEach(() => { while (mounted.length) mounted.pop()!.unmount(); vi.restoreAllMocks(); });
const flush = async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); };

async function mountSettings(callWorker: (method: string, params: Record<string, string>) => Promise<unknown>) {
  const root = new StubEl('div');
  const app = renderer.createApp(GeneralAISettings, { host: { available: true, callWorker } as unknown as HostAdapter });
  app.provide(Vue.ssrContextKey, { modules: new Set() });
  app.mount(root);
  mounted.push(app);
  await flush();
  return root;
}

function hasLabelAncestor(el: StubEl, prefix: string): boolean {
  let cur = el.parent;
  while (cur) {
    if (cur.tag === 'label' && cur.label.startsWith(prefix)) return true;
    cur = cur.parent;
  }
  return false;
}
const field = (root: StubEl, label: string) => root.nodes.find(el =>
  (el.tag === 'input' || el.tag === 'select') && hasLabelAncestor(el, label));
const button = (root: StubEl, label: string) => root.nodes.find(el => el.tag === 'button' && el.label === label)!;
const submit = (root: StubEl) => root.nodes.find(el => el.tag === 'form')!.submit();

function initialSettings() {
  return {
    provider: 'api',
    baseUrl: 'https://api.example.invalid/v1',
    model: '',
    hasKey: false,
    configured: false,
    available: { cursor: false, codex: false },
    agentDirectories: { cursor: '', codex: '' },
  };
}

describe('GeneralAISettings API key availability probe', () => {
  it('blocks save on failed availability probe and exposes skip-verify fallback', async () => {
    const callWorker = vi.fn(async (method: string) => {
      if (method === 'ai.settings.get') return initialSettings();
      if (method === 'ai.settings.test') throw new Error('API Key 无效或没有访问权限（HTTP 401）');
      if (method === 'ai.settings.save') return { ...initialSettings(), hasKey: true, configured: true };
      throw new Error('Unexpected: ' + method);
    });

    const root = await mountSettings(callWorker);

    const keyInput = root.nodes.find(el => el.tag === 'input' && el.props.type === 'password')!;
    keyInput.setInput('sk-bad');
    await flush();

    const form = root.nodes.find(el => el.tag === 'form')!;
    form.submit();
    await flush();

    expect(callWorker).toHaveBeenCalledWith('ai.settings.test', { baseUrl: 'https://api.example.invalid/v1', apiKey: 'sk-bad', proxyUrl: '' });
    expect(callWorker).not.toHaveBeenCalledWith('ai.settings.save', expect.anything());
    expect(root.label).toContain('可用性检测未通过');
    expect(root.label).toContain('跳过检测仍要保存');
  });

  it('probes once when user tests first and saves directly without duplicate probe', async () => {
    const callWorker = vi.fn(async (method: string) => {
      if (method === 'ai.settings.get') return initialSettings();
      if (method === 'ai.settings.test') {
        return { ok: true, baseUrl: 'https://api.example.invalid/v1', modelCount: 12, sampleModels: ['gpt-4.1-mini', 'deepseek-chat'], latencyMs: 120 };
      }
      if (method === 'ai.settings.save') return { ...initialSettings(), hasKey: true, configured: true };
      throw new Error('Unexpected: ' + method);
    });

    const root = await mountSettings(callWorker);

    const keyInput = root.nodes.find(el => el.tag === 'input' && el.props.type === 'password')!;
    keyInput.setInput('sk-good');
    await flush();

    const testBtn = root.nodes.find(el => el.tag === 'button' && el.label.includes('检测可用性'))!;
    testBtn.click();
    await flush();

    expect(root.label).toContain('API Key 可用');
    expect(root.label).toContain('检测到 12 个可用模型');

    const form = root.nodes.find(el => el.tag === 'form')!;
    form.submit();
    await flush();

    const testCalls = callWorker.mock.calls.filter(([m]) => m === 'ai.settings.test');
    const saveCalls = callWorker.mock.calls.filter(([m]) => m === 'ai.settings.save');
    expect(testCalls).toHaveLength(1);
    expect(saveCalls).toHaveLength(1);
    expect(callWorker).toHaveBeenCalledWith('ai.settings.save', {
      provider: 'api', baseUrl: initialSettings().baseUrl, apiKey: 'sk-good', proxyUrl: '',
    });
    expect(root.label).toContain('通用 AI 连接已保存');
  });
});

describe('GeneralAISettings API proxy', () => {
  const http = 'http://127.0.0.1:7890';
  const socks = 'socks5://127.0.0.1:1080';
  const saved = { ...initialSettings(), hasKey: true, configured: true, proxyUrl: http };
  const probe = { ok: true, baseUrl: saved.baseUrl, modelCount: 1, sampleModels: [], latencyMs: 30 };

  it('restores saved proxy, discards drafts on reload and rechecks a changed route without replacing the key', async () => {
    const callWorker = vi.fn(async (method: string, params: Record<string, string>) => {
      if (method === 'ai.settings.get') return saved;
      if (method === 'ai.settings.test') return probe;
      if (method === 'ai.settings.save') return { ...saved, proxyUrl: params.proxyUrl };
      throw new Error(method);
    });
    const root = await mountSettings(callWorker);
    expect(field(root, '代理地址')!.value).toBe(http);
    field(root, '代理地址')!.setInput(socks);
    button(root, '重新读取').click();
    await flush();
    expect(field(root, '代理地址')!.value).toBe(http);
    button(root, '检测可用性').click();
    await flush();
    expect(callWorker).toHaveBeenLastCalledWith('ai.settings.test', { baseUrl: saved.baseUrl, proxyUrl: http });
    field(root, '代理地址')!.setInput(socks);
    await flush();
    expect(root.label).not.toContain('API Key 可用');
    submit(root);
    await flush();
    const params = { baseUrl: saved.baseUrl, proxyUrl: socks };
    expect(callWorker.mock.calls.slice(-2)).toEqual([
      ['ai.settings.test', params], ['ai.settings.save', { provider: 'api', ...params }],
    ]);
    expect(field(root, '代理地址')!.value).toBe(socks);
    field(root, '网络代理')!.setInput('direct');
    await flush();
    expect(field(root, '代理地址')).toBeUndefined();
    submit(root);
    await flush();
    expect(callWorker.mock.calls.slice(-2)).toEqual([
      ['ai.settings.test', { baseUrl: saved.baseUrl, proxyUrl: '' }],
      ['ai.settings.save', { provider: 'api', baseUrl: saved.baseUrl, proxyUrl: '' }],
    ]);
  });

  it('never sends an empty or malformed manual proxy as a direct request, and leaves ACP independent', async () => {
    const callWorker = vi.fn(async (method: string, params: Record<string, string>) => {
      if (method === 'ai.settings.get') return { ...initialSettings(), hasKey: true };
      if (method === 'ai.settings.save') return { ...saved, provider: params.provider };
      throw new Error(method);
    });
    const root = await mountSettings(callWorker);
    expect(field(root, '代理地址')).toBeUndefined();
    field(root, '网络代理')!.setInput('manual');
    await flush();
    const input = field(root, '代理地址')!;
    for (const value of ['', '   ', ' ' + http, 'https://host:443', 'http://user:pass@host:1', 'http://bad..host:90',
      'http://localhost:0', 'http://host:65536', 'http://127.1:80', 'http://[:::]:80', http + '/path', socks + '?k=1']) {
      input.setInput(value);
      await flush();
      expect(input.props['aria-invalid'], value).toBe(true);
      expect(button(root, '检测可用性').disabled).toBe(true);
      expect(button(root, '保存 AI 连接').disabled).toBe(true);
      submit(root);
    }
    expect(callWorker).toHaveBeenCalledTimes(1);
    for (const provider of ['cursor', 'codex']) {
      field(root, '连接方式')!.setInput(provider);
      await flush();
      expect(field(root, '网络代理')).toBeUndefined();
      expect(root.label).not.toContain('代理地址');
      submit(root);
      await flush();
      expect(callWorker).toHaveBeenLastCalledWith('ai.settings.save', { provider, directory: '' });
    }
    expect(callWorker).toHaveBeenCalledTimes(3);
  });

  it('invalidates failed checks on proxy edits and locates rejected addresses without a skip option', async () => {
    const callWorker = vi.fn(async (method: string, params: Record<string, string>) => {
      if (method === 'ai.settings.get') return saved;
      if (method === 'ai.settings.test') {
        if (params.proxyUrl === http) throw new Error('API_PROXY: 无法建立代理隧道');
        throw new Error('INVALID_PROXY: 代理地址格式有误');
      }
      throw new Error(method);
    });
    const root = await mountSettings(callWorker);
    field(root, 'API Key')!.setInput('new-key');
    submit(root);
    await flush();
    expect(root.label).toContain('无法建立代理隧道');
    expect(root.label).toContain('跳过检测仍要保存');
    const input = field(root, '代理地址')!;
    input.setInput('socks5://[::1]:1080/');
    await flush();
    expect(root.label).not.toContain('跳过检测仍要保存');
    submit(root);
    await flush();
    expect(callWorker).toHaveBeenLastCalledWith('ai.settings.test', {
      baseUrl: saved.baseUrl, apiKey: 'new-key', proxyUrl: 'socks5://[::1]:1080/',
    });
    expect(root.label).toContain('代理地址格式有误');
    expect(input.props['aria-invalid']).toBe(true);
    expect(root.label).not.toContain('跳过检测仍要保存');
    input.setInput('http://proxy.example.invalid:65535');
    await flush();
    expect(button(root, '检测可用性').disabled).toBe(false);
  });

  it('discards an in-flight probe after an edit, even if the same address is restored', async () => {
    let finish!: (value: typeof probe) => void;
    const callWorker = vi.fn(async (method: string) => {
      if (method === 'ai.settings.get') return saved;
      if (method === 'ai.settings.test') return new Promise<typeof probe>(resolve => { finish = resolve; });
      throw new Error(method);
    });
    const root = await mountSettings(callWorker);
    submit(root);
    const input = field(root, '代理地址')!;
    input.setInput(socks);
    input.setInput(http);
    finish(probe);
    await flush();
    expect(callWorker).toHaveBeenCalledTimes(2);
    expect(root.label).not.toContain('可用模型');
    expect(button(root, '检测可用性').disabled).toBe(false);
  });
});
