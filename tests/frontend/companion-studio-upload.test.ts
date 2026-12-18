import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRenderer, nextTick, proxyRefs, ssrContextKey } from 'vue';
import StudioApp from '../../apps/features/companion_studio/frontend/StudioApp.vue';

const renderer = createRenderer<object, object>({
  insert() {}, remove() {}, patchProp() {}, createElement: () => ({}), createText: () => ({}),
  createComment: () => ({}), setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
});
const cleanups: Array<() => void> = [];
afterEach(() => cleanups.splice(0).forEach(cleanup => cleanup()));

interface StudioVM {
  newCharFile: File;
  newLabel: string;
  error: string;
  createProject(): Promise<void>;
  registerToMokuDesk(select: boolean): Promise<void>;
}

async function studio(failure = '') {
  const calls: string[] = [];
  const project = { id: 'sample', label: '测试角色', actions: {} };
  const host = {
    async callWorker(method: string, params: Record<string, unknown>) {
      calls.push(method);
      switch (method) {
        case 'studio.bootstrap':
          return { projects: [project], actionPresets: {}, freeProviders: { configs: {} }, sharedAi: {} };
        case 'studio.upload.begin':
          expect(params.totalBytes).toBe(3);
          return { uploadId: 'up' };
        case 'studio.upload.chunk':
          if (failure === 'unmount') app.unmount();
          return { uploadId: 'up', written: failure === 'short' ? 2 : 3 };
        case 'studio.upload.finish':
          return { uploadId: failure === 'mismatch' ? 'foreign' : 'up', kind: 'character', bytes: 3 };
        case 'studio.upload.abort':
          expect(params.uploadId).toBe('up');
          return { state: 'aborted' };
        case 'studio.project.create':
          if (failure === 'rejected') throw new Error('工程数量已满');
          return project;
        case 'studio.pet.export':
          return { exportId: 'sample-export' };
        default:
          throw new Error('未模拟的方法 ' + method);
      }
    },
    companions: {
      async install(id: string) {
        calls.push('install:' + id);
        if (failure === 'install') throw new Error('安装失败');
        return project;
      },
      async select(id: string) { calls.push('select:' + id); },
    },
  };
  let vm!: StudioVM;
  const component = StudioApp as unknown as { setup(props: object, context: object): StudioVM };
  const app = renderer.createApp({ setup() {
    vm = proxyRefs(component.setup({ host }, { expose() {} }));
    return () => null;
  } });
  app.provide(ssrContextKey, { modules: new Set() });
  app.mount({});
  if (failure !== 'unmount') cleanups.push(() => app.unmount());
  await nextTick();
  vm.newCharFile = new File(['abc'], 'image.png');
  vm.newLabel = '测试角色';
  return { vm, calls };
}

describe('studio upload ownership', () => {
  it.each(['short', 'mismatch', 'unmount'])('aborts before handing off after %s', async failure => {
    const { vm, calls } = await studio(failure);
    await vm.createProject();
    expect(calls).not.toContain('studio.project.create');
    expect(calls.at(-1)).toBe('studio.upload.abort');
  });

  it('reclaims a finished upload on rejection and preserves the reason', async () => {
    const { vm, calls } = await studio('rejected');
    await vm.createProject();
    expect(calls.slice(-2)).toEqual(['studio.project.create', 'studio.upload.abort']);
    expect(vm.error).toContain('工程数量已满');
  });

  it('hands a valid upload over once and leaves it alone', async () => {
    const { vm, calls } = await studio();
    await vm.createProject();
    expect(calls.slice(-4)).toEqual(['studio.upload.begin', 'studio.upload.chunk', 'studio.upload.finish', 'studio.project.create']);
  });

  it('uses the installation receipt for explicit selection only', async () => {
    const { vm, calls } = await studio();
    await vm.registerToMokuDesk(false);
    expect(calls.slice(-2)).toEqual(['studio.pet.export', 'install:sample-export']);
    await vm.registerToMokuDesk(true);
    expect(calls.slice(-3)).toEqual(['studio.pet.export', 'install:sample-export', 'select:sample']);
  });

  it('does not select a failed installation', async () => {
    const { vm, calls } = await studio('install');
    await vm.registerToMokuDesk(true);
    expect(calls.at(-1)).toBe('install:sample-export');
    expect(vm.error).toContain('安装失败');
  });
});
