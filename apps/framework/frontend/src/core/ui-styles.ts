import type { Theme, UIStyle } from './host';

export interface UIStylePreset {
  id: UIStyle;
  label: string;
  caption: string;
  description: string;
  theme: Theme;
}

export const UI_STYLE_PRESETS: readonly UIStylePreset[] = [
  { id: 'lumen', label: '虚幻炫光', caption: 'UE5 LUMEN', description: '实时光场着色器、晶透毛玻璃、全息棱镜与星月 阿沐 3D 陪伴动画', theme: 'ocean' },
];

export function uiStylePreset(style: UIStyle): UIStylePreset {
  return UI_STYLE_PRESETS.find((preset) => preset.id === style) ?? UI_STYLE_PRESETS[0];
}
