import { afterEach, describe, expect, it, vi } from 'vitest';
import { createSSRApp, effectScope, nextTick, ref, shallowRef } from 'vue';
import { renderToString } from 'vue/server-renderer';
import MasterOutput from '../../apps/features/companion_studio/frontend/MasterOutput.vue';
import { useActionPreview } from '../../apps/features/companion_studio/frontend/preview';
import { uploadLimitMiB, useOutputQuality } from '../../apps/features/companion_studio/frontend/quality';
import type { ActionId, ActionMeta, EngineKind, JobResult, StudioProject } from '../../apps/features/companion_studio/frontend/types';
import CompanionSettings from '../../apps/framework/frontend/src/components/CompanionSettings.vue';
import { mergeCompanionCatalog, type CompanionCatalog, type CompanionModel } from '../../apps/framework/frontend/src/companions/contracts';
import { createHostAdapter } from '../../apps/framework/frontend/src/core/host';
import { clonePersonalization } from '../../apps/framework/frontend/src/core/personalization';
import { parseCompanionOperation } from '../../apps/framework/module-sdk/src/companions';

describe('studio action quality', () => {
  it('defaults to HD and keeps video and sheet cadence independent', () => {
    const meta = shallowRef<ActionMeta | null>(null);
    const engine = ref<EngineKind>('local_sprite');
    const settings = useOutputQuality(meta, engine, ref('edits'));
    expect(settings.canvasOptions.value.map(p => p.size)).toEqual([256, 384, 512, 768, 4096]);
    expect(settings.generationQuality.value).toEqual({ canvasSize: 512, fps: 6 });
    settings.fps.value = 8;
    engine.value = 'local_video';
    expect(settings.generationQuality.value).toEqual({ canvasSize: 512, fps: 12, maxFrames: 48, durationSec: 4, startSec: 0 });
    expect(settings.clipLimit.value).toBe(4);
    settings.fps.value = 15;
    engine.value = 'free_image';
    expect(settings.generationQuality.value).toEqual({ canvasSize: 512, fps: 8 });
    engine.value = 'free_video';
    expect(settings.generationQuality.value.fps).toBe(15);
    expect(settings.clipLimit.value).toBe(3.2);
    settings.startSec.value = 1;
    settings.durationSec.value = 2;
    expect(settings.clipLimit.value).toBe(2);
    expect(settings.generationQuality.value.startSec).toBe(1);
    settings.maxFrames.value = 49;
    expect(settings.clipLimit.value).toBeNull();
  });

  it('keeps existing custom canvas sizes and allows a separate local rematte choice', async () => {
    const meta = shallowRef<ActionMeta | null>({ canvasSize: 320 } as ActionMeta);
    const settings = useOutputQuality(meta, ref('shared_sprite'), ref('edits'));
    expect(settings.canvasOptions.value.map(p => p.size)).toContain(320);
    expect(settings.rematteCanvas.value).toBe(320);
    expect(settings.desktopSize.value).toBe(320);
    settings.rematteCanvas.value = 768;
    expect(settings.generationQuality.value.canvasSize).toBe(320);
    meta.value = null;
    await nextTick();
    expect(settings.rematteCanvas.value).toBe(512);
    expect(settings.canvasOptions.value).toHaveLength(5);
  });

  it('requests a 4K master independently of the AI request size and previews the actual desktop size', async () => {
    const meta = shallowRef<ActionMeta | null>(null);
    const settings = useOutputQuality(meta, ref('shared_sprite'), ref('edits'));
    settings.canvas.value = 4096;
    expect(settings.generationQuality.value).toEqual({ canvasSize: 4096, fps: 6 });
    meta.value = { canvasSize: 4096, desktopSize: 512 } as ActionMeta;
    await nextTick();
    expect(settings.rematteCanvas.value).toBe(4096);
    expect(settings.desktopSize.value).toBe(512);
    meta.value = { canvasSize: 4096 } as ActionMeta;
    expect(settings.desktopSize.value).toBeUndefined();
  });

  it('only displays the master path for 4K actions and flags missing output', async () => {
    const render = (canvasSize: number, masterPath?: string) => renderToString(createSSRApp(MasterOutput, {
      action: { canvasSize, masterPath, masterBytes: 40 * 1024 * 1024 } as ActionMeta,
    }));
    const path = 'C:/demo/idle-master.png';
    const html = await render(4096, path);
    for (const token of [path, '4096×4096', '40.0 MiB', '复制路径', 'readonly', '播放版', '替换', '删除', '先复制文件']) expect(html).toContain(token);
    expect(await render(768, path)).not.toContain(path);
    expect(await render(4096)).toContain('未找到母版路径');
  });

  it('raises the local video upload limit only for the 4K master', () => {
    expect(uploadLimitMiB('video', 4096)).toBe(512);
    expect(uploadLimitMiB('video', 768)).toBe(32);
    expect(uploadLimitMiB('sprite', 4096)).toBe(10);
    expect(uploadLimitMiB('character', 4096)).toBe(10);
  });

  it('only requests a non-default AI sheet size for shared image APIs', () => {
    const mode = ref<'edits' | 'generations' | 'chat_image'>('edits');
    const engine = ref<EngineKind>('shared_sprite');
    const settings = useOutputQuality(ref(null), engine, mode);
    expect(settings.generationQuality.value).not.toHaveProperty('imageSize');
    settings.imageSize.value = '1536x1024';
    expect(settings.generationQuality.value.imageSize).toBe('1536x1024');
    mode.value = 'generations';
    settings.imageSize.value = '1024x1536';
    expect(settings.generationQuality.value.imageSize).toBe('1024x1536');
    mode.value = 'chat_image';
    expect(settings.generationQuality.value).not.toHaveProperty('imageSize');
    mode.value = 'edits';
    engine.value = 'free_image';
    expect(settings.generationQuality.value).not.toHaveProperty('imageSize');
  });
});

