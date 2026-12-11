import { describe, expect, it } from 'vitest';
import { surfaceEffects } from '../../apps/framework/frontend/src/core/appearance-state';
import { clonePersonalization, DEFAULT_PERSONALIZATION } from '../../apps/framework/frontend/src/core/personalization';
import { STAGE_VISUAL_IDS, STAGE_VISUAL_PRESETS, stageVisualPreset } from '../../apps/framework/frontend/src/core/stage-visuals';
import { UI_STYLE_PRESETS, uiStylePreset } from '../../apps/framework/frontend/src/core/ui-styles';
import { SUPPORTED_UI_STYLES } from '../../apps/framework/module-sdk/src/index';

describe('personalization behavior', () => {
  it('keeps pet drafts separate from saved preferences and shared defaults', () => {
    const saved = clonePersonalization();
    const draft = clonePersonalization(saved);
    draft.pet.enabled = true;
    draft.pet.size = 240;
    draft.pet.animated = false;
    expect(saved.pet).toEqual(DEFAULT_PERSONALIZATION.pet);
    expect(saved.pet.enabled).toBe(false);
    expect(saved.pet.size).toBe(160);
    expect(saved.pet.animated).toBe(true);
  });

  it('drops obsolete background and effects fields from loaded drafts', () => {
    const legacy = {
      ...clonePersonalization(),
      background: { assetId: 'old-private-image', placement: 'window', opacity: 75, blur: 0, dim: 25 },
      effects: { material: 'glass', transparency: 40, motion: 'full', decoration: 'petals' },
    };
    legacy.pet.enabled = true;
    legacy.pet.mode = 'in-app';
    expect(clonePersonalization(legacy)).toEqual({ pet: legacy.pet });
    expect(Object.keys(DEFAULT_PERSONALIZATION)).toEqual(['pet']);
  });

  it('offers a settings preset for each style understood by module packages', () => {
    expect(UI_STYLE_PRESETS.map(({ id }) => id).sort()).toEqual([...SUPPORTED_UI_STYLES].sort());
    expect(UI_STYLE_PRESETS.map(({ id }) => id)).toEqual(['lumen']);
    expect(uiStylePreset('lumen')).toMatchObject({ label: '虚幻炫光', theme: 'ocean' });
  });

  it.each(UI_STYLE_PRESETS)('derives solid default and frosted glass module surfaces from the $id style', ({ id }) => {
    expect(surfaceEffects(id)).toEqual({
      material: 'solid',
      transparency: 78,
      motion: 'off',
      transparentBackground: false,
    });
    expect(surfaceEffects(id, true)).toEqual({
      material: 'glass',
      transparency: 66,
      motion: 'subtle',
      transparentBackground: true,
    });
  });

  it('offers five selectable dynamic stage graphics with a safe default fallback', () => {
    expect(STAGE_VISUAL_PRESETS.map((item) => item.id)).toEqual([...STAGE_VISUAL_IDS]);
    expect(STAGE_VISUAL_PRESETS).toHaveLength(5);
    expect(stageVisualPreset('unknown').id).toBe('orbit');
    expect(stageVisualPreset('cyber-cube').label).toBe('四维超立方');
  });
});
