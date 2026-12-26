import { readFileSync } from 'node:fs';
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc';
import ts from 'typescript';
import { beforeAll, expect, it, vi } from 'vitest';
import * as Vue from 'vue';
import SmartSettings from '../../apps/framework/frontend/src/companions/SmartSettings.vue';
import BubbleShape from '../../apps/framework/frontend/src/companions/BubbleShape.vue';
import LumenSelect from '../../apps/framework/frontend/src/components/LumenSelect.vue';
import { smartDefaults } from '../../apps/framework/frontend/src/companions/smart';

// Vitest runs in Node with SSR templates. Mount the real slider and SVG previews.
beforeAll(() => {
  for (const [id, component] of Object.entries({ SmartSettings, BubbleShape, LumenSelect })) {
    const folder = id === 'LumenSelect' ? 'components' : 'companions';
    const filename = `apps/framework/frontend/src/${folder}/${id}.vue`;
    const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename });
    const { code, errors } = compileTemplate({
      filename, id, source: descriptor.template!.content,
      compilerOptions: { bindingMetadata: compileScript(descriptor, { id }).bindings, hoistStatic: false },
    });
    if (errors.length) throw new Error(errors.join('\n'));
    const js = ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
    const exports = {};
    new Function('require', 'exports', js.outputText)((name: string) => {
      if (name !== 'vue') throw new Error(name);
      return Vue;
    }, exports);
    Object.assign(component, exports);
  }
});

it('previews the entire drag, commits once, and restores the saved opacity if writing fails', async () => {
  type Element = Record<string, unknown>;
  const elements: Element[] = [];
  const renderer = Vue.createRenderer<Element, Element>({
    createElement(tag) { const el = { tag }; elements.push(el); return el; },
    patchProp(el, key, _, value) { el[key] = value; },
    createText: () => ({}), createComment: () => ({}), querySelector: () => ({}),
    insert() {}, remove() {}, setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
  });
  const settings = { ...smartDefaults(), enabled: true, chatOpacity: 80, panelWidth: 470 };
  const busy = Vue.ref(false);
  const onSave = vi.fn(() => { busy.value = true; });
  const app = renderer.createApp(() => Vue.h(SmartSettings, { settings, busy: busy.value, failure: '', summary: '', onSave }));
  app.provide(Vue.ssrContextKey, { modules: new Set() });
  vi.useFakeTimers();
  try {
    app.mount({});
    const slider = elements.find(el => el.class === 'chat-opacity-range')!;
    const fills = () => elements.filter(el => el.tag === 'g' && 'fill-opacity' in el).map(el => el['fill-opacity']);
    function dispatch(handler: 'onInput' | 'onChange', value: string) {
      (slider[handler] as (event: { target: { value: string } }) => void)({ target: { value } });
    }
    dispatch('onInput', '60');
    await vi.advanceTimersByTimeAsync(350);
    expect(fills()).toEqual([0.6, 0.6, 0.6]);
    expect(onSave).not.toHaveBeenCalled();
    expect(slider.disabled).toBe(false);
    dispatch('onInput', '47');
    dispatch('onChange', '47');
    await vi.advanceTimersByTimeAsync(350);
    expect(onSave).toHaveBeenCalledExactlyOnceWith({ ...settings, chatOpacity: 47 });
    expect(slider.disabled).toBe(true);
    busy.value = false;
    await Vue.nextTick();
    expect(slider.value).toBe(80);
    expect(fills()).toEqual([0.8, 0.8, 0.8]);
  } finally {
    app.unmount();
    vi.useRealTimers();
  }
});
