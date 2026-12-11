import frameworkDefaults from '../../../../../config/framework/defaults.json';

export type PetActionMode = 'idle' | 'walk' | 'wave' | 'sleep' | 'thinking' | 'eat';
export type PetPreferenceChange =
  | { type: 'mode'; value: PetSettings['mode'] }
  | { type: 'size'; value: number }
  | { type: 'opacity'; value: number }
  | { type: 'always-on-top'; value: boolean }
  | { type: 'animated'; value: boolean }
  | { type: 'action-mode'; value: PetActionMode };

export interface CompanionStageConfig {
  modelId?: string;
  desktopEnabled?: boolean;
  stageEnabled?: boolean;
  stageAction?: PetActionMode;
  opacity?: number;
}

export interface PetSettings {
  enabled: boolean;
  mode: 'desktop' | 'in-app';
  modelId: string | null;
  size: number;
  opacity: number;
  alwaysOnTop: boolean;
  animated: boolean;
  actionMode: PetActionMode;
  stageEnabled: boolean;
  stageAction: PetActionMode;
}

export interface Personalization {
  pet: PetSettings;
}

export const DEFAULT_PERSONALIZATION: Readonly<Personalization> = Object.freeze({
  pet: Object.freeze({ ...frameworkDefaults.personalization.pet }),
} as Personalization);

export function clonePersonalization(value: Readonly<Personalization> = DEFAULT_PERSONALIZATION): Personalization {
  return {
    pet: {
      ...DEFAULT_PERSONALIZATION.pet,
      ...value.pet,
    },
  };
}
