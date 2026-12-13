import { describe, expect, it } from 'vitest';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { canDisplayCompanion, clampCompanionPosition, companionActionDuration, companionActionMedia, companionBox, companionExtraActions, companionFrame, companionOpacity, companionPrimaryAction, companionSize, findCompanion, type CompanionCatalog, type CompanionModel } from '../../apps/framework/frontend/src/companions/contracts';
import CompanionOverlay from '../../apps/framework/frontend/src/companions/CompanionOverlay.vue';
import CompanionPet from '../../apps/framework/frontend/src/companions/CompanionPet.vue';
import CompanionSettings from '../../apps/framework/frontend/src/components/CompanionSettings.vue';
import LumenHeroVisual from '../../apps/framework/frontend/src/components/LumenHeroVisual.vue';
import WorkspacePage from '../../apps/framework/frontend/src/components/WorkspacePage.vue';
import { createHostAdapter } from '../../apps/framework/frontend/src/core/host';
import { clonePersonalization } from '../../apps/framework/frontend/src/core/personalization';

const catalog: CompanionCatalog = {
  defaultId: 'demo',
  models: [{ id: 'demo', label: 'Demo', description: 'Fixture only', assets: { idle: '/idle.png', walk: '/walk.png', still: '/still.png', wave: '/wave.png', sleep: '/sleep.png' } }],
};
const emptyCatalog: CompanionCatalog = { defaultId: null, models: [] };
const loopModel: CompanionModel = {
  id: 'video-fixture', label: 'Video fixture', description: 'A single real loop, fixture only',
  assets: { idle: '/loop.apng', still: '/still.png' },
};

describe('companion selection and visible bounds', () => {
  it('supports an explicitly empty catalog until authorized resources are added', () => {
    expect(findCompanion(emptyCatalog, null)).toBeUndefined();
    expect(findCompanion(undefined, null)).toBeUndefined();
  });

  it('only enhances opted-in pictures, keeping the original alpha for hit testing', async () => {
    const render = (model: CompanionModel) =>
      renderToString(createSSRApp(CompanionPet, { model, size: 160, animated: true }));
    const html = await render({ ...loopModel, enhanceLines: true });
    expect(html).toContain('preserveAlpha="true"');
    expect(html).toContain('in2="SourceGraphic"');
    expect(html).toContain('filter:url(#');
    expect(await render(loopModel)).not.toContain('feConvolveMatrix');
  });

  it.each(['desktop', 'in-app'] as const)('does not revive a saved enabled %s companion without its resources', (mode) => {
    const saved = { ...clonePersonalization().pet, enabled: true, mode, modelId: 'removed-model' };
    expect(canDisplayCompanion(emptyCatalog, saved, mode)).toBe(false);
    expect(canDisplayCompanion(catalog, saved, mode)).toBe(false);
    expect(canDisplayCompanion(emptyCatalog, { ...saved, modelId: null }, mode)).toBe(false);
    expect(canDisplayCompanion(catalog, { ...saved, modelId: 'demo' }, mode)).toBe(true);
    expect(canDisplayCompanion(catalog, { ...saved, enabled: false, modelId: 'demo' }, mode)).toBe(false);
  });

  it('renders a clear empty settings state without enable or show controls', async () => {
    const saved = { ...clonePersonalization().pet, enabled: true, modelId: 'removed-model' };
    const html = await renderToString(createSSRApp(CompanionSettings, {
      host: createHostAdapter(), catalog: emptyCatalog, modelValue: saved, disabled: false,
    }));
    expect(html).toContain('暂无可用宠物资源，等待添加已授权资源');
    expect(html).not.toContain('<input');
    expect(html).not.toContain('独立桌面悬浮宠物');
    expect(html).not.toContain('<img');
  });

  it('renders no in-app bubble or recall control for an obsolete enabled model', async () => {
    const saved = { ...clonePersonalization().pet, enabled: true, mode: 'in-app' as const, modelId: 'removed-model' };
    const html = await renderToString(createSSRApp(CompanionOverlay, { catalog: emptyCatalog, settings: saved }));
    expect(html).not.toContain('companion-overlay');
    expect(html).not.toContain('role="alert"');
    expect(html).not.toContain('<button');
  });

  it('uses the default only for an unselected model, not for a missing explicit model', () => {
    expect(findCompanion(catalog, null)).toBe(catalog.models[0]);
    expect(findCompanion(catalog, 'demo')).toBe(catalog.models[0]);
    expect(findCompanion(catalog, 'removed-model')).toBeUndefined();
    expect(findCompanion({ defaultId: 'demo', models: [] }, null)).toBeUndefined();
  });
  it('keeps all available sizes and opacity values bounded and reserves room for the interaction controls', () => {
    expect(companionSize(Number.NaN)).toBe(160);
    expect(companionSize(1)).toBe(96);
    expect(companionSize(1000)).toBe(256);
    expect(companionOpacity(Number.NaN)).toBe(100);
    expect(companionOpacity(5)).toBe(25);
    expect(companionOpacity(180)).toBe(100);
    expect(companionOpacity(65)).toBe(65);
    expect(companionBox(96)).toEqual({ width: 240, height: 196 });
    expect(companionBox(256)).toEqual({ width: 336, height: 356 });
  });
  it('clamps a dragged companion when the host shrinks without persisting a stale position', () => {
    const box = companionBox(256);
    expect(clampCompanionPosition({ x: 1100, y: 700 }, { width: 860, height: 620 }, box)).toEqual({ x: 524, y: 264 });
    expect(clampCompanionPosition({ x: -40, y: -20 }, { width: 860, height: 620 }, box)).toEqual({ x: 0, y: 0 });
  });
  it('does not create negative or non-finite coordinates in a very small viewport', () => {
    expect(clampCompanionPosition({ x: Number.NaN, y: Infinity }, { width: 200, height: 100 }, companionBox(256))).toEqual({ x: 0, y: 0 });
  });
});

