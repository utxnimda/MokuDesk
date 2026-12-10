import type { Component } from 'vue';
import {
  Briefcase,
  Clapperboard,
  CloudDownload,
  Code2,
  Gamepad2,
  Globe,
  LayoutGrid,
  MessageCircle,
  Package,
  Sparkles,
  Star,
  Tag,
  Trash2,
  Wrench,
} from '@lucide/vue';

export type CategoryIconKey =
  | 'all'
  | 'dev'
  | 'browser'
  | 'office'
  | 'media'
  | 'social'
  | 'game'
  | 'system'
  | 'uninstall'
  | 'uncategorized'
  | 'favorite'
  | 'ai'
  | 'cloud'
  | 'custom';

const EXACT_KEYS: Record<string, CategoryIconKey> = {
  开发工具: 'dev',
  网页浏览: 'browser',
  办公学习: 'office',
  影音图像: 'media',
  社交通讯: 'social',
  游戏娱乐: 'game',
  系统工具: 'system',
  卸载程序: 'uninstall',
  未分类: 'uncategorized',
};

const KEYWORD_RULES: [CategoryIconKey, RegExp][] = [
  ['uninstall', /卸载|反安装|uninstall|uninst/i],
  ['game', /游戏|娱乐|game|steam|epic/i],
  ['dev', /开发|编程|代码|终端|调试|dev|code|ide/i],
  ['browser', /浏览|网页|网络|browser|web/i],
  ['office', /办公|文档|学习|笔记|阅读|office|doc|note/i],
  ['media', /影音|视频|音乐|图像|设计|剪辑|摄影|media|audio|video|photo|design/i],
  ['social', /社交|聊天|通讯|会议|邮件|chat|social|mail/i],
  ['system', /系统|工具|驱动|安全|清理|维护|system|tool|util/i],
  ['favorite', /常用|收藏|精选|置顶|favorite|star/i],
  ['ai', /(?:^|[^a-z])ai(?:[^a-z]|$)|智能|模型|助手/i],
  ['cloud', /下载|网盘|云盘|同步|cloud|download/i],
];

const ICON_COMPONENTS: Record<CategoryIconKey, Component> = {
  all: LayoutGrid,
  dev: Code2,
  browser: Globe,
  office: Briefcase,
  media: Clapperboard,
  social: MessageCircle,
  game: Gamepad2,
  system: Wrench,
  uninstall: Trash2,
  uncategorized: Package,
  favorite: Star,
  ai: Sparkles,
  cloud: CloudDownload,
  custom: Tag,
};

export const ALL_PROGRAMS_ICON: Component = LayoutGrid;

export function categoryIconKey(name: string): CategoryIconKey {
  const trimmed = name.trim();
  if (!trimmed) return 'all';
  const exact = EXACT_KEYS[trimmed];
  if (exact) return exact;
  for (const [key, pattern] of KEYWORD_RULES) {
    if (pattern.test(trimmed)) return key;
  }
  return 'custom';
}

export function categoryIcon(name: string): Component {
  return ICON_COMPONENTS[categoryIconKey(name)];
}
