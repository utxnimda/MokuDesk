import type { SurfaceEffects, UIStyle } from '../../../module-sdk/src/index';
export function surfaceEffects(_style: UIStyle): SurfaceEffects {
  return {
    material: 'solid',
    transparency: 78,
    motion: 'off',
    transparentBackground: false,
  };
}