describe('studio APNG previews', () => {
  const project = { id: 'cat', actions: { idle: {}, wave: {} } } as StudioProject;
  const result = {
    project, actionId: 'idle', previewBytes: 5, previewRevision: 'v1',
    previewUrl: '', stillUrl: 'still', frameThumbs: [],
  } as unknown as JobResult;
  afterEach(() => { vi.restoreAllMocks(); });

  it('joins binary chunks in order and revokes the URL on replacement or teardown', async () => {
    const urls = vi.spyOn(URL, 'createObjectURL').mockReturnValueOnce('blob:first').mockReturnValueOnce('blob:second');
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const callWorker = vi.fn(async (method: string, params: Record<string, unknown>) => {
      expect(method).toBe('studio.action.preview.chunk');
      expect(params).toMatchObject({ projectId: 'cat', actionId: 'idle', revision: 'v1' });
      return params.offset === 0 ? { total: 5, nextOffset: 3, data: 'AAH/' } : { total: 5, nextOffset: 5, data: 'A4A=' };
    });
    const scope = effectScope();
    const view = scope.run(() => useActionPreview({ callWorker: callWorker as never }, ref(project), ref('idle')))!;
    await view.load(result);
    expect(callWorker.mock.calls.map(([, params]) => params.offset)).toEqual([0, 3]);
    const blob = urls.mock.calls[0][0] as Blob;
    expect(blob.type).toBe('image/png');
    expect(Array.from(new Uint8Array(await blob.arrayBuffer()))).toEqual([0, 1, 255, 3, 128]);
    expect(view.preview.value?.previewUrl).toBe('blob:first');
    await view.load(result);
    expect(revoke).toHaveBeenCalledWith('blob:first');
    scope.stop();
    expect(revoke).toHaveBeenCalledWith('blob:second');
  });

  it('drops a stale chunk and job result after switching actions and uses inline animation directly', async () => {
    let complete!: (data: unknown) => void;
    const chunk = new Promise(resolve => { complete = resolve; });
    const callWorker = vi.fn(async (method: string) => method === 'studio.action.preview.chunk'
      ? chunk : { ...result, projectId: 'cat', actionId: 'wave', previewUrl: 'inline' });
    const scope = effectScope();
    const action = ref<ActionId>('idle');
    const view = scope.run(() => useActionPreview({ callWorker: callWorker as never }, ref(project), action))!;
    const pending = view.load(result);
    expect(view.preview.value?.stillUrl).toBe('still');
    action.value = 'wave';
    await nextTick();
    complete({ total: 5, nextOffset: 3, data: 'AAH/' });
    await pending;
    await view.load(result);
    expect(callWorker).toHaveBeenCalledTimes(2);
    expect(view.preview.value?.previewUrl).toBe('inline');
    expect(view.failure.value).toBe('');
    scope.stop();
  });

  it('stops on invalid offsets and lets the user retry without hiding the still', async () => {
    const callWorker = vi.fn().mockResolvedValue({ total: 5, nextOffset: 0, data: 'AAH/' });
    const scope = effectScope();
    const view = scope.run(() => useActionPreview({ callWorker }, ref(project), ref('idle')))!;
    await view.load(result);
    expect(callWorker).toHaveBeenCalledTimes(1);
    expect(view.failure.value).toContain('分片');
    expect(view.preview.value?.stillUrl).toBe('still');
    expect(view.loading.value).toBe(false);
    scope.stop();
  });
});

