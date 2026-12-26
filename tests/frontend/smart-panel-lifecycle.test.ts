import { expect, it, vi } from 'vitest';
import { createRenderer, ref, ssrContextKey, type ShallowRef } from 'vue';
import { createHostAdapter, host as desktopHost } from '../../apps/framework/frontend/src/core/host';
import DesktopSmartPanel from '../../apps/framework/frontend/src/companions/DesktopSmartPanel.vue';
import { useSmartCompanion, useSmartSurface } from '../../apps/framework/frontend/src/companions/smart-controller';
import { smartDefaults, type PanelState, type SmartPet, type SmartSnapshot } from '../../apps/framework/frontend/src/companions/smart';

// Run the Vue controller and surface across simulated desktop state changes.
// Only the IPC transport and native window are doubles. No Windows input is sent.
const renderer = createRenderer<object, object>({
  insert() {}, remove() {}, patchProp() {}, createElement: () => ({}), createText: () => ({}),
  createComment: () => ({}), setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
});

it('flushes only the last visible size on quick close, native hide or debounce', async () => {
  const viewport = Object.assign(new EventTarget(), { innerWidth: 390, innerHeight: 540 });
  const actions: unknown[] = [];
  let update!: (payload: unknown) => void;
  const bridge = createHostAdapter(async <T>(command: string, args?: Record<string, unknown>) => {
    const request = args?.request as { type: string; action: unknown };
    if (request.type === 'read') return { visible: true } as T;
    actions.push(request.action);
    return undefined as T;
  }, async (_, receive) => { update = receive; return () => {}; });
  const original = desktopHost.smart;
  const source = DesktopSmartPanel as unknown as { setup: (props: object, ctx: object) => { closePanel(): void } };
  let panel!: ReturnType<typeof source.setup>;
  const app = renderer.createApp({ setup(props, ctx) { panel = source.setup(props, ctx); return () => null; } });
  app.provide(ssrContextKey, { modules: new Set() });
  const resize = (width: number, height: number) => {
    Object.assign(viewport, { innerWidth: width, innerHeight: height });
    viewport.dispatchEvent(new Event('resize'));
  };
  vi.useFakeTimers();
  vi.stubGlobal('window', viewport);
  vi.stubGlobal('document', { documentElement: { dataset: {} } });
  Object.assign(desktopHost, { smart: bridge.smart });
  try {
    app.mount({});
    await vi.advanceTimersByTimeAsync(0);
    resize(415, 510);
    resize(430, 500);
    panel.closePanel();
    await vi.advanceTimersByTimeAsync(500);
    expect(actions).toEqual([{ type: 'appearance', panelWidth: 430, panelHeight: 500 }, { type: 'close' }]);
    resize(470, 600);
    resize(0, 0);
    update({ visible: false });
    await vi.advanceTimersByTimeAsync(1);
    expect(actions.at(-1)).toEqual({ type: 'appearance', panelWidth: 470, panelHeight: 600 });
    resize(420, 320);
    await vi.advanceTimersByTimeAsync(500);
    expect(actions).toHaveLength(3);
    update({ visible: true });
    resize(395, 560);
    resize(510, 580);
    await vi.advanceTimersByTimeAsync(500);
    expect(actions).toHaveLength(4);
    expect(actions.at(-1)).toEqual({ type: 'appearance', panelWidth: 510, panelHeight: 580 });
  } finally {
    app.unmount();
    Object.assign(desktopHost, { smart: original });
    vi.unstubAllGlobals();
    vi.useRealTimers();
  }
});

it('keeps one panel subscription across chat, hide, feed and a protected desktop', async () => {
  const listeners = new Map<string, (payload: unknown) => void>();
  const windowActions: string[] = [];
  let locked = true;
  let reads = 0;
  let panel!: ShallowRef<PanelState | null>;
  let pet: SmartPet | null = null;
  const snapshot: SmartSnapshot = {
    v: 1, name: '伙伴', topicId: 'topic', summary: '', topics: [], messages: [], events: [],
  };
  const host = createHostAdapter(async <T>(command: string, args?: Record<string, unknown>) => {
    const request = args?.request as { type: string; panel: PanelState; pet: SmartPet };
    if (command === 'smart_request' && request.type === 'status') {
      return { provider: 'test', settings: { ...smartDefaults(), enabled: true, paused: true } } as T;
    }
    if (command === 'smart_surface' && request.type === 'read') {
      reads++;
      return null as T;
    }
    if (command === 'smart_surface' && request.type === 'publish') {
      // IPC copies the value. Later controller mutations cannot update a stale surface.
      pet = request.pet;
      listeners.get('smart-update-panel')?.(JSON.parse(JSON.stringify(request.panel)));
      return undefined as T;
    }
    if (command === 'companion_panel_window') {
      if (locked && args?.action === 'show') throw new Error('COMPANION_PANEL_SUPPRESSED');
      windowActions.push(String(args?.action));
      return undefined as T;
    }
    throw new Error('Unexpected IPC ' + command);
  }, async (name, receive) => {
    listeners.set(name, receive);
    return () => { listeners.delete(name); };
  });
  const app = renderer.createApp({
    setup() {
      useSmartCompanion(host, ref('ocean'), vi.fn());
      panel = useSmartSurface<PanelState>(host, 'panel', e => { throw e; });
      return () => null;
    },
  });
  const update = async (protect: boolean, panelVisible: boolean) => {
    locked = protect;
    const previous = pet;
    await listeners.get('smart-snapshot')!({
      snapshot, context: { locked, panelVisible, fullscreen: false, visible: true },
    });
    expect(pet).not.toBe(previous);
    expect(Boolean(pet?.quick)).toBe(!protect);
  };
  const open = async (view: 'chat' | 'feed') => {
    listeners.get('smart-action')!({ type: view });
    await vi.waitFor(() => expect(panel.value).toMatchObject({ view, visible: true, snapshot, failure: '' }));
  };
  app.mount({});
  try {
    await vi.waitFor(() => expect(pet).not.toBeNull());
    await update(true, false);
    expect(windowActions).toEqual([]);
    await update(false, false);
    await open('chat');
    await listeners.get('smart-action')!({ type: 'close' });
    await vi.waitFor(() => expect(panel.value?.visible).toBe(false));
    await open('feed');
    await update(true, true);
    expect(panel.value?.visible).toBe(false);
    await update(false, false);
    expect(windowActions).toEqual(['show', 'hide', 'show', 'hide']);
    await open('chat');
    expect(reads).toBe(1);
  } finally {
    app.unmount();
  }
  expect(listeners.size).toBe(0);
});
