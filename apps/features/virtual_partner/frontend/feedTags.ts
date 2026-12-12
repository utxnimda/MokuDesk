import type { ChatMessage, Episode } from './types';

export type FeedGroup = 'all' | 'content' | 'inbox' | 'other';
export const proactiveLabels: Record<string, string> = {
  bilibili: 'B 站外出分享',
  acfun: 'AcFun 外出动态',
  followup: '念头追查动态',
  reflection: '记忆反思日记',
  reply_draft: '来评回复草稿',
  checkin: '伙伴主动搭话',
};

export function bookletContentType(episode: Episode) {
  return episode.meta?.contentType ?? (episode.meta?.cvid ? 'article' : 'video');
}

export function bookletTag(episode: Episode): string {
  const type = bookletContentType(episode);
  if (episode.kind === 'acfun' || episode.meta?.platform === 'acfun') {
    if (type === 'moment') return 'A站发帖';
    if (type === 'article') return 'A站文章';
    return 'A站视频';
  }
  if (type === 'inbox') return '消息回复';
  if (type === 'article') return '专栏';
  return '视频';
}

export function isBookletMessage(msg: ChatMessage): boolean {
  return msg.kind === 'proactive' && !!msg.episode && ['bilibili', 'acfun', 'followup'].includes(msg.episode.kind);
}

export function feedTag(msg: ChatMessage): string {
  if (isBookletMessage(msg) && msg.episode) return bookletTag(msg.episode);
  return proactiveLabels[msg.refs?.kind ?? msg.episode?.kind ?? ''] ?? '伙伴动态';
}

export function feedGroup(msg: ChatMessage): Exclude<FeedGroup, 'all'> {
  if (msg.episode?.meta?.contentType === 'inbox') return 'inbox';
  return isBookletMessage(msg) ? 'content' : 'other';
}
