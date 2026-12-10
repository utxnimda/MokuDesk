import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc';
import ts from 'typescript';
import * as Vue from 'vue';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import GeneralAISettings from '../../apps/framework/frontend/src/components/GeneralAISettings.vue';
import type { HostAdapter } from '../../apps/framework/frontend/src/core/host';

beforeAll(() => {
  vi.stubGlobal('Document', class {});
  vi.stubGlobal('ShadowRoot', class {});
  const filename = resolve('apps/framework/frontend/src/components/GeneralAISettings.vue');
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename });
  const bindings = compileScript(descriptor, { id: 'GeneralAISettings' }).bindings;
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: 'GeneralAISettings',
    compilerOptions: { bindingMetadata: bindings, hoistStatic: false },
  });
  if (errors.length) throw new Error(errors.join('\n'));
  const js = ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
  const exports = {};
  new Function('require', 'exports', js.outputText)((id: string) => {
    if (id !== 'vue') throw new Error(id);
    return Vue;
  }, exports);
  Object.assign(GeneralAISettings, exports);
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

    const root = new StubEl('div');
    const app = renderer.createApp(GeneralAISettings, { host: { available: true, callWorker } as unknown as HostAdapter });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();

    const keyInput = root.nodes.find(el => el.tag === 'input' && el.props.type === 'password')!;
    keyInput.setInput('sk-bad');
    await flush();

    const form = root.nodes.find(el => el.tag === 'form')!;
    form.submit();
    await flush();

    expect(callWorker).toHaveBeenCalledWith('ai.settings.test', { baseUrl: 'https://api.example.invalid/v1', apiKey: 'sk-bad' });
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

    const root = new StubEl('div');
    const app = renderer.createApp(GeneralAISettings, { host: { available: true, callWorker } as unknown as HostAdapter });
    app.provide(Vue.ssrContextKey, { modules: new Set() });
    app.mount(root);
    mounted.push(app);
    await flush();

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
    expect(root.label).toContain('通用 AI 连接已保存');
  });
});
