import { describe, expect, it } from 'vitest';
import { createSSRApp } from 'vue';
import { renderToString } from 'vue/server-renderer';
import CompanionSettings from '../../apps/framework/frontend/src/components/CompanionSettings.vue';
import { mergeCompanionCatalog, type CompanionCatalog, type CompanionModel } from '../../apps/framework/frontend/src/companions/contracts';
import { createHostAdapter } from '../../apps/framework/frontend/src/core/host';
import { clonePersonalization } from '../../apps/framework/frontend/src/core/personalization';
import { parseCompanionOperation } from '../../apps/framework/module-sdk/src/companions';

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
