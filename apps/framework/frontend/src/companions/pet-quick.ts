import { canDiscuss, isChat, level } from './feedback';
import type { QuickPet, SmartContext, SmartEvent, SmartSend, SmartSettings, SmartSnapshot } from './smart';

export interface QuickReceipt {
  sentRequestId: string;
  failure: string;
  awaitingSnapshot: boolean;
}

export function emptyReceipt(): QuickReceipt {
  return { sentRequestId: '', failure: '', awaitingSnapshot: false };
}

// The transparent pet needs one short reply and recent activity, never raw history,
// source URLs, reference IDs or drafts from the independent panel.
export function quickPet(
  s: SmartSnapshot, ctx: SmartContext, settings: SmartSettings, receipt: QuickReceipt, sending: boolean,
): QuickPet | null {
  if (!settings.enabled || !ctx.visible || ctx.locked || !s.topicId) return null;
  const streaming = s.reply?.status === 'running' || s.reply?.status === 'cancelling';
  const waiting = sending || receipt.awaitingSnapshot;
  const privateView = settings.privacy || (settings.fullscreen && ctx.fullscreen);
  const latest = s.messages.at(-1);
  const entries = s.events.filter(e => !isChat(e) && e.id !== s.live?.id).sort((a,b) => b.at - a.at);
  if (s.live) entries.unshift(s.live);
  let reply = '';
  let replyId: string | undefined;
  if (!privateView && !waiting) {
    if (streaming) reply = s.reply?.text.slice(-240) || '';
    else if (latest?.role === 'assistant' && (latest.kind === 'reply' || latest.kind === 'proactive')) {
      const origin = s.events.find(e => e.messageId === latest.id);
      if (!origin || (isChat(origin) && level(origin, settings) !== 'record')) {
        reply = latest.text.slice(0, 240);
        replyId = origin?.id;
      }
    }
  }
  return {
    name: s.name.slice(0, 40), topicId: s.topicId, busy: waiting || streaming,
    sentRequestId: receipt.sentRequestId, reply, replyId,
    failure: receipt.failure || (!waiting && s.reply?.status === 'failed' ? '回答未完成，请检查模型连接。' : ''),
    feed: privateView ? [] : entries.filter(e => level(e, settings) !== 'record').slice(0, 6)
      .map(e => ({ id: e.id, title: e.title.slice(0, 72), text: e.text.slice(0, 240), canAsk: canDiscuss(e) })),
  };
}

// Resolve all references against the current host snapshot. A stale draft must
// never land in a different topic, even when another window changes topics.
export function quickMessage(
  input: SmartSend | undefined, id: string, event: SmartEvent | undefined,
  current: SmartSnapshot, settings: SmartSettings,
): SmartSend {
  if (!input || !input.text.trim() || input.text.length > 4000 || !input.requestId) {
    throw new Error('请输入 1 至 4000 个字符。');
  }
  if (input.topicId !== current.topicId) throw new Error('话题已切换，请确认后重新发送。');
  const payload: SmartSend = { text: input.text.trim(), requestId: input.requestId, topicId: current.topicId };
  if (!id) return payload;
  if (!event || event.id !== id || level(event, settings) === 'record') {
    throw new Error('这条提醒已失效，请展开小窗查看。');
  }
  if (isChat(event)) {
    if (!event.topicId || (event.topicId !== current.topicId && !current.topics.some(t => t.id === event.topicId))) {
      throw new Error('原话题已不可用，请展开小窗查看。');
    }
    payload.topicId = event.topicId;
  } else if (canDiscuss(event)) {
    payload.focusEpisodeId = event.episodeId;
  } else throw new Error('这条动态暂时不能追问。');
  return payload;
}
