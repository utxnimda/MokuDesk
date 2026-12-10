<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { RefreshCw, Settings2 } from '@lucide/vue';
import { errorMessage, type LimitedHost, type PetPortraitCatalog } from '../../../framework/module-sdk/src/index';
import type { PreparedAvatar } from './avatar';
import PartnerAvatar from './PartnerAvatar.vue';
import PartnerAvatarEditor from './PartnerAvatarEditor.vue';
import BilibiliAccountPanel from './BilibiliAccountPanel.vue';
import AcfunAccountPanel from './AcfunAccountPanel.vue';
import { useModelPicker } from './useModelPicker';
import type { AcfunAccountState, BilibiliAccountState, Connection, ConnectionProfile, Connections, CoreBlock, InferenceMode, PartnerIdentity } from './types';

const props = defineProps<{
  host: LimitedHost;
  identity: PartnerIdentity;
  connection: Connection;
  bilibiliAccount?: BilibiliAccountState | null;
  acfunAccount?: AcfunAccountState | null;
  initialTab?: 'all' | 'profile' | 'bilibili' | 'acfun';
  catalog?: PetPortraitCatalog;
  fallbackAvatar: string;
  petError: string;
  busy: boolean;
}>();

const activeTab = ref<'all' | 'profile' | 'bilibili' | 'acfun'>(props.initialTab ?? 'all');
watch(() => props.initialTab, next => {
  if (next) activeTab.value = next;
});

const emit = defineEmits<{
  identityUpdated: [PartnerIdentity, CoreBlock[]];
  connectionUpdated: [Connection];
  bilibiliAccountUpdated: [BilibiliAccountState];
  acfunAccountUpdated: [AcfunAccountState];
  acfunPosted: [];
  refreshPets: [];
}>();

const defaultBiliAccount: BilibiliAccountState = {
  loggedIn: false, mid: null, uname: '', defaultFavId: null, favFolderName: '', favFolders: [],
  autoActions: { autoLike: false, autoFav: false, autoComment: false, autoReply: false, autoInboxReply: false, replyQuota: 2, minScore: 4 },
};
const defaultAcfunAccount: AcfunAccountState = {
  loggedIn: false, uid: null, uname: '', level: 0, banana: 0, bananaGold: 0,
  autoActions: { autoBanana: false, bananaCount: 1, autoComment: false, autoReply: false, autoPost: false, replyQuota: 2, minScore: 4 },
};

const name = ref(props.identity.name);
const personality = ref(props.identity.personality);
const examples = ref(props.identity.examples.map(e => ({ ...e })));
const avatarDraft = ref<PreparedAvatar | null | undefined>(undefined);
const avatarPending = ref(false);
const profileSaving = ref(false);
const profileMsg = ref('');
const profileErr = ref('');

// Connection state
const source = ref<'private' | 'shared'>(props.connection.source === 'shared' ? 'shared' : 'private');
const inferenceMode = ref<InferenceMode>(props.connection.inferenceMode === 'dsh' ? 'dsh' : 'api');
const profiles = ref<ConnectionProfile[]>([]);
const selectedId = ref<string | null>(null);
const creating = ref(false);
const connName = ref('');
const baseUrl = ref('');
const apiKey = ref('');
const model = ref('');
const connSaving = ref(false);
const connMsg = ref('');
const connErr = ref('');
const sharedModelsLoading = ref(false);
const sharedManualModel = ref('');

const sharedApiReady = computed(() => source.value === 'shared' && props.connection.sharedProvider === 'api' && Boolean(props.connection.sharedConfigured));
const sharedModelList = computed(() => {
  const list = props.connection.sharedModels ?? [];
  return props.connection.model && !list.includes(props.connection.model) ? [props.connection.model, ...list] : list;
});

async function loadSharedModels() {
  if (!sharedApiReady.value || sharedModelsLoading.value) return;
  sharedModelsLoading.value = true;
  connErr.value = '';
  try {
    const res = await props.host.callWorker<{ models: string[]; connection: Connection }>('partner.connection.shared.models', {});
    emit('connectionUpdated', res.connection);
    connMsg.value = res.models.length ? `已拉取 ${res.models.length} 个可用模型。` : '服务商未返回模型列表，可手动填写模型 ID。';
  } catch (cause) {
    connErr.value = errorMessage(cause);
  } finally {
    sharedModelsLoading.value = false;
  }
}