describe('custom companion registration & studio contracts', () => {
  it('merges builtin and custom companions without overriding builtin IDs', () => {
    const builtin: CompanionCatalog = {
      defaultId: 'amu-01',
      models: [
        { id: 'amu-01', label: '阿沐', description: '内置', assets: { idle: '/a.png', still: '/a-s.png' } },
      ],
    };
    const custom: CompanionModel[] = [
      { id: 'amu-01', label: '伪造', description: '冲突', custom: true, assets: { idle: '/x.png', still: '/x-s.png' } },
      { id: 'custom-cat-01', label: '小橘猫', description: '工坊生成', custom: true, assets: { idle: 'http://127.0.0.1:9999/n/custom-cat-01/idle.png', still: 'http://127.0.0.1:9999/n/custom-cat-01/still.png' } },
    ];
    const merged = mergeCompanionCatalog(builtin, custom);
    expect(merged.defaultId).toBe('amu-01');
    expect(merged.models.map((m) => m.id)).toEqual(['amu-01', 'custom-cat-01']);
    expect(merged.models[0].label).toBe('阿沐');
    expect(merged.models[1].custom).toBe(true);
  });

  it('validates module SDK companion operations strictly', () => {
    expect(parseCompanionOperation('list', {})).toEqual({ action: 'list', params: {} });
    expect(parseCompanionOperation('install', { exportId: 'custom-cat-01' })).toEqual({
      action: 'install',
      params: { exportId: 'custom-cat-01' },
    });
    expect(parseCompanionOperation('select', { modelId: 'custom-cat-01' })).toEqual({
      action: 'select',
      params: { modelId: 'custom-cat-01' },
    });
    expect(() => parseCompanionOperation('install', { exportId: '../escape' })).toThrow();
    expect(() => parseCompanionOperation('install', { exportId: 'C:/bad' })).toThrow();
    expect(() => parseCompanionOperation('delete', { id: 'custom-cat-01' })).toThrow();
  });

  it('renders custom companion badge and delete action in CompanionSettings', async () => {
    const catalog: CompanionCatalog = {
      defaultId: 'amu-01',
      models: [
        { id: 'amu-01', label: '阿沐', description: '内置', assets: { idle: '/a.png', still: '/a-s.png' } },
        { id: 'custom-fox-01', label: '小狐狸', description: '由桌宠工坊生成', custom: true, assets: { idle: '/f.png', still: '/f-s.png' } },
      ],
    };
    const host = createHostAdapter(async () => ({}) as never);
    const html = await renderToString(createSSRApp(CompanionSettings, {
      host,
      catalog,
      modelValue: clonePersonalization().pet,
      disabled: false,
    }));
    expect(html).toContain('小狐狸');
    expect(html).toContain('自定义');
    expect(html).toContain('删除自定义桌宠 小狐狸');
  });
});
