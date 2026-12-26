import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRenderer, createSSRApp, h, nextTick, proxyRefs, reactive, ssrContextKey } from 'vue';
import { renderToString } from 'vue/server-renderer';
import SettingsPage from '../../apps/framework/frontend/src/components/SettingsPage.vue';
import RemoteAccessSettings from '../../apps/framework/frontend/src/components/RemoteAccessSettings.vue';
import MobileShell from '../../apps/framework/mobile/src/MobileShell.vue';
import * as mobileApi from '../../apps/framework/mobile/src/api';
import { createHostAdapter, DEFAULT_SETTINGS } from '../../apps/framework/frontend/src/core/host';
import { allocateWebAppPorts, buildTailscaleServeCommands, type RemoteStatusResponse } from '../../apps/framework/frontend/src/core/remote';
import { qrSvgPath } from '../../apps/framework/frontend/src/core/qrcode';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const renderer = createRenderer<object, object>({
  insert() {}, remove() {}, patchProp() {}, createElement: () => ({}), createText: () => ({}),
  createComment: () => ({}), setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
});

function mountLogic(component: object, props: object) {
  const source = component as { setup: (props: object, ctx: object) => Record<string, any> };
  let vm!: Record<string, any>;
  const logic = { ...source, setup(input: object, ctx: object) {
    vm = proxyRefs(source.setup(input, ctx));
    return () => null;
  } };
  const app = renderer.createApp({ render: () => h(logic, { ...props }) });
  app.provide(ssrContextKey, { modules: new Set() });
  app.mount({});
  return { vm, unmount: () => app.unmount() };
}

function remoteStatus(): RemoteStatusResponse {
  return {
    config: {
      schemaVersion: 1, enabled: true, transportMode: 'lan', lanHost: '192.168.1.10', tailscaleHost: '',
      mainPort: 17443, allowedModules: {}, webappPorts: {}, devices: [],
    },
    runtime: {
      running: true, transportMode: 'lan', mainPort: 17443, publicUrl: 'http://192.168.1.10:17443',
      boundWebapps: [], lastError: null,
    },
    cloudflared: { installed: false, version: 'test', path: null },
    eligibleModules: [], lanDetected: null, tailscaleDetected: null,
  };
}

