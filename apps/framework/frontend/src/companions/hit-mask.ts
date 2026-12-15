export interface CompanionHitRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface CompanionHitMask {
  windowWidth: number;
  windowHeight: number;
  cols: number;
  rows: number;
  bits: number[];
  hoverRects: CompanionHitRect[];
}

const GRID_SIZE = 64;
const ALPHA_THRESHOLD = 24;

function setBit(bits: Uint8Array, cols: number, col: number, row: number) {
  const idx = row * cols + col;
  bits[idx >> 3] |= 1 << (idx & 7);
}

function getBit(bits: Uint8Array, cols: number, col: number, row: number): boolean {
  const idx = row * cols + col;
  return (bits[idx >> 3] & (1 << (idx & 7))) !== 0;
}

function fillRectBits(
  bits: Uint8Array,
  cols: number,
  rows: number,
  windowWidth: number,
  windowHeight: number,
  rect: DOMRect | CompanionHitRect,
) {
  const x0 = Math.max(0, Math.floor((rect.x / windowWidth) * cols));
  const y0 = Math.max(0, Math.floor((rect.y / windowHeight) * rows));
  const x1 = Math.min(cols - 1, Math.floor(((rect.x + rect.width) / windowWidth) * cols));
  const y1 = Math.min(rows - 1, Math.floor(((rect.y + rect.height) / windowHeight) * rows));
  for (let r = y0; r <= y1; r++) {
    for (let c = x0; c <= x1; c++) {
      setBit(bits, cols, c, r);
    }
  }
}

/**
 * Computes a pixel-accurate alpha hit-mask for the transparent desktop companion window.
 * Transparent margins remain click-through; opaque character pixels and active overlays capture input.
 */
export function buildCompanionHitMask(root: HTMLElement): CompanionHitMask | null {
  if (typeof window === 'undefined' || typeof document === 'undefined') return null;
  const windowWidth = Math.max(1, window.innerWidth);
  const windowHeight = Math.max(1, window.innerHeight);

  // If a status/error card is visible, disable click-through so buttons remain clickable.
  if (root.querySelector('.desktop-companion-message, .companion-setting-error, .companion-image-error')) {
    return null;
  }

  const avatar = root.querySelector<HTMLElement>('.companion-avatar');
  if (!avatar) return null;

  const media = avatar.querySelector<HTMLImageElement | HTMLVideoElement>('img, video');
  if (!media) return null;

  const natW = media instanceof HTMLVideoElement ? media.videoWidth : media.naturalWidth;
  const natH = media instanceof HTMLVideoElement ? media.videoHeight : media.naturalHeight;
  if (!natW || !natH) return null;

  // Keep the same horizontal precision when the pet window reserves both sides for speech.
  const cols = windowWidth > 400 ? GRID_SIZE * 2 : GRID_SIZE;
  const rows = GRID_SIZE;
  const byteLen = Math.ceil((cols * rows) / 8);
  const rawBits = new Uint8Array(byteLen);
  const bubble = root.querySelector<HTMLElement>('.companion-bubble');
  const shape = bubble?.querySelector<SVGSVGElement>('svg.silhouette');
  // Never match <path> inside <defs><clipPath>, whose getScreenCTM() is unscaled or null in WebView2.
  const path = shape?.querySelector<SVGPathElement>('path[data-bubble-outline]')
    ?? shape?.querySelector<SVGPathElement>(':scope > g > path')
    ?? shape?.querySelector<SVGPathElement>('path');
  const outline = path?.getAttribute('d');
  let paintedShape = false;

  // Compute object-fit: contain; object-position: center bottom inside the avatar box
  const avatarRect = avatar.getBoundingClientRect();
  if (avatarRect.width <= 0 || avatarRect.height <= 0) return null;

  const scale = Math.min(avatarRect.width / natW, avatarRect.height / natH);
  const drawW = natW * scale;
  const drawH = natH * scale;
  const drawX = avatarRect.left + (avatarRect.width - drawW) * 0.5;
  const drawY = avatarRect.bottom - drawH;

  try {
    const canvas = document.createElement('canvas');
    canvas.width = cols;
    canvas.height = rows;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (!ctx) return null;
    ctx.clearRect(0, 0, cols, rows);

    const sx = cols / windowWidth;
    const sy = rows / windowHeight;
    ctx.drawImage(media, drawX * sx, drawY * sy, drawW * sx, drawH * sy);
    // Rasterize the actual speech contour on the same grid as the pet.
    // Transparent corners and the tiny thought dots stay click-through.
    if (path && outline && typeof Path2D !== 'undefined') {
      const matrix = path.getScreenCTM();
      if (matrix && Math.abs(matrix.a) > 0.01 && Math.abs(matrix.d) > 0.01) {
        const { a, b, c, d, e, f } = matrix;
        ctx.setTransform(a * sx, b * sy, c * sx, d * sy, e * sx, f * sy);
        ctx.fill(new Path2D(outline));
        paintedShape = true;
      }
    }
    const data = ctx.getImageData(0, 0, cols, rows).data;

    let opaqueCount = 0;
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const a = data[(r * cols + c) * 4 + 3];
        if (a >= ALPHA_THRESHOLD) {
          setBit(rawBits, cols, c, r);
          opaqueCount++;
        }
      }
    }
    if (opaqueCount === 0) return null;
  } catch {
    // If canvas read fails (e.g. cross-origin taint), fall back safely to interactive avatar box
    fillRectBits(rawBits, cols, rows, windowWidth, windowHeight, avatarRect);
  }

  // 1-cell dilation around opaque pixels for comfortable grabbing of thin hair/edges
  const bits = new Uint8Array(byteLen);
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      let hit = false;
      for (let dr = -1; dr <= 1 && !hit; dr++) {
        const nr = r + dr;
        if (nr < 0 || nr >= rows) continue;
        for (let dc = -1; dc <= 1; dc++) {
          const nc = c + dc;
          if (nc >= 0 && nc < cols && getBit(rawBits, cols, nc, nr)) {
            hit = true;
            break;
          }
        }
      }
      if (hit) setBit(bits, cols, c, r);
    }
  }

  // Plain greetings and WebViews without SVG path support use the box.
  if (bubble && !paintedShape) {
    const rect = bubble.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      fillRectBits(bits, cols, rows, windowWidth, windowHeight, rect);
    }
  }

  // Hover toolbar below the pet: activates once pet is hovered (with 10px upward bridge so cursor never drops hover!)
  const hoverRects: CompanionHitRect[] = [];
  const toolbar = root.querySelector<HTMLElement>('.companion-toolbar');
  if (toolbar) {
    const rect = toolbar.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      hoverRects.push({
        x: Math.max(0, rect.left - 6),
        y: Math.max(0, rect.top - 12),
        width: rect.width + 12,
        height: rect.height + 16,
      });
    }
  }

  return {
    windowWidth,
    windowHeight,
    cols,
    rows,
    bits: Array.from(bits),
    hoverRects,
  };
}
