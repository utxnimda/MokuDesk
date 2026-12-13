export interface DialogueExample {
  user: string;
  assistant: string;
}

export interface PartnerIdentity {
  id: string;
  name: string;
  personality: string;
  examples: DialogueExample[];
  avatar: string | null;
  mood: string;
  energy: number;
  focus: string;
  interests: string[];
  quietStart: string;
  quietEnd: string;
  currentTopicId: string;
  epoch: number;
}

export interface CoreBlock {
  key: 'persona' | 'user_profile' | 'relationship';
  title: string;
  content: string;
  locked: boolean;
  version: number;
  revisionCount: number;
  updatedBy: string;
  updatedAt: number;
}

export interface EpisodeEvaluation {
  partnerScore: number | null;
  partnerAssessment: string;
  partnerLikeIntent: boolean;
  userLiked: boolean;
  userScore: number | null;
  userNote: string;
  updatedAt: number | null;
}

export interface EpisodeReplyNote {
  id: string;
  incoming: string;
  draft: string;
  status: 'draft' | 'skipped';
  createdAt: number;
}

export type EpisodeKind = 'bilibili' | 'acfun' | 'reflection' | 'note' | 'chat_summary' | 'followup';

export interface BilibiliFavFolder {
  id: number;
  title: string;
  mediaCount: number;
}

export interface BilibiliAutoActions {
  autoLike: boolean;
  autoFav: boolean;
  autoComment: boolean;
  autoReply?: boolean;
  autoInboxReply?: boolean;
  replyQuota?: number;
  minScore: number;
}

export interface BilibiliAccountState {
  loggedIn: boolean;
  mid: number | null;
  uname: string;
  defaultFavId: number | null;
  favFolderName?: string;
  favFolders: BilibiliFavFolder[];
  autoActions: BilibiliAutoActions;
}

export interface BilibiliCommentVerification {
  status: 'public' | 'submitted' | 'self_only' | 'not_found' | 'unknown';
  label: string;
  checkedAt: number;
}

export interface BilibiliPostedComment {
  rpid: number | null;
  root?: number | null;
  replyType?: number;
  text: string;
  replyToAuthor?: string;
  incoming?: string;
  sourceTitle?: string;
  isReply?: boolean;
  verification?: BilibiliCommentVerification | null;
  createdAt: number;
}

export interface BilibiliComplianceBlock {
  kind?: string;
  author?: string;
  incoming?: string;
  reason: string;
}

export interface AcfunAutoActions {
  autoBanana: boolean;
  bananaCount: number;
  autoComment: boolean;
  autoReply: boolean;
  autoPost: boolean;
  replyQuota: number;
  minScore: number;
}

export interface AcfunAccountState {
  loggedIn: boolean;
  uid: number | null;
  uname: string;
  level: number;
  banana: number;
  bananaGold: number;
  autoActions: AcfunAutoActions;
}

export interface AcfunCommentItem {
  commentId: number;
  author: string;
  message: string;
  floor: number;
  likes: number;
  ctime: number;
}

export interface AcfunMomentPost {
  momentId: number | null;
  text: string;
  url: string;
  createdAt: number;
}

export interface BilibiliRemoteActions {
  liked?: boolean;
  likeVerified?: boolean | null;
  likedAt?: number | null;
  favorited?: boolean;
  favVerified?: boolean | null;
  favMediaId?: number | null;
  favFolderTitle?: string;
  favoritedAt?: number | null;
  bananas?: number;
  bananaAt?: number | null;
  momentPost?: AcfunMomentPost | null;
  lastVerifiedAt?: number | null;
  comments?: BilibiliPostedComment[];
  blocked?: BilibiliComplianceBlock[];
  lastError?: string;
}

export interface OutingTraceEvent {
  at: number;
  stage: number;
  label: string;
}

export interface OutingTrace {
  startedAt: number;
  finishedAt: number;
  elapsedMs: number;
  feedSource?: string;
  events: OutingTraceEvent[];
}

export interface LiveBehaviorProgress {
  runId: string;
  behaviorId: string;
  startedAt: number;
  elapsedMs: number;
  stageIndex: number;
  stages: string[];
  currentAction: string;
  itemKind: string;
  itemTitle: string;
  itemAuthor: string;
  durationText: string;
  feedSource: string;
  events: OutingTraceEvent[];
}

export interface BilibiliCommentItem {
  rpid: number;
  root: number;
  author: string;
  message: string;
  likes: number;
  ctime: number;
}

export interface Episode {
  id: string;
  kind: EpisodeKind;
  title: string;
  summary: string;
  detail: string;
  importance: number;
  emotion: string;
  sourceUrl: string;
  sourceRef: string | null;
  meta: {
    platform?: string;
    contentType?: 'video' | 'article' | 'inbox' | 'moment';
    bvid?: string | null;
    cvid?: number | null;
    acId?: number | null;
    momentId?: number | null;
    aid?: number | null;
    durationText?: string;
    coverDataUrl?: string;
    author?: string;
    reason?: string;
    draft?: string;
    momentDraft?: string;
    goalContent?: string;
    replies?: EpisodeReplyNote[];
    remoteActions?: BilibiliRemoteActions;
    outingTrace?: OutingTrace;
    factsAdded?: number;
    episodesReviewed?: number;
    evaluation?: EpisodeEvaluation;
  };
  evaluation: EpisodeEvaluation;
  recallCount: number;
  lastRecalledAt: number | null;
  consolidated: boolean;
  archived: boolean;
  createdAt: number;
  updatedAt: number;
}

