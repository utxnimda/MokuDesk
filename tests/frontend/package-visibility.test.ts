import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRenderer, markRaw, nextTick, proxyRefs, reactive, ssrContextKey } from 'vue';
import PackageFrame from '../../apps/framework/frontend/src/components/PackageFrame.vue';

const renderer = createRenderer<object, object>({
  insert() {}, remove() {}, patchProp() {}, createElement: () => ({}), createText: () => ({}),
  createComment: () => ({}), setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
});
let unmount: (() => void) | undefined;
afterEach(() => {
  unmount?.();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function mountFrame(requested?: number) {
  vi.useFakeTimers();
  const win = Object.assign(new EventTarget(), { location: { origin: 'http://localhost' } });
  const doc = Object.assign(new EventTarget(), { hidden: false });
  vi.stubGlobal('window', win);
  vi.stubGlobal('document', doc);
  const postMessage = vi.fn();
  const port = { start() {}, postMessage, close: vi.fn() };
  vi.stubGlobal('MessageChannel', class {
    port1 = port;
    port2 = { close() {} };
  });
  const iframe = markRaw({ postMessage: vi.fn() });
  const host = {
    openPackage: async () => ({
      moduleId: 'test', version: '1.0.0', digest: 'digest', token: 'test-token',
      generation: '7', url: 'http://127.0.0.1:32111/',
    }),
    closePackage: vi.fn(),
  };
  const props = reactive({
    active: false, module: { id: 'test', selectedVersion: '1.0.0', selectedDigest: 'digest' },
    host, theme: 'ocean', uiStyle: 'lumen',
  });
  const component = PackageFrame as unknown as { setup: (props: object, ctx: object) => Record<string, any> };
  let vm!: Record<string, any>;
  const app = renderer.createApp({ setup() {
    vm = proxyRefs(component.setup(props, { expose() {}, emit: vi.fn() }));
    return () => null;
  } });
  app.provide(ssrContextKey, { modules: new Set() });
  app.mount({});
  unmount = () => { app.unmount(); unmount = undefined; };
  await vi.advanceTimersByTimeAsync(0);
  vm.frame = { contentWindow: iframe };
  win.dispatchEvent(Object.assign(new Event('message'), {
    origin: 'http://127.0.0.1:32111', source: iframe,
    data: { type: 'nimdadesk:hello', generation: '7', protocol: 1, moduleVisibility: requested },
  }));
  const connect = iframe.postMessage.mock.calls[0][0];
  return { props, doc, connect, postMessage, host };
}

describe('owning package frame visibility', () => {
  it('combines selection and document visibility during handshake and after activation', async () => {
    const { props, doc, connect, postMessage, host } = await mountFrame(1);
    expect(connect).toMatchObject({ moduleVisibility: 1, visible: false, identity: { generation: '7' } });
    props.active = true;
    await nextTick();
    expect(postMessage).toHaveBeenCalledWith({ type: 'visibility', generation: '7', visible: true });
    doc.hidden = true;
    doc.dispatchEvent(new Event('visibilitychange'));
    props.active = false;
    await nextTick();
    doc.hidden = false;
    doc.dispatchEvent(new Event('visibilitychange'));
    expect(postMessage.mock.calls.map(([data]) => data.visible)).toEqual([true, false]);
    expect(host.closePackage).not.toHaveBeenCalled();
    unmount!();
    props.active = true;
    doc.dispatchEvent(new Event('visibilitychange'));
    await nextTick();
    expect(postMessage).toHaveBeenCalledTimes(2);
    expect(host.closePackage).toHaveBeenCalledWith('test-token');
  });

  it.each([undefined, 2])('sends no unsolicited messages for unsupported capability %s', async requested => {
    const { props, connect, postMessage } = await mountFrame(requested);
    expect(connect.moduleVisibility).toBeUndefined();
    expect(connect.visible).toBeUndefined();
    props.active = true;
    await nextTick();
    expect(postMessage).not.toHaveBeenCalled();
  });
});
