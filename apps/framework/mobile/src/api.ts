/** HTTP + SSE client for the MokuDesk localhost/Tailscale remote gateway. */
import type { Appearance } from '../../module-sdk/src/index';

const CSRF_HEADERS = {
  'Content-Type': 'application/json',
  'X-Moku-Client': 'mobile-v1',
};

export interface MobileModuleEntry {
  id: string;
  label: string;
  version: string;
  digest: string;
  mode: 'dedicated' | 'responsive' | 'webapp-proxy';
  webApp: boolean;
  running: boolean;
  methods: string[];
  uiUrl: string | null;
  webappUrl: string | null;
}

export interface MobileSmartPet {
  latest?: string;
  status?: string;
  thinking?: boolean;
  count?: number;
  bubble?: { text?: string; title?: string } | null;
  syncHint?: string;
}

export interface MobileBootstrap {
  ok: true;
  hostVersion: string;
  deviceId: string;
  deviceName: string;
  appearance: {
    theme: Appearance | 'system';
    uiStyle: 'lumen';
    frosted: boolean;
  };
  smart: MobileSmartPet | null;
  modules: MobileModuleEntry[];
}

export class RemoteApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
  }
}

async function parseJson<T>(res: Response): Promise<T> {
  const data = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
  if (!res.ok || data?.ok === false) {
    throw new RemoteApiError(res.status, typeof data?.error === 'string' ? data.error : `HTTP ${res.status}`);
  }
  return data as T;
}

export async function pairDevice(token: string, deviceName: string): Promise<{ device: { id: string; name: string } }> {
  const res = await fetch('/api/remote/pair', {
    method: 'POST',
    credentials: 'same-origin',
    headers: CSRF_HEADERS,
    body: JSON.stringify({ token: token.trim(), deviceName: deviceName.trim() || 'iPhone Safari' }),
  });
  return parseJson(res);
}

export async function logoutDevice(): Promise<void> {
  const res = await fetch('/api/remote/logout', {
    method: 'POST',
    credentials: 'same-origin',
    headers: CSRF_HEADERS,
    body: '{}',
  });
  await parseJson(res);
}

export async function fetchBootstrap(): Promise<MobileBootstrap> {
  const res = await fetch('/api/remote/bootstrap', {
    method: 'GET',
    credentials: 'same-origin',
    cache: 'no-store',
  });
  return parseJson<MobileBootstrap>(res);
}

export async function fetchSmartSnapshot(): Promise<MobileSmartPet | null> {
  const res = await fetch('/api/smart/snapshot', {
    method: 'GET',
    credentials: 'same-origin',
    cache: 'no-store',
  });
  const data = await parseJson<{ ok: true; pet: MobileSmartPet | null }>(res);
  return data.pet;
}

export async function callModuleRpc<T>(
  moduleId: string,
  method: string,
  params: Record<string, unknown> = {},
): Promise<T> {
  const res = await fetch(`/api/m/${encodeURIComponent(moduleId)}/rpc`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: CSRF_HEADERS,
    body: JSON.stringify({ method, params }),
  });
  const data = await parseJson<{ ok: true; result: T }>(res);
  return data.result;
}

export async function requestWebAppHandoff(moduleId: string): Promise<string> {
  const res = await fetch(`/api/m/${encodeURIComponent(moduleId)}/handoff`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: CSRF_HEADERS,
    body: '{}',
  });
  const data = await parseJson<{ ok: true; url: string }>(res);
  return data.url;
}

export function subscribeRemoteEvents(handlers: {
  onRevoked: () => void;
  onCatalog: () => void;
  onSettings: () => void;
  onConnectionChange: (online: boolean) => void;
}): () => void {
  const es = new EventSource('/api/remote/events', { withCredentials: true });
  es.onopen = () => handlers.onConnectionChange(true);
  es.onerror = () => handlers.onConnectionChange(false);
  es.addEventListener('revoked', () => {
    es.close();
    handlers.onRevoked();
  });
  es.addEventListener('catalog', () => handlers.onCatalog());
  es.addEventListener('settings', () => handlers.onSettings());
  return () => es.close();
}