async function pickSharedModel(modelId: string) {
  const clean = modelId.trim();
  if (!clean || connSaving.value) return;
  connSaving.value = true;
  connErr.value = '';
  connMsg.value = '';
  try {
    const conn = await props.host.callWorker<Connection>('partner.connection.shared.model', { model: clean });
    emit('connectionUpdated', conn);
    sharedManualModel.value = '';
    connMsg.value = `虚拟伙伴已选用模型：${clean}`;
  } catch (cause) {
    connErr.value = errorMessage(cause);
  } finally {
    connSaving.value = false;
  }
}

const pickerProfileId = computed(() => (creating.value ? null : selectedId.value));
const { catalog: modelCatalog, models, custom, customOption, selection, refresh: refreshModels, readSaved } = useModelPicker(
  props.host, pickerProfileId, baseUrl, apiKey, model,
);

const currentAvatarPreview = computed(() =>
  avatarDraft.value === undefined ? props.identity.avatar : avatarDraft.value?.preview ?? null,
);

watch(() => props.identity, next => {
  name.value = next.name;
  personality.value = next.personality;
  examples.value = next.examples.map(e => ({ ...e }));
  avatarDraft.value = undefined;
});

async function saveIdentity() {
  if (profileSaving.value || avatarPending.value) return;
  profileSaving.value = true;
  profileErr.value = '';
  profileMsg.value = '';
  try {
    const cleanExamples = examples.value
      .map(e => ({ user: e.user.trim(), assistant: e.assistant.trim() }))
      .filter(e => e.user || e.assistant);
    const payload: Record<string, unknown> = {
      name: name.value.trim(),
      personality: personality.value.trim(),
      examples: cleanExamples,
    };
    if (avatarDraft.value !== undefined) {
      payload.avatarPixels = avatarDraft.value ? avatarDraft.value.pixels : null;
    }
    const res = await props.host.callWorker<{ identity: PartnerIdentity; coreBlocks: CoreBlock[] }>('partner.identity.save', payload);
    avatarDraft.value = undefined;
    emit('identityUpdated', res.identity, res.coreBlocks);
    profileMsg.value = '已保存伙伴设定与核心自我描述。';
  } catch (cause) {
    profileErr.value = errorMessage(cause);
  } finally {
    profileSaving.value = false;
  }
}

async function loadProfiles() {
  try {
    const data = await props.host.callWorker<Connections>('partner.connections', {});
    profiles.value = data.profiles;
    const active = data.profiles.find(p => p.id === data.activeId) ?? data.profiles[0] ?? null;
    if (active) {
      creating.value = false;
      selectLocal(active);
    } else {
      startCreateProfile();
    }
  } catch (cause) {
    connErr.value = errorMessage(cause);
  }
}

function selectLocal(p: ConnectionProfile) {
  selectedId.value = p.id;
  connName.value = p.name;
  baseUrl.value = p.baseUrl;
  model.value = p.model;
  apiKey.value = '';
  custom.value = false;
  void readSaved(false);
}

function startCreateProfile() {
  creating.value = true;
  selectedId.value = `api-${Date.now().toString(36)}`;
  connName.value = '';
  baseUrl.value = 'https://api.openai.com/v1';
  model.value = '';
  apiKey.value = '';
  custom.value = true;
}

async function changeSource(next: 'private' | 'shared') {
  if (connSaving.value) return;
  connSaving.value = true;
  connErr.value = '';
  connMsg.value = '';
  try {
    const conn = await props.host.callWorker<Connection>('partner.connection.source', { source: next });
    source.value = next;
    emit('connectionUpdated', conn);
    connMsg.value = next === 'shared' ? '已切换为跟随 OpenDesk 通用 AI 连接。' : '已切换为使用伙伴独立 API 配置。';
  } catch (cause) {
    connErr.value = errorMessage(cause);
  } finally {
    connSaving.value = false;
  }
}

