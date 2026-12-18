import { afterEach, expect, it, vi } from 'vitest';
import { createRenderer, nextTick, reactive, ssrContextKey } from 'vue';
import LumenBackdrop from '../../apps/framework/frontend/src/components/LumenBackdrop.vue';

const renderer = createRenderer<object, object>({
  insert() {}, remove() {}, patchProp() {}, createElement: () => ({}), createText: () => ({}),
  createComment: () => ({}), setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
});
let cleanup: () => void;
afterEach(() => {
  cleanup?.();
  vi.unstubAllGlobals();
});

// Replay the real setup against a deterministic frame clock. Counts are draw submissions, not GPU timings.
function mountBackdrop(hidden = false, reduced = false) {
  const media = Object.assign(new EventTarget(), { matches: reduced });
  const page = Object.assign(new EventTarget(), { hidden });
  const frames = new Map<number, FrameRequestCallback>();
  let id = 0;
  const win = Object.assign(new EventTarget(), {
    innerWidth: 1280, innerHeight: 720, matchMedia: () => media,
    requestAnimationFrame(cb: FrameRequestCallback) { frames.set(++id, cb); return id; },
    cancelAnimationFrame(key: number) { frames.delete(key); },
  });
  vi.stubGlobal('window', win);
  vi.stubGlobal('document', page);
  const draw = vi.fn();
  const gl = new Proxy({ drawArrays: draw }, {
    get(target, name) { return name === 'drawArrays' ? target.drawArrays : () => true; },
  });
  const canvas = { width: 0, height: 0, getContext: () => gl };
  const props = reactive({ palette: 'ocean' });
  const component = LumenBackdrop as unknown as {
    setup: (p: object, ctx: object) => { canvasRef: { value: object } };
  };
  const app = renderer.createApp({ setup() {
    component.setup(props, { expose() {} }).canvasRef.value = canvas;
    return () => null;
  } });
  app.provide(ssrContextKey, { modules: new Set() });
  app.mount({});
  let mounted = true;
  cleanup = () => { if (mounted) app.unmount(); mounted = false; };
  let now = 100;
  const tick = () => {
    const callbacks = [...frames.values()];
    frames.clear();
    now += 16;
    for (const fn of callbacks) fn(now);
  };
  function hide(value: boolean) {
    page.hidden = value;
    page.dispatchEvent(new Event('visibilitychange'));
  }
  function reduce(value: boolean) {
    media.matches = value;
    media.dispatchEvent(new Event('change'));
  }
  return { props, win, frames, draw, tick, hide, reduce, unmount: cleanup };
}

it('leaves no hidden work, including when first mounted in a hidden document', () => {
  const view = mountBackdrop(true);
  expect(view.frames.size).toBe(0);
  view.tick();
  expect(view.draw).not.toHaveBeenCalled();
  view.hide(false);
  view.hide(false);
  view.tick();
  expect(view.draw).toHaveBeenCalledTimes(1);
  expect(view.frames.size).toBe(1);
  view.hide(true);
  expect(view.frames.size).toBe(0);
});

it('applies live reduced-motion changes, redraws after resize and resumes a single loop', () => {
  const view = mountBackdrop();
  for (let i = 0; i < 10; i++) view.tick();
  expect(view.draw).toHaveBeenCalledTimes(10);
  view.reduce(true);
  view.tick();
  expect(view.frames.size).toBe(0);
  view.win.innerWidth += 80;
  view.win.dispatchEvent(new Event('resize'));
  view.tick();
  expect(view.draw).toHaveBeenCalledTimes(12);
  view.reduce(false);
  view.reduce(false);
  for (let i = 0; i < 10; i++) view.tick();
  expect(view.draw).toHaveBeenCalledTimes(22);
  expect(view.frames.size).toBe(1);
});

it('refreshes the static canvas on return even when the palette changed while hidden', async () => {
  const view = mountBackdrop(false, true);
  view.tick();
  view.hide(true);
  view.props.palette = 'dusk';
  await nextTick();
  expect(view.frames.size).toBe(0);
  view.hide(false);
  view.tick();
  expect(view.draw).toHaveBeenCalledTimes(2);
  expect(view.frames.size).toBe(0);
});

it('coalesces static redraws and releases queued work on disposal', async () => {
  const view = mountBackdrop(false, true);
  view.tick();
  for (const theme of ['dark', 'light', 'sakura']) {
    view.props.palette = theme;
    await nextTick();
  }
  expect(view.frames.size).toBe(1);
  view.unmount();
  view.reduce(false);
  view.hide(false);
  expect(view.frames.size).toBe(0);
});
