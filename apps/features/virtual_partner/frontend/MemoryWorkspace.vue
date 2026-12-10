<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { Brain, Compass, Copy, ExternalLink, Lock, Pin, Plus, RefreshCw, Search, Trash2, Unlock } from '@lucide/vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import EvaluationBar from './EvaluationBar.vue';
import BilibiliActionBar from './BilibiliActionBar.vue';
import AcfunActionBar from './AcfunActionBar.vue';
import type { AcfunAccountState, BilibiliAccountState, CoreBlock, Episode, EpisodeKind, FactCategory, MemoryOverview, SemanticFact } from './types';

const props = defineProps<{ host: LimitedHost; bilibiliAccount?: BilibiliAccountState | null; acfunAccount?: AcfunAccountState | null }>();
const emit = defineEmits<{
  discussEpisode: [Episode];
  acfunAccountUpdated: [AcfunAccountState];
  memoryChanged: [];
  behaviorTriggered: [];
  openSettings: [tab?: 'all' | 'profile' | 'bilibili' | 'acfun'];
}>();

const overview = ref<MemoryOverview | null>(null);
const loading = ref(false);
const error = ref('');
const notice = ref('');
const search = ref('');
const factFilter = ref<FactCategory | ''>('');
const episodeFilter = ref<EpisodeKind | ''>('');

const editingCore = ref<string>('');
const coreDraft = ref('');
const coreSaving = ref(false);

const newFactCategory = ref<FactCategory>('preference');
const newFactSubject = ref('');
const newFactContent = ref('');
const newFactPinned = ref(false);
const factSaving = ref(false);

const bilibiliTarget = ref('');
const noteTitle = ref('');
const noteSummary = ref('');
const noteSaving = ref(false);
const replyDrafts = reactive<Record<string, string>>({});
const replyBusyId = ref('');

const dateFmt = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const factLabels: Record<FactCategory, string> = {
  preference: '偏好',
  fact: '事实',
  goal: '好奇念头',
  viewpoint: '观点',
};
const kindLabels: Record<EpisodeKind, string> = {
  bilibili: 'B 站见闻',
  acfun: 'AcFun 见闻',
  followup: '念头追查',
  reflection: '反思日记',
  note: '近况笔记',
  chat_summary: '对话摘要',
};

const coreBlocks = computed(() => overview.value?.coreBlocks ?? []);
const facts = computed(() => overview.value?.facts ?? []);
const episodes = computed(() => overview.value?.episodes ?? []);

async function load() {
  loading.value = true;
  error.value = '';
  try {
    overview.value = await props.host.callWorker<MemoryOverview>('partner.memory.overview', {
      factCategory: factFilter.value,
      episodeKind: episodeFilter.value,
      search: search.value.trim(),
    });
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    loading.value = false;
  }
}

function beginCoreEdit(block: CoreBlock) {
  editingCore.value = block.key;
  coreDraft.value = block.content;
}

async function saveCore(block: CoreBlock, nextLocked?: boolean) {
  if (coreSaving.value) return;
  coreSaving.value = true;
  error.value = '';
  notice.value = '';
  try {
    const content = editingCore.value === block.key ? coreDraft.value.trim() : block.content;
    await props.host.callWorker('partner.memory.core.save', {
      key: block.key,
      content,
      locked: nextLocked ?? block.locked,
    });
    editingCore.value = '';
    notice.value = `已保存核心记忆「${block.title}」。`;
    await load();
    emit('memoryChanged');
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    coreSaving.value = false;
  }
}

async function addFact() {
  if (factSaving.value || !newFactContent.value.trim()) return;
  factSaving.value = true;
  error.value = '';
  notice.value = '';
  try {
    await props.host.callWorker('partner.memory.fact.upsert', {
      category: newFactCategory.value,
      subject: newFactSubject.value.trim(),
      content: newFactContent.value.trim(),
      importance: newFactPinned.value ? 8 : 6,
      pinned: newFactPinned.value,
    });
    newFactSubject.value = '';
    newFactContent.value = '';
    newFactPinned.value = false;
    notice.value = '已写入语义记忆。';
    await load();
    emit('memoryChanged');
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    factSaving.value = false;
  }
}