async function changeInference(next: InferenceMode) {
  if (connSaving.value) return;
  connSaving.value = true;
  connErr.value = '';
  try {
    const conn = await props.host.callWorker<Connection>('partner.inference.set', { inferenceMode: next });
    inferenceMode.value = next;
    emit('connectionUpdated', conn);
    connMsg.value = `已切换推理引擎为 ${next === 'dsh' ? 'DeepSeek Harness' : 'API 直连'}。`;
  } catch (cause) {
    connErr.value = errorMessage(cause);
  } finally {
    connSaving.value = false;
  }
}

async function switchProfile(id: string) {
  const found = profiles.value.find(p => p.id === id);
  if (!found) return;
  creating.value = false;
  selectLocal(found);
  try {
    const res = await props.host.callWorker<Connections>('partner.connection.select', { id });
    profiles.value = res.profiles;
    const active = res.profiles.find(p => p.id === res.activeId);
    if (active) emit('connectionUpdated', { ...active, source: source.value, inferenceMode: inferenceMode.value });
  } catch (cause) {
    connErr.value = errorMessage(cause);
  }
}

async function saveProfile() {
  if (connSaving.value || !selectedId.value) return;
  connSaving.value = true;
  connErr.value = '';
  connMsg.value = '';
  try {
    const payload: Record<string, unknown> = {
      id: selectedId.value,
      create: creating.value,
      name: connName.value.trim() || '我的 API',
      baseUrl: baseUrl.value.trim(),
      model: model.value.trim(),
    };
    if (apiKey.value.trim()) payload.apiKey = apiKey.value.trim();
    const res = await props.host.callWorker<Connections>('partner.connection.upsert', payload);
    profiles.value = res.profiles;
    creating.value = false;
    apiKey.value = '';
    const active = res.profiles.find(p => p.id === res.activeId);
    if (active) {
      selectLocal(active);
      emit('connectionUpdated', { ...active, source: source.value, inferenceMode: inferenceMode.value });
    }
    connMsg.value = 'API 连接配置已保存。';
  } catch (cause) {
    connErr.value = errorMessage(cause);
  } finally {
    connSaving.value = false;
  }
}

onMounted(() => void loadProfiles());
</script>

