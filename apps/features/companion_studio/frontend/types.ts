export type ActionId = 'idle' | 'walk' | 'wave' | 'sleep' | 'thinking';
export type MatteMode = 'auto' | 'green' | 'teal' | 'purple' | 'white' | 'none';
export type EngineKind = 'shared_sprite' | 'free_image' | 'free_video' | 'local_video' | 'local_sprite' | 'rematte';

export interface ActionPreset {
  label: string;
  short: string;
  defaultHint: string;
  defaultLoop: 'cycle' | 'pingpong';
}

export interface FreeModelChoice {
  id: string;
  kind: 'image' | 'video';
  label: string;
}

export interface FreeProviderConfig {
  id: string;
  label: string;
  baseUrl: string;
  model: string;
  models: FreeModelChoice[];
  help: string;
  hasKey: boolean;
}

export interface FreeProvidersState {
  activePreset: string;
  configs: Record<string, FreeProviderConfig>;
}

export interface SharedAiSummary {
  provider: string;
  baseUrl: string;
  model: string;
  configured: boolean;
  error?: string;
}

export interface ActionMeta {
  actionId: ActionId;
  ready: boolean;
  hasRawSource: boolean;
  sourceKind: 'sprite' | 'video';
  engine: string;
  prompt: string;
  cols: number;
  rows: number;
  matte: {
    mode: MatteMode;
    tolerance: number;
    feather: number;
    despill: boolean;
    removeEnclosed: boolean;
  };
  canvasSize: number;
  desktopSize?: number;
  masterBytes?: number;
  masterPath?: string;
  sourceWidth?: number;
  sourceHeight?: number;
  subjectWidth?: number;
  subjectHeight?: number;
  sourceFrames: number;
  frameCount: number;
  fps: number;
  durationMs: number;
  loopMode: 'cycle' | 'pingpong';
  fileSize: number;
  updatedAt: number;
}

export interface StudioProject {
  id: string;
  petId: string;
  label: string;
  description: string;
  primaryAction: ActionId | null;
  characterPreviewUrl: string;
  characterPreviewError?: string;
  hasCharacter: boolean;
  actions: Partial<Record<ActionId, ActionMeta>>;
  createdAt: number;
  updatedAt: number;
}

export interface StudioBootstrap {
  sharedAi: SharedAiSummary;
  freeProviders: FreeProvidersState;
  ffmpegAvailable: boolean;
  actionPresets: Record<ActionId, ActionPreset>;
  matteModes: MatteMode[];
  projects: StudioProject[];
}

export interface ActionPreview {
  actionId: ActionId;
  previewUrl: string;
  previewBytes?: number;
  previewRevision?: string;
  stillUrl: string;
  frameThumbs: string[];
}

export interface ActionPreviewPayload extends ActionPreview {
  projectId: string;
}

export interface JobResult extends ActionPreview {
  project: StudioProject;
  meta: ActionMeta;
}

export interface JobView {
  jobId: string;
  projectId: string;
  actionId: ActionId;
  engine: EngineKind;
  status: 'running' | 'completed' | 'failed' | 'cancelled';
  step: string;
  progress: number;
  error: string;
  elapsedMs: number;
  result?: JobResult | null;
}
