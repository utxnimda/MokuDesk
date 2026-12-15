<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { errorMessage, type HostAdapter } from '../core/host';
import LumenSelect from './LumenSelect.vue';

type Provider = 'api' | 'cursor' | 'codex';
interface AISettings {
  provider: Provider; baseUrl: string; model: string; hasKey: boolean; configured: boolean;
  proxyUrl?: string;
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
const proxyMode = ref<'direct' | 'manual'>('direct');
const proxyAddress = ref('');
const proxyRejected = ref('');
const directories = ref({cursor: '', codex: ''});
const busy = ref(false);
const testing = ref(false);
const error = ref('');
const feedback = ref('');
const lastProbe = ref<APITestResult | null>(null);
const canForceSave = ref(false);
const keepsKey = computed(() => current.value?.hasKey && baseUrl.value.trim() === current.value.baseUrl);
const proxyError = computed(() => {
  if (provider.value !== 'api' || proxyMode.value === 'direct') return '';
  const address = proxyAddress.value;
  if (!address.trim()) return '请填写代理地址，或选择直连。';
  if (address.includes('@')) return '仅支持免认证代理，请移除用户名和密码。';
  const match = /^(?:http|socks5):\/\/(\[[0-9a-f:.]+\]|[a-z0-9.-]+):(\d{1,5})\/?$/i.exec(address);
  if (!match) return '请填写 http://主机:端口 或 socks5://主机:端口，不含空格或路径。';
  if (Number(match[2]) < 1 || Number(match[2]) > 65535) return '代理端口应在 1 到 65535 之间。';
  const host = match[1];
  if (host.startsWith('[') || /^[\d.]+$/.test(host)) {
    try {
      const parsed = new URL('http://' + host);
      if (!host.startsWith('[') && parsed.hostname !== host) return '请填写完整的 IPv4 地址。';
    } catch { return '请检查代理 IP，IPv6 地址需用方括号括起。'; }
  } else if (host.length > 253 || host.split('.').some(part => !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(part))) {
    return '请检查代理主机名。';
  }
  return proxyRejected.value;
});
const canSave = computed(() => !!current.value && !busy.value && !testing.value && (provider.value !== 'api' ||
  (!!baseUrl.value.trim() && (!!key.value.trim() || keepsKey.value) && !proxyError.value)));
const canTest = computed(() => provider.value === 'api' && canSave.value);
let formRevision = 0;
watch(baseUrl, () => { key.value = ''; }, {flush: 'sync'});
watch([provider, baseUrl, key, directories, proxyMode, proxyAddress], () => {
  formRevision++;
  feedback.value = '';
  error.value = '';
  proxyRejected.value = '';
  canForceSave.value = false;
  lastProbe.value = null;
}, {deep: true, flush: 'sync'});

function fillProxy(url = '') {
  proxyMode.value = url ? 'manual' : 'direct';
  proxyAddress.value = url;
}
function fill(value: AISettings) {
  current.value = value;
  provider.value = value.provider;
  baseUrl.value = value.baseUrl;
  fillProxy(value.proxyUrl);
  directories.value = {...value.agentDirectories};
  key.value = '';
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
function apiParams() {
  const params: Record<string, string> = {
    baseUrl: baseUrl.value.trim(),
    proxyUrl: proxyMode.value === 'manual' ? proxyAddress.value : '',
  };
  if (key.value.trim()) params.apiKey = key.value.trim();
  return params;
}
function invalidProxy(message: string) {
  if (proxyMode.value !== 'manual' || !message.startsWith('INVALID_PROXY:')) return false;
  proxyRejected.value = message.slice('INVALID_PROXY:'.length).trim() || '请检查代理地址。';
  return true;
}
async function probeApi(): Promise<APITestResult | null> {
  const revision = formRevision;
  testing.value = true;
  error.value = '';
  feedback.value = '';
  canForceSave.value = false;
  try {
    const result = await props.host.callWorker<APITestResult>('ai.settings.test', apiParams());
    if (revision !== formRevision) return null;
    lastProbe.value = result;
    return result;
  } catch (cause) {
    if (revision !== formRevision) return null;
    lastProbe.value = null;
    const message = errorMessage(cause);
    if (invalidProxy(message)) return null;
    canForceSave.value = true;
    error.value = `可用性检测未通过：${message.replace(/^API_PROXY:\s*/, '')}`;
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
  if (!canSave.value || (skipVerify && !canForceSave.value)) return;
  let probe = lastProbe.value;
  if (provider.value === 'api' && !skipVerify && !probe) {
    probe = await probeApi();
    if (!probe) return;
  }
  busy.value = true;
  error.value = '';
  feedback.value = '';
  canForceSave.value = false;
  const params = provider.value === 'api'
    ? {provider: provider.value, ...apiParams()}
    : {provider: provider.value, directory: directories.value[provider.value].trim()};
  try {
    const result = await props.host.callWorker<AISettings>('ai.settings.save', params);
    current.value = result;
    if (result.provider === 'api') {
      baseUrl.value = result.baseUrl;
      fillProxy(result.proxyUrl);
      key.value = '';
      lastProbe.value = probe;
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
  } catch (cause) {
    const message = errorMessage(cause);
    if (!invalidProxy(message)) error.value = message;
  }
  finally { busy.value = false; }
}
onMounted(read);
</script>

<template>
  <section class="panel ai-settings">
    <div class="panel-heading"><h3>通用 AI</h3><button v-if="host.available" class="button button-secondary button-small" :disabled="busy || testing" @click="read">重新读取</button></div>
    <p class="panel-description">使用通用 AI 的页签共用此连接，模型在各页签中选择。</p>
    <p v-if="!host.available" class="inline-note">请在 MokuDesk 桌面应用中配置模型连接。</p>
    <p v-else-if="busy && !current" role="status">正在读取连接…</p>
    <form v-if="current" @submit.prevent="save(false)">
      <label>连接方式<LumenSelect :model-value="provider" :options="[{ value: 'api', label: 'OpenAI 兼容 API' }, { value: 'cursor', label: 'Cursor ACP' }, { value: 'codex', label: 'Codex ACP' }]" aria-label="连接方式" :disabled="busy || testing" @update:model-value="provider = $event as 'api' | 'cursor' | 'codex'" /></label>
      <template v-if="provider === 'api'">
        <label>API 基础地址<input v-model="baseUrl" type="url" required :disabled="busy || testing" placeholder="https://api.openai.com/v1" spellcheck="false" /></label>
        <label>API Key<input v-model="key" type="password" autocomplete="new-password" maxlength="8192" :required="!keepsKey" :disabled="busy || testing" :placeholder="keepsKey ? '已保存，留空沿用' : '填写此地址的密钥'" /></label>
        <div class="proxy-row">
          <label>网络代理
            <LumenSelect :model-value="proxyMode" :options="[{ value: 'direct', label: '直连' }, { value: 'manual', label: '手动代理' }]" aria-label="网络代理" :disabled="busy || testing" @update:model-value="proxyMode = $event as 'direct' | 'manual'" />
          </label>
          <label v-if="proxyMode === 'manual'">代理地址
            <input v-model="proxyAddress" inputmode="url" required autocomplete="off" spellcheck="false"
              placeholder="http://127.0.0.1:7890" :disabled="busy || testing" :aria-invalid="!!proxyError"
              :aria-describedby="proxyError ? 'ai-proxy-error ai-proxy-tip' : 'ai-proxy-tip'" />
          </label>
        </div>
        <p v-if="proxyError" id="ai-proxy-error" class="inline-note proxy-error" role="alert">{{ proxyError }}</p>
        <p v-if="proxyMode === 'manual'" id="ai-proxy-tip" class="inline-note">支持免认证 HTTP 或 SOCKS5 代理（如 socks5://127.0.0.1:1080）。仅通用 AI 的远程 HTTPS 请求走代理，本机回环地址始终直连。旧版插件无法读取代理设置，请先更新插件。</p>
        <p class="inline-note">保存前会自动检测连接和 API Key。</p>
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
.ai-settings label { display: grid; min-width: 0; gap: 6px; font-weight: 550; }
.ai-settings :is(input, select) { width: 100%; min-width: 0; padding: 8px 10px; font: inherit; font-weight: 400; color: var(--text); border: 1px solid var(--control-border); border-radius: 6px; background: var(--surface-soft); }
.proxy-row { display: flex; flex-wrap: wrap; gap: 12px; }
.proxy-row label { flex: 1 1 124px; }
.proxy-row label + label { flex: 3 1 252px; }
.ai-settings .proxy-error { color: var(--error-text); }
.ai-settings input[aria-invalid="true"] { border-color: var(--error-text); }
.ai-settings .inline-note { overflow-wrap: anywhere; }
.ai-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
</style>
