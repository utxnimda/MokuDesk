import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRenderer, proxyRefs, ssrContextKey } from 'vue';

const renderer = createRenderer<object, object>({
  insert() {}, remove() {}, patchProp() {}, createElement: () => ({}), createText: () => ({}),
  createComment: () => ({}), setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
});

// Exercise each Web App's actual setup, timers and worker calls without displaying the upstream iframe.
export function testDisplayPolling(prefix: 'dsh' | 't3', component: unknown) {
  describe(prefix + ' display visibility', () => {
    let unmount: (() => void) | undefined;
    afterEach(() => {
      unmount?.();
      unmount = undefined;
      vi.useRealTimers();
      vi.unstubAllGlobals();
    });

    async function mount(visible?: boolean, ready = Promise.resolve()) {
      vi.useFakeTimers();
      vi.stubGlobal('window', { addEventListener() {}, removeEventListener() {}, location: { origin: 'http://localhost' } });
      vi.stubGlobal('document', { documentElement: { dataset: {} } });
      const listeners = new Set<(value: boolean) => void>();
      const visibility = {
        get visible() { return visible; },
        onChange(fn: (v: boolean) => void) { listeners.add(fn); return () => listeners.delete(fn); },
      };
      const status = (state: string) => ({
        runtime: { state: 'running', install: { state }, sourceTask: { state: 'idle' } },
        config: {}, probe: {}, standalone: { delegated: false },
      });
      let install = 'running';
      const statusCall = vi.fn(async () => status(install));
      let calls: object[] = [];
      const tools = { list: async () => [], listModules: async () => [], openModule: vi.fn(), call: vi.fn(async () => 42) };
      const worker = vi.fn(async (method: string, params: object) => {
        switch (method) {
          case prefix + '.status': return statusCall();
          case prefix + '.logs': return { entries: [] };
          case prefix + '.mcp.sync': return { active: true };
          case prefix + '.mcp.poll': return { calls: calls.splice(0) };
          case prefix + '.mcp.respond':
          case prefix + '.theme.sync': return {};
          default: throw new Error('Unexpected worker method ' + method);
        }
      });
      const bridge = { ready, host: { tools, callWorker: worker, visibility: visible === undefined ? undefined : visibility } };
      const wrapper = component as { setup: (props: object, ctx: object) => Record<string, any> };
      let vm!: Record<string, any>;
      const app = renderer.createApp({ setup() {
        vm = proxyRefs(wrapper.setup({ bridge }, { expose() {} }));
        return () => null;
      } });
      app.provide(ssrContextKey, { modules: new Set() });
      app.mount({});
      unmount = () => { app.unmount(); unmount = undefined; };
      await vi.advanceTimersByTimeAsync(0);
      worker.mockClear();
      return {
        vm, calls, tools, worker, listeners, statusCall, status, finishInstall: () => { install = 'completed'; },
        show(next: boolean) { visible = next; for (const fn of listeners) fn(next); },
        count(suffix: string) { return worker.mock.calls.filter(([method]) => method === prefix + '.' + suffix).length; },
      };
    }

    it('pauses only periodic status and logs, keeps MCP alive and refreshes on return', async () => {
      const s = await mount(true);
      await vi.advanceTimersByTimeAsync(30_000);
      expect([s.count('status'), s.count('logs'), s.count('mcp.poll')]).toEqual([20, 20, 75]);
      s.worker.mockClear();
      s.show(false);
      s.calls.push({ callId: 'queued', grantRevision: 'rev', tool: { name: 'sample' }, arguments: { id: 1 } });
      s.finishInstall();
      await vi.advanceTimersByTimeAsync(30_000);
      expect(s.tools.call).toHaveBeenCalledWith({ name: 'sample' }, { id: 1 }, 'rev');
      expect(s.worker).toHaveBeenCalledWith(prefix + '.mcp.respond', { callId: 'queued', ok: true, result: 42 });
      expect(s.worker.mock.calls.some(([name]) => name.endsWith('.cancel') || name.endsWith('.stop'))).toBe(false);
      expect.soft([s.count('status'), s.count('logs'), s.count('mcp.poll')]).toEqual([0, 0, 75]);
      s.worker.mockClear();
      s.show(true);
      await vi.advanceTimersByTimeAsync(0);
      expect.soft(s.count('status')).toBe(1);
      expect.soft(s.vm.installState).toBe('completed');
      await vi.advanceTimersByTimeAsync(1_500);
      expect(s.count('status')).toBe(2);
    });

    it('honours initially hidden sessions and removes timers and listeners on unload', async () => {
      const s = await mount(false);
      expect(s.statusCall).toHaveBeenCalledTimes(1); // initial bootstrap is needed for delegation
      await vi.advanceTimersByTimeAsync(3_000);
      expect(s.count('status')).toBe(0);
      expect(s.count('mcp.poll')).toBe(7);
      s.show(true);
      await vi.advanceTimersByTimeAsync(0);
      expect(s.count('status')).toBe(1);
      unmount!();
      expect(s.listeners.size).toBe(0);
      expect(vi.getTimerCount()).toBe(0);
    });

    it('does not poll a running installation in the background, and immediately reads its progress on return', async () => {
      const s = await mount(true);
      s.show(false);
      await vi.advanceTimersByTimeAsync(30_000);
      expect.soft([s.count('status'), s.count('logs'), s.count('mcp.poll')]).toEqual([0, 0, 75]);
      s.worker.mockClear();
      const start = Date.now();
      let firstRead: number | undefined;
      s.statusCall.mockImplementationOnce(async () => {
        firstRead = Date.now() - start;
        return s.status('running');
      });
      s.show(true);
      await vi.advanceTimersByTimeAsync(1_500);
      expect(firstRead).toBe(0);
      expect(s.count('logs')).toBe(2);
    });

    it('retains foreground cadence for legacy hosts', async () => {
      const s = await mount();
      await vi.advanceTimersByTimeAsync(30_000);
      expect([s.count('status'), s.count('logs'), s.count('mcp.poll')]).toEqual([20, 20, 75]);
    });

    it('ignores stale display replies across a hide and restore', async () => {
      const s = await mount(true);
      let finish!: (value: ReturnType<typeof s.status>) => void;
      s.statusCall.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
      await vi.advanceTimersByTimeAsync(1_500);
      s.show(false);
      s.finishInstall();
      s.show(true);
      await vi.advanceTimersByTimeAsync(0);
      finish(s.status('running'));
      await vi.advanceTimersByTimeAsync(0);
      expect(s.vm.installState).toBe('completed');
    });

    it('does not install late timers after unmount during handshake', async () => {
      let finish!: () => void;
      const s = await mount(true, new Promise<void>(resolve => { finish = resolve; }));
      unmount!();
      finish();
      await vi.advanceTimersByTimeAsync(0);
      expect(vi.getTimerCount()).toBe(0);
      expect(s.worker).not.toHaveBeenCalled();
      expect(s.listeners.size).toBe(0);
    });
  });
}
