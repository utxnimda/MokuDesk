import assert from 'node:assert/strict';
import test from 'node:test';
import {
  buildCatalogFromReleases,
  compareSemverDesc,
  parseSha256Sums,
  renderCatalogLandingHtml,
  validateCatalog,
} from '../../scripts/catalog.mjs';

const SHA_A = 'a'.repeat(64);
const SHA_B = 'b'.repeat(64);
const SHA_C = 'c'.repeat(64);
const SHA_D = 'd'.repeat(64);

test('parseSha256Sums parses standard and asterisk checksum lines', () => {
  const sums = parseSha256Sums(`${SHA_A}  MokuDesk_1.6.0_x64-setup.exe\n${SHA_B} *t3-code-0.3.0.ndpkg\n`);
  assert.equal(sums.get('MokuDesk_1.6.0_x64-setup.exe'), SHA_A);
  assert.equal(sums.get('t3-code-0.3.0.ndpkg'), SHA_B);
});

test('compareSemverDesc orders stable ahead of prerelease and higher versions first', () => {
  const sorted = ['0.2.0', '1.0.0-beta.1', '1.0.0', '0.10.0'].sort(compareSemverDesc);
  assert.deepEqual(sorted, ['1.0.0', '1.0.0-beta.1', '0.10.0', '0.2.0']);
});

test('buildCatalogFromReleases filters to publicModules allowlist and extracts app + module releases', () => {
  const releases = [
    {
      tag_name: 'v1.6.0',
      draft: false,
      prerelease: false,
      published_at: '2026-12-15T05:00:00Z',
      html_url: 'https://github.com/utxnimda/MokuDesk/releases/tag/v1.6.0',
      body: '新增暮霭柔暗主题与 T3 Code 插件。',
      assets: [
        { name: 'MokuDesk_1.6.0_x64-setup.exe', size: 33710798, browser_download_url: 'https://github.com/utxnimda/MokuDesk/releases/download/v1.6.0/MokuDesk_1.6.0_x64-setup.exe' },
        { name: 'MokuDesk_1.6.0_windows-x64_portable.zip', size: 37462463, browser_download_url: 'https://github.com/utxnimda/MokuDesk/releases/download/v1.6.0/MokuDesk_1.6.0_windows-x64_portable.zip' },
      ],
      sidecars: {
        sha256Sums: `${SHA_A}  MokuDesk_1.6.0_x64-setup.exe\n${SHA_B}  MokuDesk_1.6.0_windows-x64_portable.zip\n`,
      },
    },
    {
      tag_name: 'v1.5.0',
      draft: false,
      prerelease: false,
      published_at: '2026-12-14T05:00:00Z',
      html_url: 'https://github.com/utxnimda/MokuDesk/releases/tag/v1.5.0',
      body: '旧版本',
      assets: [
        { name: 'MokuDesk_1.5.0_x64-setup.exe', size: 33000000, browser_download_url: 'https://github.com/utxnimda/MokuDesk/releases/download/v1.5.0/MokuDesk_1.5.0_x64-setup.exe' },
      ],
      sidecars: { sha256Sums: `${SHA_A}  MokuDesk_1.5.0_x64-setup.exe\n` },
    },
    {
      tag_name: 'modules/t3-code/v0.3.0',
      draft: false,
      prerelease: false,
      published_at: '2026-12-15T05:13:04Z',
      html_url: 'https://github.com/utxnimda/MokuDesk/releases/tag/modules/t3-code/v0.3.0',
      body: '首个公开版本',
      assets: [
        { name: 't3-code-0.3.0.ndpkg', size: 15111735, browser_download_url: 'https://github.com/utxnimda/MokuDesk/releases/download/modules/t3-code/v0.3.0/t3-code-0.3.0.ndpkg' },
      ],
      sidecars: {
        manifest: { id: 't3-code', label: 'T3 Code', version: '0.3.0', hostApi: 2, webApp: true, dataSchema: 1, target: 'windows-x64' },
        sha256Sums: `${SHA_C}  t3-code-0.3.0.ndpkg\n`,
      },
    },
    {
      tag_name: 'modules/t3-code/v0.4.0-beta.1',
      draft: false,
      prerelease: true,
      published_at: '2026-12-16T05:13:04Z',
      html_url: 'https://github.com/utxnimda/MokuDesk/releases/tag/modules/t3-code/v0.4.0-beta.1',
      body: '测试版',
      assets: [
        { name: 't3-code-0.4.0-beta.1.ndpkg', size: 15111800, browser_download_url: 'https://github.com/utxnimda/MokuDesk/releases/download/modules/t3-code/v0.4.0-beta.1/t3-code-0.4.0-beta.1.ndpkg' },
      ],
      sidecars: {
        manifest: { id: 't3-code', label: 'T3 Code', version: '0.4.0-beta.1', hostApi: 2, webApp: true, dataSchema: 1, target: 'windows-x64' },
        sha256Sums: `${SHA_D}  t3-code-0.4.0-beta.1.ndpkg\n`,
      },
    },
    {
      tag_name: 'modules/private-secret/v1.0.0',
      draft: false,
      prerelease: false,
      published_at: '2026-12-15T06:00:00Z',
      assets: [
        { name: 'private-secret-1.0.0.ndpkg', size: 1000, browser_download_url: 'https://github.com/utxnimda/MokuDesk/releases/download/modules/private-secret/v1.0.0/private-secret-1.0.0.ndpkg' },
      ],
      sidecars: { sha256Sums: `${SHA_D}  private-secret-1.0.0.ndpkg\n` },
    },
  ];

  const catalog = buildCatalogFromReleases({
    repo: 'utxnimda/MokuDesk',
    releases,
    publicModules: ['t3-code'],
    generatedAt: 1797312000,
  });

  assert.equal(catalog.schemaVersion, 1);
  assert.equal(catalog.app.latest, '1.6.0');
  assert.equal(catalog.app.assets.length, 2);
  assert.equal(catalog.modules.length, 1);
  assert.equal(catalog.modules[0].id, 't3-code');
  assert.deepEqual(
    catalog.modules[0].versions.map((v) => [v.version, v.channel]),
    [
      ['0.4.0-beta.1', 'beta'],
      ['0.3.0', 'stable'],
    ],
  );
  const html = renderCatalogLandingHtml(catalog, 'utxnimda/MokuDesk');
  assert.ok(html.includes('t3-code') && html.includes('v1.6.0'));
});

