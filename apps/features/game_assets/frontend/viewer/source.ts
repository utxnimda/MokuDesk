import type { LimitedHost } from '../../../../framework/module-sdk/src/index';
import type { Preview } from '../assets';

export type Asset = { root: string; path: string };
export type Surface = {
  name: string; aliases: string[]; color?: number[]; opacity?: number;
  main?: string; normal?: string; emissive?: string;
};
export type Nearby = {
  scene?: string;
  models: string[]; motions: string[]; textures: string[]; materials: Surface[]; warnings: string[];
};

export function nearby(host: LimitedHost, asset: Asset) {
  return host.callWorker<Nearby & { entry: Preview['entry'] }>('gameassets.scene.files', asset);
}

type Chunk = { size: number; stamp: string; data: string };

export async function readScene(host: LimitedHost, asset: Asset, signal: AbortSignal) {
  let bytes: Uint8Array<ArrayBuffer> | undefined;
  let offset = 0, stamp = '';
  do {
    signal.throwIfAborted();
    const packet: Chunk = await host.callWorker('gameassets.scene.chunk', { ...asset, stamp, offset });
    signal.throwIfAborted();
    if (!bytes) {
      if (!Number.isSafeInteger(packet.size) || packet.size < 1 || packet.size > 64 * 1024 ** 2 || !packet.stamp) {
        throw new Error('模型或动作长度无效。');
      }
      bytes = new Uint8Array(packet.size);
      stamp = packet.stamp;
    }
    const raw = atob(packet.data);
    if (packet.stamp !== stamp || packet.size !== bytes.length || raw.length !== Math.min(768 * 1024, bytes.length - offset)) {
      throw new Error('分块版本或长度不一致，请重新选择文件。');
    }
    for (let i = 0; i < raw.length; ++i) bytes[offset++] = raw.charCodeAt(i);
  } while (offset < bytes.length);
  return bytes.buffer;
}

export async function readImage(host: LimitedHost, asset: Asset, signal: AbortSignal) {
  signal.throwIfAborted();
  const { content } = await host.callWorker<Preview>('gameassets.preview', asset);
  signal.throwIfAborted();
  if (content.kind !== 'image' || !content.dataUrl.startsWith('data:image/webp;base64,')) {
    throw new Error(content.message || '不支持该贴图格式。');
  }
  return decodeImage(content.dataUrl, signal);
}

export async function decodeImage(src: string, signal: AbortSignal) {
  const image = new Image();
  image.src = src;
  await image.decode();
  signal.throwIfAborted();
  if (!image.naturalWidth || image.naturalWidth * image.naturalHeight > 16 * 1024 ** 2) {
    throw new Error('内嵌贴图尺寸超限。');
  }
  return image;
}
