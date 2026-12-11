import type { SurfaceEffects, UIStyle } from '../../../module-sdk/src/index';
export function surfaceEffects(_style: UIStyle, frostedGlass = false): SurfaceEffects {
  if (frostedGlass) {
    return {
      material: 'glass',
      transparency: 66,
      motion: 'subtle',
      transparentBackground: true,
    };
  }
  return {
    material: 'solid',
    transparency: 78,
    motion: 'off',
    transparentBackground: false,
  };
}