describe('companion assets and action availability', () => {
  it('exposes the real thinking video with explicit duration and primary interaction', async () => {
    const thinking: CompanionModel = { ...loopModel, assets: { ...loopModel.assets, thinking: '/thinking.mp4' },
      actionDurationsMs: { thinking: 6042 }, actionMediaTypes: { thinking: 'video' }, primaryAction: 'thinking' };
    expect(companionExtraActions(thinking)).toEqual(['thinking']);
    expect(companionActionDuration(thinking, 'thinking')).toBe(6042);
    expect(companionActionMedia(thinking, 'thinking')).toBe('video');
    expect(companionPrimaryAction(thinking)).toBe('thinking');
    const html = await renderToString(createSSRApp(CompanionPet, { model: thinking, size: 160, animated: true }));
    expect(html).toContain('aria-label="宠物菜单"');
    expect(html).not.toContain('aria-label="托腮思考"');
    expect(html).toContain('点击托腮思考');
    expect(html).toContain('src="/loop.apng"');
    expect(html).not.toContain('宠物挥手');
    expect(html).not.toContain('宠物活动一下');
  });

  it('keeps legacy timings and wave interaction but never guesses a thinking duration', () => {
    expect(companionActionDuration(catalog.models[0], 'wave')).toBe(1800);
    expect(companionActionDuration(catalog.models[0], 'walk')).toBe(3984);
    expect(companionPrimaryAction(catalog.models[0])).toBe('wave');
    const missing = { ...loopModel, assets: { ...loopModel.assets, thinking: '/thinking.mp4' } };
    expect(companionExtraActions(missing)).toEqual([]);
    for (const duration of [0, -1, Number.NaN, Infinity, 2_147_483_648]) {
      expect(companionExtraActions({ ...missing, actionDurationsMs: { thinking: duration } })).toEqual([]);
    }
  });

  it('accepts a single loop with a static frame without inventing extra actions', () => {
    expect(companionExtraActions(loopModel)).toEqual([]);
    expect(companionFrame(loopModel, 'idle', true)).toEqual({ action: 'idle', source: '/loop.apng' });
    for (const action of ['walk', 'wave', 'sleep'] as const) {
      expect(companionFrame(loopModel, action, true)).toEqual({ action: 'idle', source: '/loop.apng' });
    }
  });

  it('keeps legacy five-asset models compatible while pause overrides every action', () => {
    const model = catalog.models[0];
    expect(companionExtraActions(model)).toEqual(['walk', 'wave', 'sleep']);
    for (const action of ['idle', 'walk', 'wave', 'sleep'] as const) {
      expect(companionFrame(model, action, true)).toEqual({ action, source: model.assets[action] });
      expect(companionFrame(model, action, false)).toEqual({ action: 'still', source: model.assets.still });
    }
  });

  it('does not expose blank resources or duplicate poses as separate actions', () => {
    const aliased: CompanionModel = { ...loopModel, assets: { ...loopModel.assets, walk: '/loop.apng', wave: '/still.png', sleep: ' ' } };
    expect(companionExtraActions(aliased)).toEqual([]);
    const duplicates: CompanionModel = { ...loopModel, assets: { ...loopModel.assets, walk: '/shared.apng', wave: '/shared.apng', sleep: '/rest.png' } };
    expect(companionExtraActions(duplicates)).toEqual(['sleep']);
    expect(companionFrame(duplicates, 'wave', true)).toEqual({ action: 'idle', source: '/loop.apng' });
  });

  it('renders only real controls and a defined image source for a single-loop pet', async () => {
    const html = await renderToString(createSSRApp(CompanionPet, { model: loopModel, size: 160, animated: true }));
    expect(html).toContain('src="/loop.apng"');
    expect(html).toContain('aria-label="暂停宠物动画"');
    expect(html).toContain('aria-label="宠物菜单"');
    expect(html).not.toContain('aria-label="暂时收起宠物"');
    for (const unavailable of ['宠物挥手', '宠物活动一下', '让宠物休息', '点击挥手']) expect(html).not.toContain(unavailable);
    expect(html).not.toContain('undefined');
  });

  it.each([{ animated: false }, { animated: true, active: false }, { animated: true, reducedMotion: true }])('renders the static image when animation is suppressed: %j', async (preferences) => {
    const html = await renderToString(createSSRApp(CompanionPet, { model: loopModel, size: 160, ...preferences }));
    expect(html).toContain('src="/still.png"');
    expect(html).toContain('data-action="still"');
    expect(html).not.toContain('src="/loop.apng"');
  });

  it('renders eat action and custom opacity CSS variable cleanly on the companion avatar', async () => {
    const dining: CompanionModel = {
      ...loopModel,
      assets: { ...loopModel.assets, eat: '/eat.png' },
      actionDurationsMs: { eat: 4000 },
      actionLabels: { eat: '吃饭' },
    };
    expect(companionExtraActions(dining)).toEqual(['eat']);
    const html = await renderToString(createSSRApp(CompanionPet, { model: dining, size: 160, opacity: 60, animated: true, actionMode: 'eat' }));
    expect(html).toContain('data-action="eat"');
    expect(html).toContain('src="/eat.png"');
    expect(html).toContain('--pet-opacity:0.6');
  });

  it('docks a miniature dynamic graphic in an upper corner when the companion is shown, and expands it when solo or in zen mode', async () => {
    const withCompanion = await renderToString(createSSRApp(LumenHeroVisual, { companion: loopModel, stageVisual: 'mobius' }));
    expect(withCompanion).toContain('lumen-companion-stage');
    expect(withCompanion).toContain('lumen-mini-graphic');
    expect(withCompanion).toContain('data-visual="mobius"');
    expect(withCompanion).not.toContain('lumen-hero-graphic-stage');
    const soloGraphic = await renderToString(createSSRApp(LumenHeroVisual, { stageVisual: 'cyber-cube' }));
    expect(soloGraphic).toContain('lumen-hero-graphic-stage');
    expect(soloGraphic).toContain('data-visual="cyber-cube"');
    expect(soloGraphic).not.toContain('lumen-companion-stage');
    expect(soloGraphic).not.toContain('lumen-mini-graphic');
    const zen = await renderToString(createSSRApp(WorkspacePage, {
      modules: [], desktop: true, uiStyle: 'lumen', palette: 'ocean', stageVisual: 'nebula-vortex', zen: true,
    }));
    expect(zen).toContain('workspace-zen-visual');
    expect(zen).toContain('data-visual="nebula-vortex"');
    expect(zen).toContain('zen-visual-switcher');
  });

  it('keeps app settings focused on role selection and sends operation guidance to the pet menu', async () => {
    const settings = { ...clonePersonalization().pet, enabled: true, modelId: loopModel.id };
    const html = await renderToString(createSSRApp(CompanionSettings, {
      host: createHostAdapter(), catalog: { defaultId: loopModel.id, models: [loopModel] },
      modelValue: settings, disabled: false,
    }));
    expect(html).toContain('Video fixture');
    expect(html).toContain(loopModel.description);
    expect(html).toContain('右键宠物');
    expect(html).not.toContain('播放角色动画');
    expect(html).not.toContain('走动');
    expect(html).not.toContain('挥手');
  });
});
