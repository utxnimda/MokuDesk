<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { errorMessage, type HostAdapter } from '../core/host';

type Provider = 'api' | 'cursor' | 'codex';
interface AISettings {
  provider: Provider; baseUrl: string; model: string; hasKey: boolean; configured: boolean;
  available: {cursor: boolean; codex: boolean};
  agentDirectories: {cursor: string; codex: string};
}
interface APITestResult {
  ok: boolean; baseUrl: string; modelCount: number; sampleModels: string[]; latencyMs: number;
}
const props = defineProps<{host: HostAdapter}>();
const current = ref<AISettings>();
const provider = ref<Provider>('api');
const baseUrl = ref('');
const key = ref('');
const directories = ref({cursor: '', codex: ''});
const busy = ref(false);
const testing = ref(false);
const error = ref('');
const feedback = ref('');
const testedSignature = ref('');
const lastProbe = ref<APITestResult | null>(null);
const canForceSave = ref(false);
const keepsKey = computed(() => current.value?.hasKey && baseUrl.value.trim() === current.value.baseUrl);
const apiSignature = computed(() => `${baseUrl.value.trim()}\0${key.value.trim() || (keepsKey.value ? '__saved__' : '')}`);
const isVerified = computed(() => provider.value === 'api' && !!testedSignature.value && testedSignature.value === apiSignature.value);
const canTest = computed(() => !!current.value && !busy.value && !testing.value && provider.value === 'api'
  && !!baseUrl.value.trim() && (!!key.value.trim() || keepsKey.value));
const canSave = computed(() => !!current.value && !busy.value && !testing.value && (provider.value !== 'api' ||
  (!!baseUrl.value.trim() && (!!key.value.trim() || keepsKey.value))));
watch(baseUrl, () => { key.value = ''; }, {flush: 'sync'});
watch([provider, baseUrl, key, directories], () => {
  feedback.value = '';
  error.value = '';
  canForceSave.value = false;
  if (testedSignature.value !== apiSignature.value) {
    testedSignature.value = '';
    lastProbe.value = null;
  }
}, {deep: true, flush: 'sync'});

function fill(value: AISettings) {
  current.value = value;
  provider.value = value.provider;
  baseUrl.value = value.baseUrl;
  directories.value = {...value.agentDirectories};
  key.value = '';
  testedSignature.value = '';
  lastProbe.value = null;
  canForceSave.value = false;
}
function formatProbe(probe: APITestResult): string {
  const sample = probe.sampleModels.length ? `（如 ${probe.sampleModels.slice(0, 3).join('、')}）` : '';
  return `耗时 ${probe.latencyMs}ms，检测到 ${probe.modelCount} 个可用模型${sample}`;
}
async function read() {
  if (!props.host.available || busy.value || testing.value) return;
  busy.value = true;
  error.value = '';
  feedback.value = '';
  try { fill(await props.host.callWorker<AISettings>('ai.settings.get', {})); }
  catch (cause) { error.value = errorMessage(cause); }
  finally { busy.value = false; }
}
async function probeApi(): Promise<APITestResult | null> {
  const sig = apiSignature.value;
  const params: Record<string, string> = {baseUrl: baseUrl.value.trim()};
  if (key.value.trim()) params.apiKey = key.value.trim();
  testing.value = true;
  error.value = '';
  feedback.value = '';
  canForceSave.value = false;
  try {
    const result = await props.host.callWorker<APITestResult>('ai.settings.test', params);
    testedSignature.value = sig;
    lastProbe.value = result;
    return result;
  } catch (cause) {
    testedSignature.value = '';
    lastProbe.value = null;
    canForceSave.value = true;
    error.value = `可用性检测未通过：${errorMessage(cause)}`;
    return null;
  } finally {
    testing.value = false;
  }
}
async function testConnection() {
  if (!canTest.value) return;
  const probe = await probeApi();
  if (probe) {
    feedback.value = `API Key 可用（${formatProbe(probe)}）。`;
  }
}
async function save(skipVerify = false) {
  if (!canSave.value) return;
  let probe = lastProbe.value;
  if (provider.value === 'api' && !skipVerify && !isVerified.value) {
    probe = await probeApi();
    if (!probe) return;
  }
  busy.value = true;
  error.value = '';
  feedback.value = '';
  canForceSave.value = false;
  const params: Record<string, string> = {provider: provider.value};
  if (provider.value === 'api') {
    params.baseUrl = baseUrl.value.trim();
    if (key.value.trim()) params.apiKey = key.value.trim();
  } else params.directory = directories.value[provider.value].trim();
  try {
    const result = await props.host.callWorker<AISettings>('ai.settings.save', params);
    current.value = result;
    if (result.provider === 'api') {
      baseUrl.value = result.baseUrl;
      key.value = '';
      if (probe) {
        testedSignature.value = apiSignature.value;
        lastProbe.value = probe;
      }
    } else directories.value[result.provider] = result.agentDirectories[result.provider];
    if (result.configured) {
      if (result.provider === 'api') {
        feedback.value = probe
          ? `连接可用（${formatProbe(probe)}），通用 AI 连接已保存。具体使用的模型可在各页签内拉取并自行选择。`
          : '通用 AI 连接已保存（已跳过可用性检测）。具体使用的模型可在各页签内拉取并自行选择。';
      } else {
        feedback.value = '通用 AI 连接已保存。';
      }
    } else {
      feedback.value = '连接选择已保存，客户端尚不可用。请核对安装目录。';
    }
  } catch (cause) { error.value = errorMessage(cause); }
  finally { busy.value = false; }
}
onMounted(read);
</script>

