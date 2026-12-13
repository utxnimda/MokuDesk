import { describe, expect, it } from 'vitest';
import { placeBubble, tailX, type BubbleSide } from '../../apps/framework/frontend/src/companions/bubble-position';

const sides: BubbleSide[] = ['left', 'center', 'right'];

describe('头像气泡方位', () => {
  it('picks any fitting side for a fresh notice and avoids the previous one when possible', () => {
    const pick = (previous?: BubbleSide) =>
      [0, 0.5, 0.999].map(n => placeBubble(320, 282, 282, undefined, previous, () => n));
    expect(pick()).toEqual(sides);
    for (const side of sides) expect(pick(side)).not.toContain(side);
    expect(placeBubble(320, 282, 162, undefined, 'left')).toBe('center');
    expect(placeBubble(320, 282, 162, undefined, 'center')).toBe('left');
  });

  it('keeps a preview or editor stable and moves it inward only if clipped', () => {
    for (const side of sides) {
      expect(placeBubble(320, 282, 282, side, side, () => { throw Error('unexpected reroll'); })).toBe(side);
    }
    expect(placeBubble(320, 100, 282, 'left')).toBe('right');
    expect(placeBubble(320, 282, 100, 'right')).toBe('left');
    expect(placeBubble(276, 142, 142, undefined, 'center')).toBe('center');
    expect(placeBubble(320, 15, 282, 'center')).toBe('right');
  });

  it('anchors every tail above the avatar and leaves room for the silhouette at both sizes', () => {
    for (const width of [276, 320]) {
      const leftEdges = sides.map(side => 288 - width * tailX[side] / 300);
      expect(leftEdges[0]).toBeGreaterThan(6);
      expect(leftEdges[2] + width).toBeLessThan(570);
      expect(leftEdges[0] + width / 2).toBeLessThan(200);
      expect(leftEdges[1] + width / 2).toBe(288);
      expect(leftEdges[2] + width / 2).toBeGreaterThan(376);
    }
  });
});
