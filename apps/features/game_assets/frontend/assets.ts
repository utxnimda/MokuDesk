import { Archive, AudioLines, Box, Braces, Clapperboard, Component, File, FileCog, FileImage,
  Folder, Images, Layers, Map, Palette, PlaySquare, Shapes, Type } from '@lucide/vue';

export const categories = {
  folder: ['文件夹', Folder], image: ['贴图与图像', Images], art: ['美术源稿', FileImage],
  model: ['三维模型', Box], animation: ['动作与骨骼', Clapperboard], scene: ['场景与地图', Map],
  prefab: ['预制体与 UE 资产', Component], material: ['材质与特效', Palette], engine: ['引擎资源', Layers],
  audio: ['音频', AudioLines], video: ['视频', PlaySquare], font: ['字体', Type],
  package: ['资源包', Archive], data: ['配置与数据', Braces], meta: ['Unity 元数据', FileCog],
  other: ['其他文件', File],
} as const;
export type Category = keyof typeof categories;
export const categoryKeys = Object.keys(categories) as Category[];
export const allIcon = Shapes;
export type Mode = 'live' | 'index' | 'stars';
export interface Root { id: string; name: string; path: string; stars: string[] }
export interface Entry { path: string; size: number; mtime: number; category: Category; missing?: boolean; junction?: boolean }
export interface Page {
  entries: Entry[]; total: number; limit: number; counts: Partial<Record<Category, number>>; skipped?: number; shortcuts?: string[];
}
export interface Scan {
  phase: 'idle' | 'running' | 'cancelling' | 'cancelled' | 'done' | 'failed';
  indexedAt: number; indexedCount: number; count: number; skipped: number; message: string;
}
export interface Preview {
  entry: Entry & { links: number; readonly: boolean; meta: string; guid: string };
  content: { facts: Record<string, string>; message: string } & (
    { kind: 'image'; dataUrl: string } | { kind: 'text'; text: string } | { kind: 'none' }
    | { kind: 'mesh'; lines: number[] } | { kind: 'audio' | 'video'; size: number; stamp: string; mime: string }
  );
}

export const leaf = (path: string) => path.slice(path.lastIndexOf('/') + 1);
export const parent = (path: string) => path.slice(0, Math.max(0, path.lastIndexOf('/')));
export const absolute = (root: Root, path: string) => [root.path, ...path.split('/').filter(Boolean)].join('\\');
export const number = (n: number) => n.toLocaleString('zh-CN');
export function bytes(n: number) {
  const i = Math.min(4, Math.floor(Math.log(Math.max(n, 1)) / Math.log(1024)));
  return (n / 1024 ** i).toFixed(i === 0 ? 0 : 1) + ' ' + ['B', 'KiB', 'MiB', 'GiB', 'TiB'][i];
}
export function date(time: number) {
  return new Date(time).toLocaleString('zh-CN', { hour12: false, dateStyle: 'short', timeStyle: 'short' });
}