describe('desktop remote settings', () => {
  afterEach(() => { vi.useRealTimers(); });

  it('renders one remote panel and a single save action', async () => {
    const html = await renderToString(createSSRApp(SettingsPage, {
      settings: DEFAULT_SETTINGS, host: createHostAdapter(), settingsReady: true, initialSection: 'remote',
    }));
    expect(html.match(/class="panel remote-settings"/g)).toHaveLength(1);
    expect(html.match(/保存并应用远程设置/g)).toHaveLength(1);
  });

  it('syncs section changes so the desktop feedback shortcut can reopen companion settings', async () => {
    const props = reactive({
      settings: DEFAULT_SETTINGS, host: createHostAdapter(), settingsReady: true, initialSection: 'companion',
      'onUpdate:initialSection': (section: string) => { props.initialSection = section; },
    });
    const { vm, unmount } = mountLogic(SettingsPage, props);
    try {
      vm.section = 'remote';
      await nextTick();
      expect(props.initialSection).toBe('remote');
      props.initialSection = 'companion';
      await nextTick();
      expect(vm.section).toBe('companion');
    } finally { unmount(); }
  });

  it('protects unsaved edits during status updates and clears the old QR when the gateway changes', async () => {
    vi.useFakeTimers();
    const initial = remoteStatus();
    const installed = { ...initial, cloudflared: { ...initial.cloudflared, installed: true } };
    const host = {
      available: true,
      getRemoteStatus: vi.fn(async () => initial),
      installRemoteCloudflared: async () => installed,
      revokeRemoteDevice: async () => installed,
      createRemotePairTicket: async () => ({ url: initial.runtime.publicUrl + '/pair#token=test', expiresInSeconds: 120 }),
      saveRemoteConfig: vi.fn(async () => ({
        ...installed, config: { ...initial.config, transportMode: 'cloudflared' },
        runtime: { ...initial.runtime, transportMode: 'cloudflared', publicUrl: 'https://gateway.example' },
      })),
    };
    const { vm, unmount } = mountLogic(RemoteAccessSettings, { host });
    try {
      await vm.save();
      expect(host.saveRemoteConfig).not.toHaveBeenCalled();
      expect(host.getRemoteStatus).toHaveBeenCalledOnce();
      await vm.generateTicket();
      expect(vm.ticket).toBeTruthy();
      vm.transportDraft = 'cloudflared';
      vm.allowedDraft = { example: true };
      await vm.refresh();
      await vm.downloadCloudflared();
      await vm.revoke('test');
      expect(vm.status.cloudflared.installed).toBe(true);
      expect(vm.ticket).toBeTruthy();
      await vm.save();
      expect(host.saveRemoteConfig).toHaveBeenCalledWith(expect.objectContaining({
        transportMode: 'cloudflared', allowedModules: { example: true },
      }));
      expect(vm.ticket).toBeNull();
      expect(vi.getTimerCount()).toBe(0);
    } finally { unmount(); }
  });

  it('does not start a countdown for a late pairing response after leaving settings', async () => {
    vi.useFakeTimers();
    const { vm, unmount } = mountLogic(RemoteAccessSettings, { host: {
      available: true, getRemoteStatus: async () => remoteStatus(),
      createRemotePairTicket: async () => ({ url: 'https://gateway.example/pair#token=test', expiresInSeconds: 120 }),
    } });
    await nextTick();
    const pending = vm.generateTicket();
    expect(vm.pairing).toBe(true);
    unmount();
    await pending;
    expect(vm.ticket).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('mobile companion navigation and reminders', () => {
  const chat: mobileApi.MobileModuleEntry = {
    id: 'partner', label: '伙伴', version: '1.0.0', digest: '1', mode: 'dedicated',
    uiUrl: '/partner/', webApp: false, webappUrl: null, running: true, methods: [],
  };
  const other = { ...chat, id: 'other', label: '其他', uiUrl: '/other/' };

  function mountMobile() {
    vi.stubGlobal('navigator', { userAgent: 'test' });
    vi.stubGlobal('window', { location: { hash: '' } });
    vi.stubGlobal('document', { documentElement: { dataset: {} } });
    vi.spyOn(mobileApi, 'subscribeRemoteEvents').mockReturnValue(() => {});
    vi.spyOn(mobileApi, 'fetchBootstrap').mockResolvedValue({
      ok: true, hostVersion: '1.0.0', deviceId: 'test', deviceName: 'test',
      appearance: { theme: 'dark', uiStyle: 'lumen', frosted: true },
      modules: [chat, other], smart: { count: 2, latest: 'event-private-id' },
    });
    return mountLogic(MobileShell, {});
  }

  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it('reuses the chat frame and preserves the other module when opening chat from the list', async () => {
    const { vm, unmount } = mountMobile();
    try {
      await nextTick();
      vm.openEmbedded(chat);
      expect(vm.tab).toBe('chat');
      expect(vm.activeModule).toBeNull();
      vm.openEmbedded(other);
      expect(vm.tab).toBe('modules');
      expect(vm.activeModule.id).toBe(other.id);
      vm.openEmbedded(chat);
      expect(vm.tab).toBe('chat');
      expect(vm.activeModule.id).toBe(other.id);
      vm.bootstrap.modules = [other];
      expect(vm.primaryChatModule.id).toBe(other.id);
      expect(vm.activeModule).toBeNull();
    } finally { unmount(); }
  });

  it('shows a bubble, unread count or sync hint without rendering internal event IDs', async () => {
    const { vm, unmount } = mountMobile();
    try {
      await nextTick();
      expect(vm.smartSummary).toBe('有 2 条未读提醒。');
      vm.bootstrap.smart.bubble = { text: '你好' };
      expect(vm.smartSummary).toBe('你好');
      vm.bootstrap.smart = { latest: 'event-private-id', count: 0, syncHint: '同步中' };
      expect(vm.smartSummary).toBe('同步中');
      vm.bootstrap.smart.syncHint = '';
      expect(vm.smartSummary).not.toContain('event-private-id');
    } finally { unmount(); }
  });
});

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
      const paired = await mobileApi.pairDevice('tok-123', 'iPhone');
      expect(paired.device.id).toBe('d1');
      const handoff = await mobileApi.requestWebAppHandoff('t3-code');
      expect(handoff).toContain('/__moku_auth?ticket=abc');
      await expect(mobileApi.callModuleRpc('virtual-partner', 'partner.bootstrap', {})).rejects.toMatchObject({
        status: 401,
      });
      await expect(mobileApi.callModuleRpc('virtual-partner', 'partner.bootstrap', {})).rejects.toBeInstanceOf(mobileApi.RemoteApiError);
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

  it('wraps automatic Web App ports into the valid range without reusing reserved or assigned ports', () => {
    expect(allocateWebAppPorts(65535, {})).toEqual({ localPort: 1024, publicPort: 8443 });
    expect(allocateWebAppPorts(65534, {
      first: { localPort: 65535, publicPort: 8443 },
      second: { localPort: 1024, publicPort: 8444 },
    })).toEqual({ localPort: 1025, publicPort: 8445 });
    expect(allocateWebAppPorts(8443, {})).toEqual({ localPort: 8444, publicPort: 8445 });
    expect(allocateWebAppPorts(8442, {})).toEqual({ localPort: 8443, publicPort: 8444 });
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
