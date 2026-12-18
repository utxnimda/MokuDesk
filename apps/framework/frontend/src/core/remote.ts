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

/** Allocate deterministic non-colliding loopback & Tailscale HTTPS ports for a webapp-proxy module. */
export function allocateWebAppPorts(
  mainPort: number,
  existing: Record<string, WebAppPortMapping>,
): WebAppPortMapping {
  const usedLocal = new Set<number>([mainPort]);
  const usedPublic = new Set<number>([443]);
  for (const mapping of Object.values(existing)) {
    usedLocal.add(mapping.localPort);
    usedPublic.add(mapping.publicPort);
  }
  let localPort = mainPort + 1;
  while (usedLocal.has(localPort) && localPort < 65535) localPort++;
  let publicPort = 8443;
  while (usedPublic.has(publicPort) && publicPort < 65535) publicPort++;
  return { localPort, publicPort };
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
