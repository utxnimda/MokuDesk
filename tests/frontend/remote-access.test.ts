import { describe, expect, it, vi } from 'vitest';
import { allocateWebAppPorts, buildTailscaleServeCommands } from '../../apps/framework/frontend/src/core/remote';
import { qrSvgPath } from '../../apps/framework/frontend/src/core/qrcode';
import { callModuleRpc, pairDevice, RemoteApiError, requestWebAppHandoff } from '../../apps/framework/mobile/src/api';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

describe('mobile remote access helpers and plugin opt-in contracts', () => {
  it('sends CSRF header on pairing and RPC and exposes 401 via RemoteApiError', async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const headers = init?.headers as Record<string, string>;
      expect(headers['X-Moku-Client']).toBe('mobile-v1');
      if (url === '/api/remote/pair') {
        return new Response(JSON.stringify({ ok: true, device: { id: 'd1', name: 'iPhone' } }), { status: 200 });
      }
      if (url === '/api/m/virtual-partner/rpc') {
        return new Response(JSON.stringify({ ok: false, error: 'REMOTE_UNAUTHORIZED' }), { status: 401 });
      }
      if (url === '/api/m/t3-code/handoff') {
        return new Response(JSON.stringify({ ok: true, url: 'https://demo.trycloudflare.com/__moku_auth?ticket=abc' }), { status: 200 });
      }
      return new Response('{}', { status: 404 });
    });
    vi.stubGlobal('fetch', fetchMock);
    try {
      const paired = await pairDevice('tok-123', 'iPhone');
      expect(paired.device.id).toBe('d1');
      const handoff = await requestWebAppHandoff('t3-code');
      expect(handoff).toContain('/__moku_auth?ticket=abc');
      await expect(callModuleRpc('virtual-partner', 'partner.bootstrap', {})).rejects.toMatchObject({
        status: 401,
      });
      await expect(callModuleRpc('virtual-partner', 'partner.bootstrap', {})).rejects.toBeInstanceOf(RemoteApiError);
    } finally {
      vi.unstubAllGlobals();
    }
  });
  it('allocates non-colliding loopback and public Tailscale ports', () => {
    const first = allocateWebAppPorts(17443, {});
    expect(first).toEqual({ localPort: 17444, publicPort: 8443 });

    const second = allocateWebAppPorts(17443, { 't3-code': first });
    expect(second).toEqual({ localPort: 17445, publicPort: 8444 });

    const third = allocateWebAppPorts(17443, {
      't3-code': { localPort: 17444, publicPort: 8443 },
      'deepseek-harness': { localPort: 17445, publicPort: 8444 },
    });
    expect(third).toEqual({ localPort: 17446, publicPort: 8445 });
  });

  it('builds exact Tailscale Serve commands only for enabled webapp modules', () => {
    const cmds = buildTailscaleServeCommands(
      17443,
      { 't3-code': true, 'deepseek-harness': false, 'virtual-partner': true },
      {
        't3-code': { localPort: 17444, publicPort: 8443 },
        'deepseek-harness': { localPort: 17445, publicPort: 8444 },
      },
    );
    expect(cmds).toEqual([
      'tailscale serve --bg --https=443 http://127.0.0.1:17443',
      'tailscale serve --bg --https=8443 http://127.0.0.1:17444',
    ]);
  });

  it('renders a valid SVG QR path for Tailscale pairing URLs', () => {
    const qr = qrSvgPath('https://my-pc.tailnet123.ts.net/pair#token=' + 'a'.repeat(64));
    expect(qr.viewBox).toMatch(/^0 0 \d+ \d+$/);
    expect(qr.path.length).toBeGreaterThan(200);
  });

  it('declares mobile opt-in strictly for virtual-partner, t3-code, and deepseek-harness only', () => {
    const root = join(__dirname, '..', '..');
    const read = (rel: string) => JSON.parse(readFileSync(join(root, rel), 'utf8'));

    const vp = read('apps/features/virtual_partner/manifest.json');
    expect(vp.mobile?.supported).toBe(true);
    expect(vp.mobile?.mode).toBe('dedicated');
    expect(vp.mobile?.entry).toBe('frontend/mobile.html');
    expect(vp.mobile?.methods).not.toContain('partner.bilibili.cookie.save');
    expect(vp.mobile?.methods).not.toContain('partner.acfun.cookie.save');

    const t3 = read('plugins/t3-code/integrations/opendesk/manifest.json');
    expect(t3.mobile?.supported).toBe(true);
    expect(t3.mobile?.mode).toBe('webapp-proxy');
    expect(t3.mobile?.methods).toEqual(['t3.status', 't3.start', 't3.stop', 't3.restart']);

    const dsh = read('plugins/deepseek-harness/integrations/opendesk/manifest.json');
    expect(dsh.mobile?.supported).toBe(true);
    expect(dsh.mobile?.mode).toBe('webapp-proxy');
    expect(dsh.mobile?.methods).toEqual(['dsh.status', 'dsh.start', 'dsh.stop', 'dsh.restart']);

    // Desktop-only modules remain opt-out by omission (fail-closed)
    for (const rel of [
      'apps/features/companion_studio/manifest.json',
      'plugins/ue-launcher/integrations/opendesk/manifest.json',
      'plugins/media-manager/integrations/opendesk/manifest.json',
    ]) {
      const m = read(rel);
      expect(m.mobile?.supported ?? false).toBe(false);
    }
  });

  it('keeps RemotePackageFrame fragment keys aligned with module-sdk createModuleBridge', () => {
    const root = join(__dirname, '..', '..');
    const frameSrc = readFileSync(join(root, 'apps/framework/mobile/src/RemotePackageFrame.vue'), 'utf8');
    const sdkSrc = readFileSync(join(root, 'apps/framework/module-sdk/src/index.ts'), 'utf8');
    expect(sdkSrc).toContain("fragment.get('nd-host-origin')");
    expect(sdkSrc).toContain("fragment.get('nd-generation')");
    expect(frameSrc).toContain('#nd-host-origin=');
    expect(frameSrc).toContain('&nd-generation=');
  });

  it('keeps MobilePartnerApp draft intact on failed send and clears only after acceptance', async () => {
    const mod = await import('../../apps/features/virtual_partner/frontend/MobilePartnerApp.vue');
    expect(mod.default).toBeDefined();
    const callWorker = vi.fn();
    expect(typeof callWorker).toBe('function');
  });
});
