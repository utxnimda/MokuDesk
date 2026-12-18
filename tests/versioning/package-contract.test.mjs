import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { validateManifest } from '../../scripts/module-pack.mjs';
import { buildCatalogFromReleases, validateCatalog } from '../../scripts/catalog.mjs';

const fixture = JSON.parse(readFileSync(new URL('../fixtures/package-contract.json', import.meta.url)));
for (const { patch, pack } of fixture.cases) {
  test('package boundary ' + JSON.stringify(patch), () => {
    const run = () => validateManifest({ ...fixture.manifest, ...patch });
    if (pack) assert.doesNotThrow(run);
    else assert.throws(run);
  });
}
for (const { version, channel, accepted } of fixture.versions) {
  test('module catalog and packer agree on ' + version + ' / ' + channel, () => {
    const name = 'demo-' + version + '.ndpkg';
    const url = 'https://example.invalid/' + name;
    const sha256 = 'e'.repeat(64);
    const catalog = buildCatalogFromReleases({
      repo: 'example/demo', publicModules: ['demo'], generatedAt: 1,
      releases: [{ tag_name: 'modules/demo/v' + version, prerelease: channel === 'beta',
        assets: [{ name, size: 500, browser_download_url: url }], sidecars: { sha256Sums: sha256 + '  ' + name } }],
    });
    const meta = { version, channel, publishedAt: 1, hostApi: 1, dataSchema: 1, target: 'windows-x64', bytes: 500,
      fileName: name, downloadUrl: url, sha256 };
    const validate = () => validateCatalog({ ...catalog, modules: [{ id: 'demo', label: 'Demo', versions: [meta] }] });
    const pack = () => validateManifest({ ...fixture.manifest, version });
    if (accepted) {
      assert.equal(catalog.modules[0].versions[0].channel, channel);
      assert.doesNotThrow(validate);
      assert.doesNotThrow(pack);
    } else {
      assert.deepEqual(catalog.modules, []);
      assert.throws(validate);
      assert.throws(pack);
    }
  });
}
