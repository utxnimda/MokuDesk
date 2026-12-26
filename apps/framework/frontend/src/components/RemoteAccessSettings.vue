<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { Check, Cloud, Copy, Download, Globe, LoaderCircle, QrCode, RefreshCw, Save, ShieldAlert, Smartphone, Trash2, Wifi } from '@lucide/vue';
import { errorMessage, type HostAdapter } from '../core/host';
import {
  allocateWebAppPorts,
  buildTailscaleServeCommands,
  type MobileModuleSummary,
  type RemotePairingTicket,
  type RemoteStatusResponse,
  type RemoteTransportMode,
  type WebAppPortMapping,
} from '../core/remote';
import { qrSvgPath } from '../core/qrcode';

const props = defineProps<{ host: HostAdapter }>();

const loading = ref(false);
const saving = ref(false);
const installingCf = ref(false);
const pairing = ref(false);
const revokingId = ref('');
const error = ref('');
const notice = ref('');
const copiedCommands = ref(false);
const copiedPairUrl = ref(false);

const status = ref<RemoteStatusResponse | null>(null);
const enabledDraft = ref(false);
const transportDraft = ref<RemoteTransportMode>('cloudflared');
const lanDraft = ref('');
const tailscaleDraft = ref('');
const mainPortDraft = ref(17443);
const allowedDraft = ref<Record<string, boolean>>({});
const webappPortsDraft = ref<Record<string, WebAppPortMapping>>({});
const busy = computed(() => loading.value || saving.value || installingCf.value || pairing.value || !!revokingId.value);
const canApply = computed(() => props.host.available && !!status.value && !busy.value);
const runtimeLabel = computed(() => {
  if (loading.value) return '正在读取状态…';
  if (!status.value) return '状态不可用';
  const { config, runtime } = status.value;
  if (runtime.running && runtime.publicUrl) return `在线 · ${runtime.publicUrl}`;
  return config.enabled || runtime.running ? '连接未就绪' : '已关闭';
});

// Status-only requests also return the last saved configuration. Keep pending edits until save succeeds.
let draftEdited = false;
watch(
  [enabledDraft, transportDraft, lanDraft, tailscaleDraft, mainPortDraft, allowedDraft, webappPortsDraft],
  () => { draftEdited = true; },
  { flush: 'sync' },
);

const ticket = ref<RemotePairingTicket | null>(null);
const ticketSecondsLeft = ref(0);
let countdownTimer: ReturnType<typeof setInterval> | null = null;
let disposed = false;

