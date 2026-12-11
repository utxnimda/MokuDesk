import type { Appearance, SurfaceEffects, UIStyle } from './index';

export type HostBackdropMode = 'opaque' | 'transparent';

export interface HostAppearanceSnapshot {
  readonly theme: Appearance;
  readonly uiStyle: UIStyle;
  readonly frosted: boolean;
  readonly stageVisual: string;
  readonly backdrop: HostBackdropMode;
  readonly surfaceEffects: SurfaceEffects;
}

export interface HostAppearanceClient {
  getSnapshot(): HostAppearanceSnapshot;
  setBackdrop(mode: HostBackdropMode): Promise<void>;
  onChange(listener: (snapshot: HostAppearanceSnapshot) => void): () => void;
}

export type AppearanceOperation = {
  action: 'set-backdrop';
  params: { mode: HostBackdropMode };
};

export function isHostBackdropMode(value: unknown): value is HostBackdropMode {
  return value === 'opaque' || value === 'transparent';
}

export function parseAppearanceOperation(action: unknown, params: unknown): AppearanceOperation {
  if (action !== 'set-backdrop') {
    throw new Error('不支持的外观协商操作。');
  }
  if (typeof params !== 'object' || params === null || Array.isArray(params)) {
    throw new Error('外观协商参数无效。');
  }
  const mode = (params as { mode?: unknown }).mode;
  if (!isHostBackdropMode(mode)) {
    throw new Error('backdrop 仅支持 opaque 或 transparent。');
  }
  return { action: 'set-backdrop', params: { mode } };
}
