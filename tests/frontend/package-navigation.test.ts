import { describe, expect, it } from 'vitest';
import { canOpenPackage, type InstalledModule } from '../../apps/framework/frontend/src/core/packages';
import { resolveRoute, moduleRoute } from '../../apps/framework/frontend/src/core/navigation';

describe('historical package names remain separate from shell routes', () => {
  for (const id of ['workspace','settings','diagnostics','packages','version'] as const) {
    it(id, () => {
      const installed = { id, enabled: true, selectedVersion: '1.0.0', selectedDigest: 'abc',
        versions: [{ version: '1.0.0', digest: 'abc', compatible: true }] } as InstalledModule;
      expect(canOpenPackage(installed)).toBe(true);
      const reopened = JSON.parse(JSON.stringify([installed])) as InstalledModule[];
      expect(resolveRoute(id, reopened)).toEqual({ page: id, selected: undefined });
      expect(resolveRoute(moduleRoute(id), reopened)).toEqual({ page: undefined, selected: installed });
      expect(resolveRoute(moduleRoute(id), [])).toEqual({ page: 'packages', selected: undefined });
    });
  }
});
