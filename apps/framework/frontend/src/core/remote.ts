/** Shared types and Tailscale Serve command helpers for opt-in mobile remote access. */

export type MobileModuleMode = 'dedicated' | 'responsive' | 'webapp-proxy';
export type RemoteTransportMode = 'cloudflared' | 'lan' | 'tailscale';

export interface WebAppPortMapping {
  localPort: number;
  publicPort: number;
}

export interface RemoteDevice {
  id: string;
  name: string;
  createdAt: number;
  lastSeenAt: number;
  revoked: boolean;
}

export interface RemoteConfig {
  schemaVersion: number;
  enabled: boolean;
  transportMode: RemoteTransportMode;
  lanHost: string;
  tailscaleHost: string;
  mainPort: number;
  allowedModules: Record<string, boolean>;
  webappPorts: Record<string, WebAppPortMapping>;
  devices: RemoteDevice[];
}

export interface RemoteConfigUpdate {
  enabled: boolean;
  transportMode: RemoteTransportMode;
  lanHost: string;
  tailscaleHost: string;
  mainPort: number;
  allowedModules: Record<string, boolean>;
  webappPorts: Record<string, WebAppPortMapping>;
}

export interface BoundWebAppPort {
  moduleId: string;
  localPort: number;
  publicPort: number;
  publicUrl?: string | null;
}

export interface RemoteRuntimeStatus {
  running: boolean;
  transportMode: RemoteTransportMode;
  mainPort: number | null;
  publicUrl: string | null;
  boundWebapps: BoundWebAppPort[];
  lastError: string | null;
}

export interface CloudflaredInfo {
  installed: boolean;
  version: string;
  path: string | null;
}

export interface MobileModuleSummary {
  id: string;
  label: string;
  version: string;
  digest: string;
  mode: MobileModuleMode;
  entry: string;
  webApp: boolean;
  methods: string[];
  allowed: boolean;
  running: boolean;
}

export interface RemoteStatusResponse {
  config: RemoteConfig;
  runtime: RemoteRuntimeStatus;
  tailscaleDetected: string | null;
  lanDetected: string | null;
  cloudflared: CloudflaredInfo;
  eligibleModules: MobileModuleSummary[];
}

export interface RemotePairingTicket {
  url: string;
  token: string;
  expiresInSeconds: number;
}

function nextAvailablePort(preferred: number, used: Set<number>): number {
  const min = 1024;
  const max = 65535;
  let port = Number.isInteger(preferred) && preferred >= min && preferred <= max ? preferred : min;
  for (let attempt = 0; attempt <= max - min; attempt++) {
    if (!used.has(port)) return port;
    port = port === max ? min : port + 1;
  }
  throw new Error('没有可分配的远程访问端口，请先释放已有端口映射。');
}

/** Allocate deterministic non-colliding loopback & Tailscale HTTPS ports for a webapp-proxy module. */
export function allocateWebAppPorts(
  mainPort: number,
  existing: Record<string, WebAppPortMapping>,
): WebAppPortMapping {
  const used = new Set([mainPort, 443]);
  for (const mapping of Object.values(existing)) {
    used.add(mapping.localPort);
    used.add(mapping.publicPort);
  }
  const localPort = nextAvailablePort(mainPort + 1, used);
  used.add(localPort);
  return { localPort, publicPort: nextAvailablePort(8443, used) };
}

/** Generate exact read-only Tailscale Serve commands matching the user's enabled ports. */
export function buildTailscaleServeCommands(
  mainPort: number,
  allowedModules: Record<string, boolean>,
  webappPorts: Record<string, WebAppPortMapping>,
): string[] {
  const lines = [`tailscale serve --bg --https=443 http://127.0.0.1:${mainPort}`];
  for (const [id, mapping] of Object.entries(webappPorts).sort(([a], [b]) => a.localeCompare(b))) {
    if (!allowedModules[id]) continue;
    lines.push(`tailscale serve --bg --https=${mapping.publicPort} http://127.0.0.1:${mapping.localPort}`);
  }
  return lines;
}
