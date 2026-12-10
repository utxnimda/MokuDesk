import type { Theme, UIStyle } from './host';

export interface UIStylePreset {
  id: UIStyle;
  label: string;
  caption: string;
  description: string;
  theme: Theme;
  hidden?: boolean;
}

export const UI_STYLE_PRESETS: readonly UIStylePreset[] = [
  { id: 'lumen', label: '虚幻炫光', caption: 'UE5 LUMEN', description: '实时光场着色器、晶透毛玻璃、全息棱镜与星月 阿沐 AI 工作动画', theme: 'ocean' },
  { id: 'fractal', label: '分形深潜', caption: 'UE5 FRACTAL', description: '无限下潜 2D/3D 嵌套分形着色器，支持界面实时切换 6 种嵌套函数', theme: 'dark', hidden: true },
];

export function uiStylePreset(style: UIStyle): UIStylePreset {
  return UI_STYLE_PRESETS.find((preset) => preset.id === style) ?? UI_STYLE_PRESETS[0];
}
