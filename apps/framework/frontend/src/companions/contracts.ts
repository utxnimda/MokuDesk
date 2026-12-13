import type { PetSettings } from '../core/personalization';

/** The composition root supplies assets; the framework has no character imports. */
export interface CompanionModel {
  readonly id: string;
  readonly label: string;
  readonly description: string;
  readonly custom?: boolean;
  /** Compensate for soft line work when displaying a downsampled image. */
  readonly enhanceLines?: boolean;
  readonly assets: Readonly<{
    idle: string;
    still: string;
    walk?: string;
    wave?: string;
    sleep?: string;
    thinking?: string;
    eat?: string;
  }>;
  readonly actionDurationsMs?: Readonly<Partial<Record<CompanionTransientAction, number>>>;
  readonly actionMediaTypes?: Readonly<Partial<Record<CompanionTransientAction, 'image' | 'video'>>>;
  /** Images encoded for infinite looping. One-shot interactions still use actionDurationsMs. */
  readonly loopingImages?: readonly CompanionTransientAction[];
  readonly actionLabels?: Readonly<Partial<Record<CompanionAction, string>>>;
  /** Recorded timing for constant-rate video assets that support indexed portrait reads. */
  readonly videoFrames?: Readonly<Partial<Record<CompanionTransientAction, { count: number; fps: number }>>>;
  readonly primaryAction?: CompanionTransientAction;
}

export type CompanionAction = 'idle' | 'walk' | 'wave' | 'sleep' | 'thinking' | 'eat';
export type CompanionExtraAction = Exclude<CompanionAction, 'idle'>;
export type CompanionTransientAction = Exclude<CompanionExtraAction, 'sleep'>;
export interface CompanionMenuRequest { x: number; y: number; canAnimate: boolean }
const EXTRA_ACTIONS: readonly CompanionExtraAction[] = ['walk', 'wave', 'sleep', 'thinking', 'eat'];

export function companionActionDuration(model: CompanionModel, action: CompanionTransientAction): number | undefined {
  const duration = model.actionDurationsMs?.[action] ?? ({ wave: 1800, walk: 3984, thinking: undefined, eat: undefined } as const)[action];
  return typeof duration === 'number' && Number.isFinite(duration) && duration > 0 && duration <= 2_147_483_647 ? duration : undefined;
}

export function companionPrimaryAction(model: CompanionModel): CompanionTransientAction | undefined {
  const action = model.primaryAction ?? 'wave';
  return companionExtraActions(model).includes(action) ? action : undefined;
}

export function companionActionMedia(model: CompanionModel, action: CompanionTransientAction): 'image' | 'video' {
  return model.actionMediaTypes?.[action] ?? 'image';
}

export function companionSelectedAction(model: CompanionModel, mode: CompanionAction = 'idle'): CompanionAction {
  return mode === 'idle' || companionExtraActions(model).includes(mode) ? mode : 'idle';
}

/** An extra action needs its own asset, rather than an alias of another pose. */
export function companionExtraActions(model: CompanionModel): CompanionExtraAction[] {
  const sources = Object.values(model.assets);
  return EXTRA_ACTIONS.filter((action) => {
    const source = model.assets[action];
    return typeof source === 'string' && source.trim().length > 0 && sources.filter((value) => value === source).length === 1
      && (action === 'sleep' || companionActionDuration(model, action) !== undefined);
  });
}

/** Pause always wins over an action; an unavailable action resumes the real idle. */
export function companionFrame(model: CompanionModel, requested: CompanionAction, animate: boolean): { action: CompanionAction | 'still'; source: string } {
  if (!animate) return { action: 'still', source: model.assets.still };
  if (requested !== 'idle' && companionExtraActions(model).includes(requested)) return { action: requested, source: model.assets[requested]! };
  return { action: 'idle', source: model.assets.idle };
}

export interface CompanionCatalog {
  readonly defaultId: string | null;
  readonly models: readonly CompanionModel[];
}

export function mergeCompanionCatalog(
  builtin: CompanionCatalog | undefined,
  customModels: readonly CompanionModel[],
): CompanionCatalog {
  const base = builtin?.models ?? [];
  const seen = new Set(base.map((m) => m.id));
  const extras = customModels.filter((m) => m && typeof m.id === 'string' && !seen.has(m.id));
  const models = [...base, ...extras];
  return {
    defaultId: builtin?.defaultId ?? models[0]?.id ?? null,
    models,
  };
}

export interface CompanionPoint { x: number; y: number }
export interface CompanionBox { width: number; height: number }

export function findCompanion(catalog: CompanionCatalog | undefined, id: string | null): CompanionModel | undefined {
  return catalog?.models.find((model) => model.id === (id ?? catalog.defaultId));
}

export function canDisplayCompanion(catalog: CompanionCatalog | undefined, settings: PetSettings, mode: PetSettings['mode']): boolean {
  return settings.enabled && settings.mode === mode && Boolean(findCompanion(catalog, settings.modelId));
}

export function companionSize(size: number): number {
  return Number.isFinite(size) ? Math.min(256, Math.max(96, Math.round(size))) : 160;
}

export function companionOpacity(opacity: number): number {
  return Number.isFinite(opacity) ? Math.min(100, Math.max(25, Math.round(opacity))) : 100;
}

export function companionBox(size: number): CompanionBox {
  const pixels = companionSize(size);
  return { width: Math.max(240, pixels + 80), height: pixels + 100 };
}

/** A small viewport may leave no margin; never put the control outside it. */
export function clampCompanionPosition(point: CompanionPoint, viewport: CompanionBox, box: CompanionBox): CompanionPoint {
  const maxX = Math.max(0, viewport.width - box.width);
  const maxY = Math.max(0, viewport.height - box.height);
  return {
    x: Math.min(maxX, Math.max(0, Number.isFinite(point.x) ? point.x : maxX)),
    y: Math.min(maxY, Math.max(0, Number.isFinite(point.y) ? point.y : maxY)),
  };
}
