export const STAGE_VISUAL_IDS = [
  'orbit',
  'mobius',
  'aurora-wave',
  'nebula-vortex',
  'cyber-cube',
] as const;

export type StageVisual = typeof STAGE_VISUAL_IDS[number];

export interface StageVisualPreset {
  readonly id: StageVisual;
  readonly label: string;
  readonly code: string;
  readonly description: string;
}

export const STAGE_VISUAL_PRESETS: readonly StageVisualPreset[] = Object.freeze([
  Object.freeze({
    id: 'orbit',
    label: '星轨星盘',
    code: 'ASTROLABE',
    description: '多轴 3D 旋转星轨环与流光卫星拖尾',
  }),
  Object.freeze({
    id: 'mobius',
    label: '莫比乌斯结',
    code: 'TORUS KNOT',
    description: '三维流光拓扑丝带结与沿轨脉冲光点',
  }),
  Object.freeze({
    id: 'aurora-wave',
    label: '极光音律',
    code: 'HARMONIC WAVE',
    description: '多层流体极光丝带与柔和星尘波峰',
  }),
  Object.freeze({
    id: 'nebula-vortex',
    label: '星云漩涡',
    code: 'SPIRAL NEBULA',
    description: '三维斜视角螺旋星系与星河光尘旋臂',
  }),
  Object.freeze({
    id: 'cyber-cube',
    label: '四维超立方',
    code: '4D TESSERACT',
    description: '四维超立方体双平面旋转透视投影',
  }),
]);

export function stageVisualPreset(id: string | null | undefined): StageVisualPreset {
  return STAGE_VISUAL_PRESETS.find((preset) => preset.id === id) ?? STAGE_VISUAL_PRESETS[0];
}