test('validateCatalog rejects insecure download URLs and invalid sha256 digests', () => {
  assert.throws(() =>
    validateCatalog({
      schemaVersion: 1,
      catalogId: 'bad',
      title: 'Bad',
      generatedAt: 1,
      modules: [
        {
          id: 'demo',
          label: 'Demo',
          versions: [
            {
              version: '1.0.0',
              channel: 'stable',
              publishedAt: 1,
              hostApi: 1,
              dataSchema: 1,
              target: 'windows-x64',
              fileName: 'demo-1.0.0.ndpkg',
              downloadUrl: 'http://evil.example/demo-1.0.0.ndpkg',
              bytes: 100,
              sha256: SHA_A,
            },
          ],
        },
      ],
    }),
  );

  assert.throws(() =>
    validateCatalog({
      schemaVersion: 1,
      catalogId: 'bad-sha',
      title: 'Bad',
      generatedAt: 1,
      modules: [
        {
          id: 'demo',
          label: 'Demo',
          versions: [
            {
              version: '1.0.0',
              channel: 'stable',
              publishedAt: 1,
              hostApi: 1,
              dataSchema: 1,
              target: 'windows-x64',
              fileName: 'demo-1.0.0.ndpkg',
              downloadUrl: 'https://example.com/demo-1.0.0.ndpkg',
              bytes: 100,
              sha256: 'not-a-sha',
            },
          ],
        },
      ],
    }),
  );
});