export type FactCategory = 'preference' | 'fact' | 'goal' | 'viewpoint';

export interface SemanticFact {
  id: string;
  category: FactCategory;
  subject: string;
  content: string;
  confidence: number;
  importance: number;
  sourceEpisodeId: string | null;
  supersededBy: string | null;
  pinned: boolean;
  recallCount: number;
  createdAt: number;
  updatedAt: number;
}

export interface Topic {
  id: string;
  title: string;
  created_at?: number;
  updated_at?: number;
}

export type MessageStatus = 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted';

export interface ChatMessage {
  id: string;
  seq: number;
  topicId: string;
  role: 'user' | 'assistant';
  kind: 'chat' | 'reply' | 'proactive' | 'memory';
  status: MessageStatus;
  text: string;
  episodeId: string | null;
  episode: Episode | null;
  refs: {
    factIds?: string[];
    episodes?: { id: string; title: string; kind: string }[];
    behaviorId?: string;
    kind?: string;
  };
  createdAt: number;
  updatedAt: number;
}

export interface ActiveReplyState {
  id: string;
  topicId: string;
  status: 'running' | 'cancelling' | 'completed' | 'failed' | 'cancelled' | 'interrupted';
  text: string;
  error: string;
  refs: ChatMessage['refs'];
}

export type BehaviorTriggerMode = 'interval' | 'daily' | 'random';

export interface BehaviorPlan {
  id: string;
  title: string;
  category: string;
  summary: string;
  enabled: boolean;
  autoEnabled: boolean;
  postToChat: boolean;
  triggerMode: BehaviorTriggerMode;
  intervalMinutes: number;
  randomMinMinutes: number;
  randomMaxMinutes: number;
  dailyTimes: string[];
  dailyLimit: number;
  attemptsToday: number;
  nextAt: number | null;
  lastRunAt: number | null;
  lastStatus: string;
  lastMessage: string;
}

export interface BehaviorLogEntry {
  id: string;
  behaviorId: string;
  behaviorTitle: string;
  triggerSource: 'manual' | 'auto' | 'target';
  status: string;
  message: string;
  episodeId: string | null;
  createdAt: number;
}

export interface BehaviorsState {
  items: BehaviorPlan[];
  activeAutoCount: number;
  nextAt: number | null;
  quietHoursActive: boolean;
  quietStart: string;
  quietEnd: string;
  logs: BehaviorLogEntry[];
}

export type InferenceMode = 'api' | 'dsh';

export interface Connection {
  baseUrl: string;
  model: string;
  hasKey: boolean;
  inferenceMode?: InferenceMode;
  source?: 'private' | 'shared';
  sharedProvider?: 'api' | 'cursor' | 'codex';
  sharedConfigured?: boolean;
  sharedModels?: string[];
  ready?: boolean;
  sourceError?: string;
}

export interface ConnectionProfile extends Connection {
  id: string;
  name: string;
}

export interface Connections {
  activeId: string | null;
  profiles: ConnectionProfile[];
}

export interface MemoryStats {
  factsCount: number;
  episodesCount: number;
  goalsCount: number;
  coreBlocksCount: number;
}

export interface BootstrapSnapshot {
  desktopEnabled?: boolean;
  identity: PartnerIdentity;
  coreBlocks: CoreBlock[];
  topics: Topic[];
  currentTopicId: string;
  messages: ChatMessage[];
  hasOlder: boolean;
  oldestSeq: number | null;
  activeReply: ActiveReplyState | null;
  liveBehavior?: LiveBehaviorProgress | null;
  behaviors: BehaviorsState;
  memoryStats: MemoryStats;
  recentFacts: SemanticFact[];
  connection: Connection;
  bilibiliAccount?: BilibiliAccountState;
  acfunAccount?: AcfunAccountState;
}

export interface MemoryOverview {
  coreBlocks: CoreBlock[];
  facts: SemanticFact[];
  episodes: Episode[];
  stats: MemoryStats;
}

export interface SourceBadgeInfo {
  id: string;
  label: string;
  tone: 'bilibili' | 'acfun' | 'partner' | 'generic';
}

const KNOWN_SOURCES: Record<string, SourceBadgeInfo> = {
  bilibili: { id: 'bilibili', label: 'Bilibili', tone: 'bilibili' },
  acfun: { id: 'acfun', label: 'AcFun', tone: 'acfun' },
  partner: { id: 'partner', label: '伙伴', tone: 'partner' },
};

export function resolveSourceBadge(
  platform?: string | null,
  episodeKind?: string | null,
  sourceUrl?: string | null,
): SourceBadgeInfo {
  const raw = (platform || '').trim().toLowerCase();
  if (raw && KNOWN_SOURCES[raw]) return KNOWN_SOURCES[raw];
  if (raw) return { id: raw, label: platform!.trim(), tone: 'generic' };
  if (episodeKind === 'acfun' || (sourceUrl && sourceUrl.includes('acfun.cn'))) return KNOWN_SOURCES.acfun;
  if (episodeKind === 'bilibili' || episodeKind === 'followup' || (sourceUrl && sourceUrl.includes('bilibili.com'))) return KNOWN_SOURCES.bilibili;
  return KNOWN_SOURCES.partner;
}
