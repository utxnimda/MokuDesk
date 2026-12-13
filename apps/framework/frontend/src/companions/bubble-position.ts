export type BubbleSide = 'left' | 'center' | 'right';

// In the 300-unit outline the tail ends at 258, 150 or 42. Keep that point
// over the pet's head, regardless of text length, scale or chosen silhouette.
export const tailX = { left: 258, center: 150, right: 42 } as const;
const positions: BubbleSide[] = ['left', 'center', 'right'];

export function placeBubble(
  width: number, spaceLeft: number, spaceRight: number,
  current: BubbleSide | undefined, previous?: BubbleSide, random = Math.random,
): BubbleSide {
  const overflow = (side: BubbleSide) => {
    const toHead = width * tailX[side] / 300;
    return Math.max(0, toHead - spaceLeft) + Math.max(0, width - toHead - spaceRight);
  };
  const available = positions.filter(side => overflow(side) < 0.5);
  if (!available.length) {
    // Even the avatar may be partially off-screen during native dragging.
    return positions.reduce((best, side) => overflow(side) < overflow(best) ? side : best, 'center');
  }
  if (current) return available.includes(current) ? current : available.includes('center') ? 'center' : available[0];
  const fresh = available.length > 1 ? available.filter(side => side !== previous) : available;
  return fresh[Math.floor(random() * fresh.length)];
}

export function horizontalSpace(anchor: number) {
  // Chromium supplies monitor-relative work area bounds in CSS pixels.
  const screen = window.screen as Screen & { availLeft?: number };
  const start = (screen.availLeft ?? 0) - window.screenX;
  const end = start + screen.availWidth;
  const onScreen = start <= anchor && anchor <= end;
  const left = onScreen ? Math.max(0, start) : 0;
  const right = onScreen ? Math.min(window.innerWidth, end) : window.innerWidth;
  return { left: anchor - left - 6, right: right - anchor - 6 };
}