async function togglePinFact(fact: SemanticFact) {
  try {
    await props.host.callWorker('partner.memory.fact.upsert', {
      id: fact.id,
      category: fact.category,
      subject: fact.subject,
      content: fact.content,
      importance: fact.importance,
      pinned: !fact.pinned,
    });
    await load();
    emit('memoryChanged');
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function removeFact(id: string) {
  try {
    await props.host.callWorker('partner.memory.fact.remove', { id });
    notice.value = '已归档移除该语义记忆。';
    await load();
    emit('memoryChanged');
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function addNote() {
  if (noteSaving.value || !noteTitle.value.trim() || !noteSummary.value.trim()) return;
  noteSaving.value = true;
  error.value = '';
  try {
    await props.host.callWorker('partner.memory.episode.create', {
      kind: 'note',
      title: noteTitle.value.trim(),
      summary: noteSummary.value.trim(),
      importance: 7,
    });
    noteTitle.value = '';
    noteSummary.value = '';
    notice.value = '已记入情景时间线。';
    await load();
    emit('memoryChanged');
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    noteSaving.value = false;
  }
}

async function readSpecifiedBilibili() {
  const target = bilibiliTarget.value.trim();
  if (!target) return;
  error.value = '';
  notice.value = '';
  const isAcfunTarget = /^(?:https:\/\/www\.acfun\.cn\/|ac\d)/i.test(target);
  try {
    const reqId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : `target-${Date.now()}`;
    const res = await props.host.callWorker<{ startedId: string | null; message: string }>('partner.behaviors.run', {
      id: isAcfunTarget ? 'acfun_explore' : 'bilibili_explore',
      requestId: reqId,
      target,
    });
    bilibiliTarget.value = '';
    notice.value = `${isAcfunTarget ? '指定 AcFun 稿件' : '指定 B 站内容'}：${res.message}`;
    if (res.startedId) emit('behaviorTriggered');
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function archiveEpisode(id: string) {
  try {
    await props.host.callWorker('partner.memory.episode.archive', { id });
    notice.value = '已忘记并归档这条情景记忆。';
    await load();
    emit('memoryChanged');
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

function onEpisodeUpdated(updated: Episode) {
  if (!overview.value) return;
  overview.value.episodes = overview.value.episodes.map(e => (e.id === updated.id ? updated : e));
  emit('memoryChanged');
}

async function draftReply(ep: Episode) {
  const incoming = (replyDrafts[ep.id] || '').trim();
  if (!incoming || replyBusyId.value) return;
  replyBusyId.value = ep.id;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ episode: Episode }>('partner.memory.episode.reply', {
      id: ep.id,
      incoming,
    });
    replyDrafts[ep.id] = '';
    onEpisodeUpdated(res.episode);
    notice.value = '已生成本地回复草稿并同步至对话框。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    replyBusyId.value = '';
  }
}

async function openOriginal(ep: Episode) {
  error.value = '';
  try {
    const rpc = (ep.kind === 'acfun' || ep.meta?.platform === 'acfun') ? 'partner.acfun.open' : 'partner.bilibili.open';
    await props.host.callWorker(rpc, { episodeId: ep.id });
  } catch (cause) {
    error.value = errorMessage(cause);
  }
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    notice.value = '已复制到剪贴板。';
  } catch {
    notice.value = '当前环境无法直接写入剪贴板，请手动选中复制。';
  }
}

onMounted(() => void load());
</script>

<template>
  <section class="vp-page-scroll" aria-label="三层记忆体工作台">
    <div class="vp-page-inner">
      <header class="vp-page-head">
        <div>
          <h2><Brain :size="19" aria-hidden="true" />三层记忆体</h2>
          <p class="vp-muted">核心记忆块常驻伙伴上下文；语义事实按重要度与衰减混合召回；情景时间线记录全部见闻、反思与点赞评估。</p>
        </div>
        <div class="vp-head-right">
          <div class="vp-search-wrap">
            <Search :size="14" aria-hidden="true" />
            <input v-model="search" type="search" aria-label="搜索记忆体" placeholder="搜索事实或情景…" @keydown.enter="load()" />
          </div>
          <button type="button" class="vp-btn-outline" :disabled="loading" @click="load()">
            <RefreshCw :size="14" :class="{ 'vp-spin': loading }" />刷新
          </button>
        </div>
      </header>

      <p v-if="error" class="vp-banner-error" role="alert">{{ error }}</p>
      <p v-else-if="notice" class="vp-notice-inline" role="status">{{ notice }}</p>

      <!-- Layer 1: Core Memory Blocks -->
      <section class="vp-section" aria-label="核心记忆块">
        <div class="vp-section-head">
          <h3>一、核心记忆块（Core Memory）</h3>
          <span class="vp-muted">常驻每次对话与思考，锁定后伙伴不可自动改写</span>
        </div>
        <div class="vp-core-grid">
          <article v-for="block in coreBlocks" :key="block.key" class="vp-card vp-core-card">
            <div class="vp-card-head">
              <div>
                <strong>{{ block.title }}</strong>
                <small class="vp-muted">v{{ block.version }} · {{ block.updatedBy === 'partner' ? '伙伴整理' : '用户维护' }}</small>
              </div>
              <button
                type="button"
                class="vp-icon-btn"
                :title="block.locked ? '解除锁定' : '锁定此核心块'"
                :aria-label="block.locked ? '解除锁定 ' + block.title : '锁定 ' + block.title"
                @click="saveCore(block, !block.locked)"
              >
                <component :is="block.locked ? Lock : Unlock" :size="14" />
              </button>
            </div>
            <template v-if="editingCore === block.key">
              <textarea v-model="coreDraft" rows="4" maxlength="1000" :aria-label="'编辑 ' + block.title" />
              <div class="vp-card-actions">
                <button type="button" class="vp-btn-primary vp-btn-sm" :disabled="coreSaving || !coreDraft.trim()" @click="saveCore(block)">保存</button>
                <button type="button" class="vp-ghost-sm" @click="editingCore = ''">取消</button>
              </div>
            </template>
            <template v-else>
              <p class="vp-core-text">{{ block.content }}</p>
              <button type="button" class="vp-ghost-sm vp-self-start" @click="beginCoreEdit(block)">编辑内容</button>
            </template>
          </article>
        </div>
      </section>

      <!-- Layer 2: Semantic Facts -->
      <section class="vp-section" aria-label="语义事实库">
        <div class="vp-section-head">
          <h3>二、语义事实与念头（Semantic Memory · {{ facts.length }}）</h3>
          <div class="vp-filter-pills">
            <button type="button" class="vp-pill-btn" :aria-pressed="factFilter === ''" @click="factFilter = ''; load()">全部</button>
            <button
              v-for="(label, cat) in factLabels"
              :key="cat"
              type="button"
              class="vp-pill-btn"
              :aria-pressed="factFilter === cat"
              @click="factFilter = cat as FactCategory; load()"
            >{{ label }}</button>
          </div>
        </div>

        <div class="vp-card vp-add-row">
          <select v-model="newFactCategory" aria-label="新语义记忆类别">
            <option v-for="(label, cat) in factLabels" :key="cat" :value="cat">{{ label }}</option>
          </select>
          <input v-model="newFactSubject" type="text" maxlength="32" placeholder="主题词（可选）" aria-label="语义记忆主题词" class="vp-input-sm" />
          <input v-model="newFactContent" type="text" maxlength="400" placeholder="写一条希望伙伴长期记住的事实、偏好或待查念头…" aria-label="语义记忆内容" class="vp-input-grow" @keydown.enter.prevent="addFact" />
          <label class="vp-check-sub"><input v-model="newFactPinned" type="checkbox" /><span>置顶</span></label>
          <button type="button" class="vp-btn-primary vp-btn-sm" :disabled="factSaving || !newFactContent.trim()" @click="addFact"><Plus :size="14" />记住</button>
        </div>

        <ul v-if="facts.length" class="vp-fact-list">
          <li v-for="fact in facts" :key="fact.id" class="vp-fact-item">
            <span class="vp-chip" :class="{ accent: fact.category === 'goal' }">{{ factLabels[fact.category] }}</span>
            <strong v-if="fact.subject" class="vp-fact-subj">{{ fact.subject }}</strong>
            <span class="vp-fact-content">{{ fact.content }}</span>
            <span class="vp-muted vp-fact-meta">重要 {{ fact.importance }} · 召回 {{ fact.recallCount }}</span>
            <button type="button" class="vp-icon-btn" :class="{ active: fact.pinned }" title="置顶/取消置顶" aria-label="置顶记忆" @click="togglePinFact(fact)">
              <Pin :size="13" />
            </button>
            <button type="button" class="vp-icon-btn" title="归档移除" aria-label="移除记忆" @click="removeFact(fact.id)">
              <Trash2 :size="13" />
            </button>
          </li>
        </ul>
        <p v-else class="vp-muted">暂无活跃语义事实，可上方手动添加，或通过「记忆整理与反思」自动提炼。</p>
      </section>

      <!-- Layer 3: Episodic Timeline -->
      <section class="vp-section" aria-label="情景记忆时间线">
        <div class="vp-section-head">
          <h3>三、情景记忆时间线（Episodic Memory · {{ episodes.length }}）</h3>
          <div class="vp-filter-pills">
            <button type="button" class="vp-pill-btn" :aria-pressed="episodeFilter === ''" @click="episodeFilter = ''; load()">全部</button>
            <button
              v-for="(label, kind) in kindLabels"
              :key="kind"
              type="button"
              class="vp-pill-btn"
              :aria-pressed="episodeFilter === kind"
              @click="episodeFilter = kind as EpisodeKind; load()"
            >{{ label }}</button>
          </div>
        </div>

        <div class="vp-quick-tools">
          <div class="vp-card vp-quick-box">
            <strong><Compass :size="14" /> 指定 B 站 / AcFun 稿件阅读</strong>
            <div class="vp-inline-form">
              <input v-model="bilibiliTarget" type="text" placeholder="粘贴 B 站 BV/cv 号，或 AcFun ac 号/链接" aria-label="指定 B 站或 AcFun 稿件" @keydown.enter.prevent="readSpecifiedBilibili" />
              <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="!bilibiliTarget.trim()" @click="readSpecifiedBilibili">阅读并评估</button>
            </div>
          </div>
          <div class="vp-card vp-quick-box">
            <strong><Plus :size="14" /> 记一笔近况给伙伴</strong>
            <div class="vp-inline-form">
              <input v-model="noteTitle" type="text" maxlength="80" placeholder="标题" aria-label="近况标题" class="vp-input-sm" />
              <input v-model="noteSummary" type="text" maxlength="400" placeholder="内容摘要…" aria-label="近况摘要" class="vp-input-grow" @keydown.enter.prevent="addNote" />
              <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="noteSaving || !noteTitle.trim() || !noteSummary.trim()" @click="addNote">保存</button>
            </div>
          </div>
        </div>

        <div v-if="episodes.length" class="vp-episode-list">
          <article v-for="ep in episodes" :key="ep.id" class="vp-card vp-episode-card">
            <div class="vp-ep-head">
              <span class="vp-chip accent">{{ kindLabels[ep.kind] }}</span>
              <strong>{{ ep.title }}</strong>
              <span v-if="ep.meta?.author" class="vp-muted">UP 主 · {{ ep.meta.author }}</span>
              <span class="vp-muted vp-ml-auto">{{ dateFmt.format(new Date(ep.createdAt)) }}</span>
            </div>
            <p class="vp-ep-summary">{{ ep.summary }}</p>
            <details v-if="ep.detail || ep.sourceUrl" class="vp-ep-details">
              <summary>查看原文简介与来源</summary>
              <p v-if="ep.detail" class="vp-pre">{{ ep.detail }}</p>
              <div v-if="ep.sourceUrl" class="vp-url-row">
                <input :value="ep.sourceUrl" readonly aria-label="来源地址" @focus="($event.target as HTMLInputElement).select()" />
                <button type="button" class="vp-ghost-sm" @click="copyText(ep.sourceUrl)"><Copy :size="12" />复制链接</button>
              </div>
            </details>

            <div v-if="ep.meta?.draft" class="vp-ep-draft">
              <div class="vp-ep-draft-head">
                <strong>本地评论草稿 · 未发布</strong>
                <button type="button" class="vp-ghost-sm" @click="copyText(ep.meta.draft)"><Copy :size="12" />复制草稿</button>
              </div>
              <p class="vp-pre">{{ ep.meta.draft }}</p>
            </div>

            <EvaluationBar
              v-if="ep.kind === 'bilibili' || ep.kind === 'acfun' || ep.kind === 'followup'"
              :host="host"
              :episode-id="ep.id"
              :evaluation="ep.evaluation"
              @updated="onEpisodeUpdated"
            />

            <AcfunActionBar
              v-if="ep.kind === 'acfun'"
              :host="host"
              :episode="ep"
              :account="acfunAccount"
              @updated="onEpisodeUpdated"
              @account-updated="emit('acfunAccountUpdated', $event)"
              @open-settings="emit('openSettings', 'acfun')"
            />
            <BilibiliActionBar
              v-else-if="ep.kind === 'bilibili' || ep.kind === 'followup'"
              :host="host"
              :episode="ep"
              :account="bilibiliAccount"
              @updated="onEpisodeUpdated"
              @open-settings="emit('openSettings', 'bilibili')"
            />

            <details v-if="ep.kind === 'bilibili' || ep.kind === 'followup'" class="vp-ep-details">
              <summary>针对来评拟本地回复（{{ ep.meta?.replies?.length ?? 0 }}）</summary>
              <div class="vp-inline-form vp-mt-6">
                <input v-model="replyDrafts[ep.id]" type="text" maxlength="800" placeholder="粘贴对方评论原文，由伙伴拟本地回复草稿…" />
                <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="replyBusyId === ep.id || !(replyDrafts[ep.id] || '').trim()" @click="draftReply(ep)">
                  {{ replyBusyId === ep.id ? '拟稿中…' : '拟回复' }}
                </button>
              </div>
              <ul v-if="ep.meta?.replies?.length" class="vp-reply-list">
                <li v-for="note in ep.meta.replies" :key="note.id">
                  <p class="vp-muted">来评：{{ note.incoming }}</p>
                  <p v-if="note.draft" class="vp-pre">草稿：{{ note.draft }}</p>
                </li>
              </ul>
            </details>

            <div class="vp-ep-foot">
              <span class="vp-muted">重要度 {{ ep.importance }}/10 · 召回 {{ ep.recallCount }} 次</span>
              <div class="vp-ep-actions">
                <button
                  v-if="(ep.kind === 'bilibili' || ep.kind === 'acfun' || ep.kind === 'followup') && ep.meta?.contentType !== 'inbox'"
                  type="button"
                  class="vp-btn-outline vp-btn-xs"
                  @click="openOriginal(ep)"
                ><ExternalLink :size="12" />打开原网页</button>
                <button type="button" class="vp-btn-outline vp-btn-xs" @click="emit('discussEpisode', ep)">去对话聊聊</button>
                <button type="button" class="vp-ghost-sm" @click="archiveEpisode(ep.id)"><Trash2 :size="12" />忘记</button>
              </div>
            </div>
          </article>
        </div>
        <p v-else class="vp-muted">暂无情景记忆。可以在上方指定 B 站视频阅读、手动记近况，或去行为引擎开启自动逛 B 站。</p>
      </section>
    </div>
  </section>
</template>
