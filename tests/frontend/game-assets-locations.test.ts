import { parse } from '@vue/compiler-sfc';
import { compile, createSSRApp, isVNode, type VNode } from 'vue';
import { renderToString } from 'vue/server-renderer';
import { expect, it, vi } from 'vitest';
import App from '../../apps/features/game_assets/frontend/App.vue';
import source from '../../apps/features/game_assets/frontend/App.vue?raw';

// Vitest loads the SSR build, which omits event handlers. Render the client
// template with App's real setup bindings, without mounting a browser form.
const renderClient = compile(parse(source).descriptor.template!.content, {
  isCustomElement: tag => /^[A-Z]/.test(tag),
}) as (setup: object, cache: unknown[]) => VNode;

function nodes(root: VNode): VNode[] {
  const children = Array.isArray(root.children) ? root.children.filter(isVNode) : [];
  return [root, ...children.flatMap(nodes)];
}

it.each(['click', 'Enter'])('adds a location via %s without native form submission', async trigger => {
  const callWorker = vi.fn().mockRejectedValue(new Error('此位置已存在'));
  let controls!: VNode[];
  const app = createSSRApp({
    ...App,
    ssrRender: undefined,
    render(_ctx: unknown, cache: unknown[], _props: unknown, setup: { newPath: string }) {
      setup.newPath = ' "D:\\Game Assets" ';
      const tree = nodes(renderClient(setup, cache));
      controls = nodes(tree.find(node => node.type === 'dialog')!);
      return null;
    },
  }, { host: { callWorker } });
  await renderToString(app);

  const confirm = controls.find(node => node.type === 'button' && node.props?.class.includes('md-btn-primary'))!.props!;
  expect(confirm).toMatchObject({ type: 'button', disabled: false });
  if (trigger === 'click') {
    const pending = confirm.onClick();
    confirm.onClick();
    await pending;
  } else {
    const path = controls.find(node => node.type === 'input')!.props!;
    const enter = { key: 'Enter', preventDefault: vi.fn() };
    path.onKeydown({ ...enter, isComposing: true });
    path.onKeydown({ ...enter, repeat: true });
    path.onKeydown({ ...enter, key: 'Escape' });
    expect(callWorker).not.toHaveBeenCalled();
    path.onKeydown(enter);
  }
  expect(callWorker).toHaveBeenCalledExactlyOnceWith('gameassets.add', { path: 'D:\\Game Assets' });
});