<template>
  <section class="panel ai-settings">
    <div class="panel-heading"><h3>通用 AI</h3><button v-if="host.available" class="button button-secondary button-small" :disabled="busy || testing" @click="read">重新读取</button></div>
    <p class="panel-description">使用通用 AI 的页签共用此连接。这里只需配置服务地址与凭据，保存时会自动检测 API Key 可用性；具体模型在实际使用的页签中按需拉取并选择。</p>
    <p v-if="!host.available" class="inline-note">请在 MokuDesk 桌面应用中配置模型连接。</p>
    <p v-else-if="busy && !current" role="status">正在读取连接…</p>
    <form v-if="current" @submit.prevent="save(false)">
      <label>连接方式<select v-model="provider" :disabled="busy || testing"><option value="api">OpenAI 兼容 API</option><option value="cursor">Cursor ACP</option><option value="codex">Codex ACP</option></select></label>
      <template v-if="provider === 'api'">
        <label>API 基础地址<input v-model="baseUrl" type="url" required :disabled="busy || testing" placeholder="https://api.openai.com/v1" spellcheck="false" /></label>
        <label>API Key<input v-model="key" type="password" autocomplete="new-password" maxlength="8192" :required="!keepsKey" :disabled="busy || testing" :placeholder="keepsKey ? '已保存，留空沿用' : '填写此地址的密钥'" /></label>
        <p class="inline-note">模型 ID 不在此处写死；保存前会自动检测当前地址与 Key 的可用性，保存后在使用页签内拉取可用模型并自行选择。</p>
      </template>
      <template v-else>
        <label>客户端安装目录<input v-model="directories[provider]" :disabled="busy || testing" placeholder="留空自动查找，或输入本机绝对目录" spellcheck="false" /></label>
        <p class="inline-note">{{ directories[provider] !== current.agentDirectories[provider] ? '保存时检查新的安装目录。' : current.available[provider] ? '已找到本机客户端。首次使用前请在客户端完成登录。' : '未找到客户端。请先安装并登录，或填写已有客户端的安装目录。' }}</p>
      </template>
      <div class="ai-actions">
        <button class="button button-primary" type="submit" :disabled="!canSave">{{ testing ? '正在检测…' : busy ? '正在保存…' : '保存 AI 连接' }}</button>
        <button v-if="provider === 'api'" class="button button-secondary" type="button" :disabled="!canTest" @click="testConnection">{{ testing ? '检测中…' : '检测可用性' }}</button>
        <button v-if="provider === 'api' && canForceSave" class="button button-secondary" type="button" :disabled="!canSave" @click="save(true)">跳过检测仍要保存</button>
      </div>
    </form>
    <p v-if="error" class="alert alert-error" role="alert">{{ error }}</p>
    <p v-if="feedback" class="alert alert-success" role="status">{{ feedback }}</p>
  </section>
</template>

<style scoped>
.ai-settings form { max-width: 520px; display: grid; gap: 12px; }
.ai-settings label { display: grid; gap: 6px; font-weight: 550; }
.ai-settings :is(input, select) { width: 100%; padding: 8px 10px; font: inherit; font-weight: 400; color: var(--text); border: 1px solid var(--control-border); border-radius: 6px; background: var(--surface-soft); }
.ai-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
</style>