<template>
  <section class="vp-page-scroll" aria-label="角色设定与模型连接">
    <div class="vp-page-inner">
      <header class="vp-page-head">
        <div>
          <h2><Settings2 :size="19" aria-hidden="true" />设定、模型与外部账号</h2>
          <p class="vp-muted">配置伙伴的身份性格与模型连接，以及 B 站 / AcFun（A 站）扫码或 Cookie 账号绑定。</p>
        </div>
      </header>

      <nav class="vp-filter-pills" aria-label="设定分类">
        <button type="button" class="vp-pill-btn" :aria-pressed="activeTab === 'all'" @click="activeTab = 'all'">全部</button>
        <button type="button" class="vp-pill-btn" :aria-pressed="activeTab === 'profile'" @click="activeTab = 'profile'">角色与模型</button>
        <button type="button" class="vp-pill-btn" :aria-pressed="activeTab === 'acfun'" @click="activeTab = 'acfun'">
          AcFun 账号 · {{ (acfunAccount ?? defaultAcfunAccount).loggedIn ? '已登录' : '未登录' }}
        </button>
        <button type="button" class="vp-pill-btn" :aria-pressed="activeTab === 'bilibili'" @click="activeTab = 'bilibili'">
          B 站账号 · {{ (bilibiliAccount ?? defaultBiliAccount).loggedIn ? '已登录' : '未登录' }}
        </button>
      </nav>

      <div v-if="activeTab === 'acfun' || activeTab === 'bilibili'" class="vp-settings-single">
        <AcfunAccountPanel
          v-if="activeTab === 'acfun'"
          :host="host"
          :account="acfunAccount ?? defaultAcfunAccount"
          @updated="emit('acfunAccountUpdated', $event)"
          @posted="emit('acfunPosted')"
        />
        <BilibiliAccountPanel
          v-else
          :host="host"
          :account="bilibiliAccount ?? defaultBiliAccount"
          @updated="emit('bilibiliAccountUpdated', $event)"
        />
      </div>

      <div v-if="activeTab === 'all' || activeTab === 'profile'" class="vp-settings-grid">
        <!-- Left column: Identity & Avatar -->
        <section class="vp-card vp-settings-col" aria-label="角色身份设定">
          <h3>角色身份与头像</h3>
          <div class="vp-avatar-row">
            <PartnerAvatar class="vp-avatar-lg" :name="name || identity.name" :src="currentAvatarPreview" :fallback="fallbackAvatar" />
            <div>
              <strong>{{ name || identity.name }}</strong>
              <p class="vp-muted">支持直接选取 OpenDesk 桌宠帧或上传本地图片裁剪为 96×96 透明圆形头像。</p>
            </div>
          </div>

          <PartnerAvatarEditor
            :busy="busy || profileSaving"
            :saved-avatar="identity.avatar"
            :draft="avatarDraft"
            :client="host.petPortraits"
            :catalog="catalog"
            :pet-error="petError"
            @edit="avatarDraft = $event"
            @pending="avatarPending = $event"
            @refresh="emit('refreshPets')"
          />

          <label class="vp-field">
            <span>伙伴名字</span>
            <input v-model="name" type="text" maxlength="32" aria-label="伙伴名字" :disabled="busy || profileSaving" />
          </label>
          <label class="vp-field">
            <span>性格与表达方式（同步至核心记忆块）</span>
            <textarea v-model="personality" rows="4" maxlength="1000" aria-label="性格设定" :disabled="busy || profileSaving" />
          </label>

          <div class="vp-examples-box">
            <div class="vp-section-head">
              <strong>语气示例（最多 3 组）</strong>
              <button
                v-if="examples.length < 3"
                type="button"
                class="vp-ghost-sm"
                @click="examples.push({ user: '', assistant: '' })"
              >+ 添加示例</button>
            </div>
            <div v-for="(ex, idx) in examples" :key="idx" class="vp-example-pair">
              <input v-model="ex.user" type="text" maxlength="240" placeholder="用户说…" />
              <input v-model="ex.assistant" type="text" maxlength="240" placeholder="伙伴答…" />
              <button type="button" class="vp-ghost-sm" @click="examples.splice(idx, 1)">移除</button>
            </div>
          </div>

          <p v-if="profileErr" class="vp-error-inline" role="alert">{{ profileErr }}</p>
          <p v-else-if="profileMsg" class="vp-notice-inline" role="status">{{ profileMsg }}</p>

          <button type="button" class="vp-btn-primary" :disabled="busy || profileSaving || avatarPending || !name.trim() || !personality.trim()" @click="saveIdentity">
            {{ profileSaving ? '保存中…' : '保存角色设定' }}
          </button>
        </section>

        <!-- Right column: Model Connection -->
        <section class="vp-card vp-settings-col" aria-label="模型连接设置">
          <h3>模型连接</h3>
          <div class="vp-trigger-seg" role="group" aria-label="连接来源">
            <button type="button" class="vp-seg-btn" :aria-pressed="source === 'shared'" :disabled="connSaving" @click="changeSource('shared')">跟随 OpenDesk 通用 AI</button>
            <button type="button" class="vp-seg-btn" :aria-pressed="source === 'private'" :disabled="connSaving" @click="changeSource('private')">伙伴独立配置</button>
          </div>

          <div v-if="source === 'shared'" class="vp-shared-box">
            <template v-if="sharedApiReady">
              <p><strong>通用 AI 地址：</strong>{{ connection.baseUrl }}</p>
              <div class="vp-field">
                <span>为虚拟伙伴选择模型</span>
                <div class="vp-inline-form">
                  <select
                    :value="connection.model"
                    aria-label="选择通用 AI 模型"
                    :disabled="connSaving || sharedModelsLoading"
                    @change="pickSharedModel(($event.target as HTMLSelectElement).value)"
                  >
                    <option value="" disabled>{{ sharedModelsLoading ? '正在拉取模型列表…' : '请选择模型' }}</option>
                    <option v-for="m in sharedModelList" :key="m" :value="m">{{ m }}</option>
                  </select>
                  <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="sharedModelsLoading" @click="loadSharedModels">
                    <RefreshCw :size="13" :class="{ 'vp-spin': sharedModelsLoading }" />拉取模型
                  </button>
                </div>
              </div>
              <div class="vp-inline-form">
                <input v-model="sharedManualModel" type="text" placeholder="或手动输入模型 ID…" aria-label="手动输入通用 AI 模型 ID" @keydown.enter.prevent="pickSharedModel(sharedManualModel)" />
                <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="connSaving || !sharedManualModel.trim()" @click="pickSharedModel(sharedManualModel)">使用此模型</button>
              </div>
            </template>
            <p v-else-if="connection.ready"><strong>当前就绪：</strong>{{ connection.model }}（{{ connection.sharedProvider || '通用 AI' }}）</p>
            <p v-else class="vp-error-inline">{{ connection.sourceError || '请前往 OpenDesk「设置 → 通用 AI」保存服务地址与 Key。' }}</p>
            <p class="vp-muted">在对话页面底部也可以随时拉取并切换模型，不同页签互不影响。</p>
          </div>

          <template v-else>
            <div class="vp-trigger-seg" role="group" aria-label="推理方式">
              <button type="button" class="vp-seg-btn" :aria-pressed="inferenceMode === 'api'" :disabled="connSaving" @click="changeInference('api')">API 直连</button>
              <button type="button" class="vp-seg-btn" :aria-pressed="inferenceMode === 'dsh'" :disabled="connSaving" @click="changeInference('dsh')">DSH 运行时</button>
            </div>

            <div class="vp-inline-form">
              <select
                v-if="profiles.length && !creating"
                :value="selectedId ?? ''"
                aria-label="选择已保存 API"
                @change="switchProfile(($event.target as HTMLSelectElement).value)"
              >
                <option v-for="p in profiles" :key="p.id" :value="p.id">{{ p.name }} · {{ p.model || '未选模型' }}</option>
              </select>
              <button type="button" class="vp-btn-outline vp-btn-sm" @click="startCreateProfile">+ 新增 API</button>
            </div>

            <label class="vp-field"><span>配置名称</span><input v-model="connName" type="text" maxlength="64" placeholder="例如 DeepSeek 官方" /></label>
            <label class="vp-field"><span>接口基础地址（Base URL）</span><input v-model="baseUrl" type="url" placeholder="https://api.openai.com/v1" /></label>
            <label class="vp-field"><span>API Key（本地 DPAPI 加密，留空保留原 Key）</span><input v-model="apiKey" type="password" autocomplete="off" placeholder="输入新密钥或留空保留原密钥" /></label>

            <div class="vp-field">
              <span>模型 ID</span>
              <div class="vp-inline-form">
                <select v-if="models.length && !custom" v-model="selection" aria-label="模型列表">
                  <option v-for="m in models" :key="m" :value="m">{{ m }}</option>
                  <option :value="customOption">{{ customOption }}</option>
                </select>
                <input v-else v-model="model" type="text" placeholder="例如 deepseek-chat / gpt-4o" aria-label="模型 ID" />
                <button type="button" class="vp-btn-outline vp-btn-sm" :disabled="modelCatalog.status === 'loading'" @click="refreshModels()">
                  <RefreshCw :size="13" :class="{ 'vp-spin': modelCatalog.status === 'loading' }" />拉取目录
                </button>
              </div>
              <small v-if="modelCatalog.status === 'failed'" class="vp-error-inline">{{ modelCatalog.error }}</small>
            </div>

            <button type="button" class="vp-btn-primary" :disabled="connSaving || !baseUrl.trim() || !model.trim()" @click="saveProfile">
              {{ connSaving ? '保存中…' : '保存独立 API 配置' }}
            </button>
          </template>

          <p v-if="connErr" class="vp-error-inline" role="alert">{{ connErr }}</p>
          <p v-else-if="connMsg" class="vp-notice-inline" role="status">{{ connMsg }}</p>
        </section>
      </div>

      <div v-if="activeTab === 'all'" class="vp-settings-grid">
        <BilibiliAccountPanel
          :host="host"
          :account="bilibiliAccount ?? defaultBiliAccount"
          @updated="emit('bilibiliAccountUpdated', $event)"
        />
        <AcfunAccountPanel
          :host="host"
          :account="acfunAccount ?? defaultAcfunAccount"
          @updated="emit('acfunAccountUpdated', $event)"
          @posted="emit('acfunPosted')"
        />
      </div>
    </div>
  </section>
</template>
