import { describe, expect, it, vi } from 'vitest';
import fixture from '../fixtures/package-contract.json';
import { SUPPORTED_APPEARANCES, SUPPORTED_UI_STYLES, resolveMessageAppearance } from '../../apps/framework/module-sdk/src/index';
import { DEFAULT_SETTINGS } from '../../apps/framework/frontend/src/core/host';
import { STAGE_VISUAL_IDS } from '../../apps/framework/frontend/src/core/stage-visuals';
import { createPackageBroker, packageAppearance } from '../../apps/framework/frontend/src/core/package-broker';
import { parseSemver, scheduleCatalogChecks } from '../../apps/framework/frontend/src/core/packages';
import { readFileSync } from 'node:fs';
const css = readFileSync(new URL('../../apps/framework/frontend/src/themes.css', import.meta.url), 'utf8');

describe('shared host and package contract', () => {
  it('cancels obsolete startup and periodic checks, then restarts under the new policy', () => {
    vi.useFakeTimers();
    try {
      const check = vi.fn();
      const first = scheduleCatalogChecks(true, 6, check);
      vi.advanceTimersByTime(9_000);
      first();
      const manual = scheduleCatalogChecks(true, 0, check);
      vi.advanceTimersByTime(24 * 3_600_000);
      expect(check).not.toHaveBeenCalled();
      manual();
      const off = scheduleCatalogChecks(false, 6, check);
      vi.advanceTimersByTime(24 * 3_600_000);
      expect(check).not.toHaveBeenCalled();
      off();
      const resumed = scheduleCatalogChecks(true, 1, check);
      vi.advanceTimersByTime(3_610_000);
      expect(check).toHaveBeenCalledTimes(2);
      resumed();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });
  it('keeps installed package versions and sorting on the same numeric grammar', () => {
    for (const { version, accepted } of fixture.versions) expect(Boolean(parseSemver(version))).toBe(accepted);
  });
  it('forwards published methods and rejects reserved and oversized names', async () => {
    for (const { patch, pack } of fixture.cases) {
      if (patch.methods?.length !== 1 || (!pack && patch.methods[0].startsWith('legacy.'))) continue;
      const call = vi.fn(async () => ({}));
      const broker = createPackageBroker('g', call, () => {});
      await broker.receive({ type: 'ready', generation: 'g' }, () => {});
      await broker.receive({ type: 'call', generation: 'g', id: '1', method: patch.methods[0], params: {} }, () => {});
      expect(call, patch.methods[0]).toHaveBeenCalledTimes(pack ? 1 : 0);
      broker.dispose();
    }
  });
  it('keeps desktop settings, SDK, default appearance, styles and CSS in sync', () => {
    expect(SUPPORTED_APPEARANCES).toEqual(fixture.themes);
    expect(SUPPORTED_UI_STYLES).toEqual(fixture.styles);
    expect(STAGE_VISUAL_IDS).toEqual(fixture.visuals);
    expect(fixture.themes).toContain(DEFAULT_SETTINGS.theme);
    expect(fixture.styles).toContain(DEFAULT_SETTINGS.uiStyle);
    expect(fixture.visuals).toContain(DEFAULT_SETTINGS.stageVisual);
    for (const theme of SUPPORTED_APPEARANCES) {
      const message = packageAppearance(theme);
      expect(resolveMessageAppearance(message.theme, message.appearance)).toBe(theme);
      expect(css).toContain('data-theme="' + theme + '"');
    }
  });
});