function clearTicket() {
  ticket.value = null;
  ticketSecondsLeft.value = 0;
  copiedPairUrl.value = false;
  if (countdownTimer !== null) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function applyStatus(data: RemoteStatusResponse, saved = false) {
  if (!data.config.enabled || !data.runtime.running || data.runtime.publicUrl !== status.value?.runtime.publicUrl) {
    clearTicket();
  }
  status.value = data;
  if (!saved && draftEdited) return;
  enabledDraft.value = data.config.enabled;
  transportDraft.value = data.config.transportMode || 'cloudflared';
  lanDraft.value = data.config.lanHost || data.lanDetected || '';
  tailscaleDraft.value = data.config.tailscaleHost || data.tailscaleDetected || '';
  mainPortDraft.value = data.config.mainPort;
  allowedDraft.value = { ...data.config.allowedModules };
  const ports: Record<string, WebAppPortMapping> = {};
  for (const [k, v] of Object.entries(data.config.webappPorts)) {
    ports[k] = { localPort: v.localPort, publicPort: v.publicPort };
  }
  webappPortsDraft.value = ports;
  draftEdited = false;
}

async function refresh() {
  if (!props.host.available || busy.value || !props.host.getRemoteStatus) return;
  loading.value = true;
  error.value = '';
  notice.value = '';
  try {
    applyStatus(await props.host.getRemoteStatus());
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    loading.value = false;
  }
}

function toggleModule(mod: MobileModuleSummary, checked: boolean) {
  allowedDraft.value = { ...allowedDraft.value, [mod.id]: checked };
  if (checked && mod.mode === 'webapp-proxy' && !webappPortsDraft.value[mod.id]) {
    const next = allocateWebAppPorts(mainPortDraft.value, webappPortsDraft.value);
    webappPortsDraft.value = { ...webappPortsDraft.value, [mod.id]: next };
  }
}

function updateWebAppPort(id: string, field: 'localPort' | 'publicPort', raw: string) {
  const num = Number.parseInt(raw, 10);
  if (!Number.isFinite(num)) return;
  const cur = webappPortsDraft.value[id] ?? allocateWebAppPorts(mainPortDraft.value, webappPortsDraft.value);
  webappPortsDraft.value = { ...webappPortsDraft.value, [id]: { ...cur, [field]: num } };
}

async function downloadCloudflared() {
  if (!canApply.value || !props.host.installRemoteCloudflared) return;
  installingCf.value = true;
  error.value = '';
  notice.value = '正在从 GitHub 下载官方 cloudflared 并做 SHA-256 验签…';
  try {
    const next = await props.host.installRemoteCloudflared();
    applyStatus(next);
    notice.value = `官方 cloudflared v${next.cloudflared.version} 已验证安装完成，现在可以开启开关一键启动隧道！`;
  } catch (e) {
    notice.value = '';
    error.value = errorMessage(e);
  } finally {
    installingCf.value = false;
  }
}

async function save() {
  if (!canApply.value || !props.host.saveRemoteConfig) return;
  saving.value = true;
  error.value = '';
  notice.value = enabledDraft.value && transportDraft.value === 'cloudflared'
    ? '正在启动本地网关并建立 Cloudflare HTTPS 隧道（通常 3–5 秒）…'
    : '';
  try {
    const cleanPorts: Record<string, WebAppPortMapping> = {};
    for (const mod of status.value?.eligibleModules ?? []) {
      if (mod.mode === 'webapp-proxy' && allowedDraft.value[mod.id]) {
        cleanPorts[mod.id] = webappPortsDraft.value[mod.id]
          ?? allocateWebAppPorts(mainPortDraft.value, cleanPorts);
      }
    }
    const next = await props.host.saveRemoteConfig({
      enabled: enabledDraft.value,
      transportMode: transportDraft.value,
      lanHost: lanDraft.value.trim(),
      tailscaleHost: tailscaleDraft.value.trim(),
      mainPort: Number(mainPortDraft.value) || 17443,
      allowedModules: allowedDraft.value,
      webappPorts: cleanPorts,
    });
    applyStatus(next, true);
    if (!next.config.enabled) {
      notice.value = '手机远程访问已关闭，所有本地监听端口与隧道进程已安全回收。';
    } else if (next.runtime.running && next.runtime.publicUrl) {
      notice.value = `远程隧道已就绪：${next.runtime.publicUrl}，现在可点击下方「生成配对二维码」扫码直连！`;
    } else {
      notice.value = '设置已保存，请检查上方状态提示。';
    }
  } catch (e) {
    notice.value = '';
    error.value = errorMessage(e);
  } finally {
    saving.value = false;
  }
}

async function generateTicket() {
  if (!canGenerateQr.value || !props.host.createRemotePairTicket) return;
  pairing.value = true;
  error.value = '';
  try {
    const created = await props.host.createRemotePairTicket();
    if (disposed) return;
    clearTicket();
    ticket.value = created;
    ticketSecondsLeft.value = created.expiresInSeconds;
    const expiresAt = Date.now() + created.expiresInSeconds * 1000;
    countdownTimer = setInterval(() => {
      ticketSecondsLeft.value = Math.ceil((expiresAt - Date.now()) / 1000);
      if (ticketSecondsLeft.value <= 0) clearTicket();
    }, 1000);
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    pairing.value = false;
  }
}

async function revoke(deviceId: string) {
  if (!canApply.value || !props.host.revokeRemoteDevice) return;
  revokingId.value = deviceId;
  error.value = '';
  notice.value = '';
  try {
    applyStatus(await props.host.revokeRemoteDevice(deviceId));
    notice.value = '已撤销该设备的远程访问权限。';
  } catch (e) {
    error.value = errorMessage(e);
  } finally {
    revokingId.value = '';
  }
}

const serveCommands = computed(() =>
  buildTailscaleServeCommands(
    Number(mainPortDraft.value) || 17443,
    allowedDraft.value,
    webappPortsDraft.value,
  ),
);

const qrData = computed(() => {
  if (!ticket.value) return null;
  try {
    return qrSvgPath(ticket.value.url);
  } catch {
    return null;
  }
});

const activeDevices = computed(() =>
  (status.value?.config.devices ?? []).filter((d) => !d.revoked),
);

const canGenerateQr = computed(() =>
  Boolean(canApply.value && status.value?.config.enabled && status.value.runtime.running && status.value.runtime.publicUrl),
);

async function copyText(text: string, target: 'cmd' | 'url') {
  try {
    await navigator.clipboard.writeText(text);
    if (target === 'cmd') {
      copiedCommands.value = true;
      setTimeout(() => { copiedCommands.value = false; }, 1800);
    } else {
      copiedPairUrl.value = true;
      setTimeout(() => { copiedPairUrl.value = false; }, 1800);
    }
  } catch {
    error.value = '无法写入剪贴板，请手动复制文本。';
  }
}

function formatTime(ms: number) {
  if (!ms) return '未知';
  return new Date(ms).toLocaleString();
}

function modeLabel(mode: MobileModuleSummary['mode']) {
  if (mode === 'dedicated') return '手机专用界面';
  if (mode === 'responsive') return '自适应界面';
  return 'Web App 独立隧道反代';
}

onMounted(() => { void refresh(); });
onUnmounted(() => {
  disposed = true;
  clearTicket();
});
</script>

<template>
  <section class="panel remote-settings">
    <div class="panel-heading">
      <div class="panel-title">
        <Smartphone :size="17" />
        <h3>手机远程访问（iOS 优先 · 一键扫码）</h3>
      </div>
      <div class="remote-actions-bar">
        <span class="remote-pill" :class="{ active: status?.runtime.running && status?.runtime.publicUrl }">
          {{ runtimeLabel }}
        </span>
        <button type="button" class="button button-secondary button-small" :disabled="busy || !host.available" @click="refresh">
          <RefreshCw :size="13" :class="{ spinning: loading }" />刷新
        </button>
      </div>
    </div>

    <p class="panel-description">
      默认完全关闭。所有 AI 密钥、本地代理与 SQLite 记忆始终保留在本台电脑，手机端仅作为轻量远程控制台使用；随时可一键撤销已配对设备。
    </p>

    <div v-if="error" class="remote-alert error"><ShieldAlert :size="15" /><span>{{ error }}</span></div>
    <div v-else-if="status?.runtime.lastError" class="remote-alert error"><ShieldAlert :size="15" /><span>{{ status.runtime.lastError }}</span></div>
    <div v-if="notice" class="remote-alert info"><Check :size="15" /><span>{{ notice }}</span></div>

    <div class="remote-block" style="margin-top:0;border-top:0;padding-top:0">
      <h4>1. 选择连接通道</h4>
      <div class="remote-mode-grid">
        <button
          type="button"
          class="remote-mode-card"
          :class="{ selected: transportDraft === 'cloudflared' }"
          :disabled="!canApply"
          @click="transportDraft = 'cloudflared'"
        >
          <div class="remote-mode-title"><Cloud :size="16" /><strong>一键云端隧道（同 T3 原理 · 推荐）</strong></div>
          <small>复用官方 cloudflared 纯出站 HTTPS 443，免 VPN、免账号、免敲命令，支持 5G 外网直接扫码。</small>
        </button>
        <button
          type="button"
          class="remote-mode-card"
          :class="{ selected: transportDraft === 'lan' }"
          :disabled="!canApply"
          @click="transportDraft = 'lan'"
        >
          <div class="remote-mode-title"><Wifi :size="16" /><strong>局域网直连（同 Wi-Fi / 热点）</strong></div>
          <small>零第三方软件、不走外网，手机与电脑在同一局域网内扫码秒连。</small>
        </button>
        <button
          type="button"
          class="remote-mode-card"
          :class="{ selected: transportDraft === 'tailscale' }"
          :disabled="!canApply"
          @click="transportDraft = 'tailscale'"
        >
          <div class="remote-mode-title"><Globe :size="16" /><strong>Tailscale HTTPS</strong></div>
          <small>绑定本机回环配合 <code>tailscale serve</code> 私有组网使用。</small>
        </button>
      </div>
    </div>

    <!-- Cloudflared tool status -->
    <div v-if="status && transportDraft === 'cloudflared'" class="remote-cf-bar">
      <div>
        <strong>Cloudflare Tunnel 引擎（cloudflared {{ status.cloudflared.version }}）</strong>
        <small v-if="status?.cloudflared.installed">已就绪并校验通过：<code>{{ status.cloudflared.path }}</code></small>
        <small v-else>尚未安装。点击右侧按钮从 GitHub 官方 Release 下载并做 SHA-256 验签（仅存于应用数据目录，不修改系统 PATH）。</small>
      </div>
      <button
        v-if="!status?.cloudflared.installed"
        type="button"
        class="button button-primary button-small"
        :disabled="!canApply"
        @click="downloadCloudflared"
      >
        <LoaderCircle v-if="installingCf" :size="14" class="spinning" />
        <Download v-else :size="14" />
        {{ installingCf ? '正在下载并校验…' : '一键下载官方 cloudflared' }}
      </button>
      <span v-else class="remote-pill active">已就绪</span>
    </div>

    <!-- LAN host field -->
    <div v-if="transportDraft === 'lan'" class="remote-grid">
      <div class="remote-field">
        <label for="remote-lan-host"><strong>本机局域网 IPv4 地址</strong></label>
        <small>手机与电脑需处于同一 Wi-Fi 或手机热点；Windows 防火墙首次弹窗请允许私有网络访问。</small>
        <div class="remote-input-row">
          <input
            id="remote-lan-host"
            v-model="lanDraft"
            type="text"
            class="settings-text-input"
            placeholder="例如 192.168.1.100"
            :disabled="!canApply"
          />
          <button
            v-if="status?.lanDetected"
            type="button"
            class="button button-secondary button-small"
            :disabled="!canApply"
            @click="lanDraft = status.lanDetected"
          >
            使用检测值 ({{ status.lanDetected }})
          </button>
        </div>
      </div>
      <div class="remote-field">
        <label for="remote-main-port"><strong>网关端口</strong></label>
        <small>默认 17443（范围 1024–65535）。</small>
        <input id="remote-main-port" v-model.number="mainPortDraft" type="number" min="1024" max="65535" class="settings-text-input remote-port-input" :disabled="!canApply" />
      </div>
    </div>

    <!-- Tailscale host field -->
    <div v-if="transportDraft === 'tailscale'" class="remote-grid">
      <div class="remote-field">
        <label for="remote-ts-host"><strong>Tailscale MagicDNS 域名</strong></label>
        <small>填写不含 <code>https://</code> 的主机名，例如 <code>my-pc.tail1234.ts.net</code>。</small>
        <div class="remote-input-row">
          <input
            id="remote-ts-host"
            v-model="tailscaleDraft"
            type="text"
            class="settings-text-input"
            placeholder="my-pc.tailnet.ts.net"
            :disabled="!canApply"
          />
          <button
            v-if="status?.tailscaleDetected"
            type="button"
            class="button button-secondary button-small"
            :disabled="!canApply"
            @click="tailscaleDraft = status.tailscaleDetected"
          >
            填入本机检测值
          </button>
        </div>
      </div>
      <div class="remote-field">
        <label for="remote-main-port-ts"><strong>主网关本机端口（127.0.0.1）</strong></label>
        <small>供 Tailscale Serve 映射到 HTTPS 443 端口。</small>
        <input id="remote-main-port-ts" v-model.number="mainPortDraft" type="number" min="1024" max="65535" class="settings-text-input remote-port-input" :disabled="!canApply" />
      </div>
    </div>

    <label class="setting-row">
      <span>
        <strong>2. 开启手机远程访问</strong>
        <small>关闭后自动停止所有监听端口并回收受管隧道进程。</small>
      </span>
      <input v-model="enabledDraft" class="switch" type="checkbox" :disabled="!canApply" />
    </label>

    <div class="remote-block">
      <h4>3. 允许手机访问的功能模块</h4>
      <p class="inline-note">仅显示已启用且在 <code>manifest.json</code> 中显式声明支持手机版的插件；未勾选模块默认拒绝访问。</p>
      <div v-if="status?.eligibleModules.length" class="remote-module-list">
        <div v-for="mod in status.eligibleModules" :key="mod.id" class="remote-module-card">
          <label class="remote-module-head">
            <span>
              <strong>{{ mod.label }}</strong>
              <small><code>{{ mod.id }}</code> · v{{ mod.version }} · {{ modeLabel(mod.mode) }}</small>
            </span>
            <input
              class="switch"
              type="checkbox"
              :checked="Boolean(allowedDraft[mod.id])"
              :disabled="!canApply"
              @change="toggleModule(mod, ($event.target as HTMLInputElement).checked)"
            />
          </label>
          <div v-if="mod.mode === 'webapp-proxy' && allowedDraft[mod.id] && transportDraft === 'tailscale'" class="remote-webapp-ports">
            <label>
              本机回环端口
              <input
                type="number"
                min="1024"
                max="65535"
                class="settings-text-input remote-port-mini"
                :value="webappPortsDraft[mod.id]?.localPort ?? ''"
                :disabled="!canApply"
                @input="updateWebAppPort(mod.id, 'localPort', ($event.target as HTMLInputElement).value)"
              />
            </label>
            <label>
              Tailscale HTTPS 端口
              <input
                type="number"
                min="1024"
                max="65535"
                class="settings-text-input remote-port-mini"
                :value="webappPortsDraft[mod.id]?.publicPort ?? ''"
                :disabled="!canApply"
                @input="updateWebAppPort(mod.id, 'publicPort', ($event.target as HTMLInputElement).value)"
              />
            </label>
          </div>
        </div>
      </div>
      <p v-else-if="status" class="inline-note">当前尚未安装或启用声明了 <code>mobile.supported: true</code> 的插件包。</p>
    </div>

    <div class="remote-save-row">
      <button type="button" class="button button-primary" :disabled="!canApply" @click="save">
        <LoaderCircle v-if="saving" :size="14" class="spinning" />
        <Save v-else :size="14" />
        {{ saving ? '正在启动并重载网关…' : '保存并应用远程设置' }}
      </button>
    </div>

    <div v-if="transportDraft === 'tailscale'" class="remote-block">
      <div class="remote-subhead">
        <div>
          <h4>Tailscale Serve 配置命令</h4>
          <p class="inline-note">仅 Tailscale 模式需要在本机 PowerShell 执行一次以下映射命令。</p>
        </div>
        <button type="button" class="button button-secondary button-small" @click="copyText(serveCommands.join('\n'), 'cmd')">
          <Check v-if="copiedCommands" :size="13" />
          <Copy v-else :size="13" />
          {{ copiedCommands ? '已复制' : '复制命令' }}
        </button>
      </div>
      <pre class="remote-code"><code>{{ serveCommands.join('\n') }}</code></pre>
    </div>

    <div class="remote-block">
      <div class="remote-subhead">
        <div>
          <h4>4. 手机扫码配对（iPhone Safari 一扫即连）</h4>
          <p class="inline-note">配对码仅可使用一次，120 秒后失效。配对后仅可访问已授权的功能模块。</p>
        </div>
        <button
          type="button"
          class="button button-primary button-small"
          :disabled="!canGenerateQr"
          @click="generateTicket"
        >
          <QrCode :size="14" />
          {{ pairing ? '生成中…' : '生成配对二维码' }}
        </button>
      </div>

      <div v-if="ticket" class="remote-qr-box">
        <div v-if="qrData" class="remote-qr-frame">
          <svg :viewBox="qrData.viewBox" width="176" height="176" role="img" aria-label="手机配对二维码">
            <rect width="100%" height="100%" fill="#ffffff" />
            <path :d="qrData.path" fill="#0f172a" />
          </svg>
        </div>
        <div class="remote-qr-meta">
          <strong>{{ qrData ? '请使用 iPhone 相机扫码打开' : '二维码生成失败，请复制链接到手机打开' }}（剩余 {{ ticketSecondsLeft }} 秒）</strong>
          <small>打开后点 Safari 底部「分享 → 添加到主屏幕」即可像原生 App 一样使用。</small>
          <div class="remote-input-row">
            <code class="remote-url-preview">{{ ticket.url }}</code>
            <button type="button" class="button button-secondary button-small" @click="copyText(ticket.url, 'url')">
              <Check v-if="copiedPairUrl" :size="13" />
              <Copy v-else :size="13" />
              {{ copiedPairUrl ? '已复制' : '复制链接' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <div class="remote-block">
      <h4>已配对设备（{{ activeDevices.length }}）</h4>
      <ul v-if="activeDevices.length" class="remote-device-list">
        <li v-for="dev in activeDevices" :key="dev.id" class="remote-device-item">
          <div>
            <strong>{{ dev.name }}</strong>
            <small>配对：{{ formatTime(dev.createdAt) }} · 最近活跃：{{ formatTime(dev.lastSeenAt) }}</small>
          </div>
          <button
            type="button"
            class="button button-quiet button-small"
            :disabled="!canApply"
            @click="revoke(dev.id)"
          >
            <Trash2 :size="13" />
            {{ revokingId === dev.id ? '撤销中…' : '撤销踢出' }}
          </button>
        </li>
      </ul>
      <p v-else class="inline-note">暂无活跃的已配对手机设备。</p>
    </div>
  </section>
</template>

<style scoped>
.remote-actions-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.remote-pill {
  padding: 4px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 500;
  border: 1px solid var(--border); background: var(--surface-soft); color: var(--muted);
  max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.remote-pill.active {
  border-color: var(--accent); background: var(--accent-soft); color: var(--text);
}
.remote-alert {
  display: flex; align-items: center; gap: 8px; padding: 10px 12px; border-radius: 10px;
  font-size: 12.5px; margin-bottom: 12px; border: 1px solid var(--border); background: var(--surface-soft); color: var(--text);
}
.remote-alert.error { border-color: color-mix(in srgb, #ef4444 55%, var(--border)); }
.remote-alert.info { border-color: var(--accent); }
.remote-mode-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; }
.remote-mode-card {
  display: flex; flex-direction: column; gap: 6px; padding: 12px; text-align: left;
  border-radius: 12px; border: 1px solid var(--border); background: var(--surface-soft); color: var(--text);
  cursor: pointer; transition: border-color .15s ease, background-color .15s ease;
}
.remote-mode-card:hover:not(:disabled) { border-color: var(--accent); }
.remote-mode-card.selected {
  border-color: var(--accent); background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent);
}
.remote-mode-title { display: flex; align-items: center; gap: 7px; font-size: 13px; }
.remote-mode-card small { font-size: 11.5px; color: var(--muted); line-height: 1.5; }
.remote-cf-bar {
  display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap;
  margin-top: 12px; padding: 12px 14px; border-radius: 12px; border: 1px solid var(--border); background: var(--surface-soft);
}
.remote-cf-bar div { display: flex; flex-direction: column; gap: 4px; flex: 1 1 260px; min-width: 0; }
.remote-cf-bar strong { font-size: 13px; color: var(--text); }
.remote-cf-bar small { font-size: 11.5px; color: var(--muted); line-height: 1.5; word-break: break-all; }
.remote-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; padding: 12px 0; border-top: 1px solid var(--border); margin-top: 12px; }
.remote-field { display: flex; flex-direction: column; gap: 6px; }
.remote-field small { font-size: 11.5px; color: var(--muted); }
.remote-input-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.remote-port-input { max-width: 140px; }
.remote-block { padding-top: 14px; margin-top: 14px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 10px; }
.remote-block h4 { margin: 0; font-size: 13.5px; color: var(--text); }
.remote-subhead { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.remote-module-list { display: flex; flex-direction: column; gap: 10px; }
.remote-module-card {
  padding: 12px 14px; border-radius: 12px; border: 1px solid var(--border); background: var(--surface-soft);
  display: flex; flex-direction: column; gap: 10px;
}
.remote-module-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; cursor: pointer; }
.remote-module-head span { display: flex; flex-direction: column; gap: 2px; }
.remote-module-head strong { font-size: 13px; color: var(--text); }
.remote-module-head small { font-size: 11.5px; color: var(--muted); }
.remote-webapp-ports { display: flex; flex-wrap: wrap; gap: 14px; padding-top: 8px; border-top: 1px dashed var(--border); font-size: 12px; color: var(--muted); }
.remote-webapp-ports label { display: flex; align-items: center; gap: 8px; }
.remote-port-mini { width: 96px; flex: 0 0 auto; }
.remote-save-row { display: flex; justify-content: flex-start; padding-top: 12px; }
.remote-code {
  margin: 0; padding: 12px; border-radius: 10px; border: 1px solid var(--border);
  background: var(--surface-soft); color: var(--text); font-size: 12px; overflow-x: auto;
  font-family: "Cascadia Code", Consolas, monospace; line-height: 1.65;
}
.remote-qr-box {
  display: flex; flex-wrap: wrap; gap: 16px; align-items: center; padding: 14px;
  border-radius: 12px; border: 1px solid var(--border); background: var(--surface-soft);
}
.remote-qr-frame { padding: 8px; border-radius: 10px; background: #ffffff; border: 1px solid var(--border); line-height: 0; }
.remote-qr-meta { flex: 1 1 240px; display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.remote-qr-meta strong { font-size: 13px; color: var(--text); }
.remote-qr-meta small { font-size: 11.5px; color: var(--muted); }
.remote-url-preview {
  display: inline-block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  padding: 5px 8px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); color: var(--text); font-size: 11.5px;
}
.remote-device-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.remote-device-item {
  display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 12px;
  border-radius: 10px; border: 1px solid var(--border); background: var(--surface-soft);
}
.remote-device-item strong { display: block; font-size: 13px; color: var(--text); }
.remote-device-item small { font-size: 11.5px; color: var(--muted); }
</style>
