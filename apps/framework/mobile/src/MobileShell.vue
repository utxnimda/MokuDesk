<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { ArrowUpRight, Home, Layers, MessageCircle, Play, RefreshCw, SlidersHorizontal, Sparkles } from '@lucide/vue';
import { SUPPORTED_APPEARANCES, type Appearance } from '../../module-sdk/src/index';
import {
  callModuleRpc,
  fetchBootstrap,
  fetchSmartSnapshot,
  logoutDevice,
  pairDevice,
  requestWebAppHandoff,
  RemoteApiError,
  subscribeRemoteEvents,
  type MobileBootstrap,
  type MobileModuleEntry,
} from './api';
import RemotePackageFrame from './RemotePackageFrame.vue';

type TabKey = 'home' | 'chat' | 'modules' | 'control';

const THEME_STORAGE_KEY = 'mokudesk.mobile.themeOverride';
const FROSTED_STORAGE_KEY = 'mokudesk.mobile.frostedOverride';

const phase = ref<'loading' | 'pair' | 'ready'>('loading');
const online = ref(true);
const tab = ref<TabKey>('home');
const bootstrap = ref<MobileBootstrap | null>(null);
const activeModuleId = ref<string | null>(null);
const startingId = ref('');
const statusMessage = ref('');
const pairTokenInput = ref('');
const pairDeviceName = ref(defaultDeviceName());
const pairError = ref('');
const pairBusy = ref(false);

const themeOverride = ref<Appearance | null>(readSavedTheme());
const frostedOverride = ref<boolean | null>(readSavedFrosted());

let stopEvents: (() => void) | null = null;
let smartPollTimer: ReturnType<typeof setInterval> | null = null;

function defaultDeviceName(): string {
  const ua = navigator.userAgent || '';
  if (/iPhone/i.test(ua)) return 'iPhone Safari';
  if (/iPad/i.test(ua)) return 'iPad Safari';
  if (/Android/i.test(ua)) return 'Android Browser';
  return 'Remote Browser';
}

function readSavedTheme(): Appearance | null {
  try {
    const val = localStorage.getItem(THEME_STORAGE_KEY);
    return SUPPORTED_APPEARANCES.includes(val as Appearance) ? (val as Appearance) : null;
  } catch {
    return null;
  }
}

function readSavedFrosted(): boolean | null {
  try {
    const val = localStorage.getItem(FROSTED_STORAGE_KEY);
    return val === 'true' ? true : val === 'false' ? false : null;
  } catch {
    return null;
  }
}

const resolvedAppearance = computed<Appearance>(() => {
  if (themeOverride.value) return themeOverride.value;
  const hostTheme = bootstrap.value?.appearance.theme;
  if (hostTheme && hostTheme !== 'system' && SUPPORTED_APPEARANCES.includes(hostTheme)) {
    return hostTheme;
  }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'ocean';
});

const resolvedFrosted = computed<boolean>(() =>
  frostedOverride.value ?? bootstrap.value?.appearance.frosted ?? true,
);

watch([resolvedAppearance, resolvedFrosted], ([theme, frosted]) => {
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.uiStyle = 'lumen';
  document.documentElement.dataset.frosted = String(frosted);
}, { immediate: true });

const embeddedModules = computed(() =>
  (bootstrap.value?.modules ?? []).filter((m) => m.mode !== 'webapp-proxy' && Boolean(m.uiUrl)),
);
const webAppModules = computed(() =>
  (bootstrap.value?.modules ?? []).filter((m) => m.mode === 'webapp-proxy'),
);
const primaryChatModule = computed(() => embeddedModules.value[0] ?? null);
const activeModule = computed(() =>
  embeddedModules.value.find((m) => m.id === activeModuleId.value && m.id !== primaryChatModule.value?.id) ?? null,
);
const smartSummary = computed(() => {
  const pet = bootstrap.value?.smart;
  if (pet?.bubble?.text) return pet.bubble.text;
  if (pet?.count) return `有 ${pet.count} 条未读提醒。`;
  return pet?.syncHint || '随时可以继续聊，所有记忆与 AI 都在你的电脑上运行。';
});

function setTheme(theme: Appearance | null) {
  themeOverride.value = theme;
  try {
    if (theme) localStorage.setItem(THEME_STORAGE_KEY, theme);
    else localStorage.removeItem(THEME_STORAGE_KEY);
  } catch { /* ignore storage restrictions */ }
}

function setFrosted(val: boolean) {
  frostedOverride.value = val;
  try {
    localStorage.setItem(FROSTED_STORAGE_KEY, String(val));
  } catch { /* ignore */ }
}

function cleanupLive() {
  stopEvents?.();
  stopEvents = null;
  if (smartPollTimer) {
    clearInterval(smartPollTimer);
    smartPollTimer = null;
  }
}

function handleUnauthorized() {
  cleanupLive();
  bootstrap.value = null;
  activeModuleId.value = null;
  phase.value = 'pair';
  pairError.value = '设备会话已失效或已被桌面端撤销，请重新扫码配对。';
}

async function loadBootstrap() {
  try {
    const data = await fetchBootstrap();
    bootstrap.value = data;
    online.value = true;
    phase.value = 'ready';
    if (!stopEvents) {
      stopEvents = subscribeRemoteEvents({
        onRevoked: handleUnauthorized,
        onCatalog: () => { void loadBootstrap(); },
        onSettings: () => { void loadBootstrap(); },
        onConnectionChange: (isUp) => { online.value = isUp; },
      });
    }
    if (!smartPollTimer) {
      smartPollTimer = setInterval(async () => {
        if (document.hidden || phase.value !== 'ready') return;
        try {
          const pet = await fetchSmartSnapshot();
          if (bootstrap.value) bootstrap.value = { ...bootstrap.value, smart: pet };
        } catch (e) {
          if (e instanceof RemoteApiError && e.status === 401) handleUnauthorized();
        }
      }, 8000);
    }
  } catch (e) {
    if (e instanceof RemoteApiError && e.status === 401) {
      cleanupLive();
      phase.value = 'pair';
    } else {
      online.value = false;
      statusMessage.value = e instanceof Error ? e.message : '无法连接到桌面 MokuDesk。';
      if (phase.value === 'loading') phase.value = 'pair';
    }
  }
}

function extractHashToken(): string {
  const hash = window.location.hash.replace(/^#/, '');
  const params = new URLSearchParams(hash);
  return params.get('token')?.trim() || '';
}

async function submitPair(explicitToken?: string) {
  const token = (explicitToken ?? pairTokenInput.value).trim();
  if (!token) {
    pairError.value = '请输入或扫描电脑端生成的一次性配对码。';
    return;
  }
  pairBusy.value = true;
  pairError.value = '';
  try {
    await pairDevice(token, pairDeviceName.value);
    pairTokenInput.value = '';
    if (window.location.hash || window.location.pathname === '/pair') {
      window.history.replaceState(null, '', '/');
    }
    await loadBootstrap();
  } catch (e) {
    pairError.value = e instanceof Error ? e.message : '配对失败，请重试。';
    phase.value = 'pair';
  } finally {
    pairBusy.value = false;
  }
}

async function openWebApp(mod: MobileModuleEntry) {
  if (!mod.webappUrl) {
    statusMessage.value = `${mod.label} 远程隧道尚未就绪，请在电脑端检查「设置 → 手机远程」。`;
    return;
  }
  startingId.value = mod.id;
  statusMessage.value = '';
  try {
    const startMethod = mod.methods.find((m) => m.endsWith('.start'));
    if (!mod.running && startMethod) {
      await callModuleRpc(mod.id, startMethod, {});
      await loadBootstrap();
    }
    // Mint a 30s single-use handoff ticket so separate trycloudflare.com subdomains sign in seamlessly.
    const handoffUrl = await requestWebAppHandoff(mod.id);
    window.location.assign(handoffUrl);
  } catch (e) {
    if (e instanceof RemoteApiError && e.status === 401) {
      handleUnauthorized();
      return;
    }
    statusMessage.value = `${mod.label} 打开失败：${e instanceof Error ? e.message : String(e)}`;
  } finally {
    startingId.value = '';
  }
}

function openEmbedded(mod: MobileModuleEntry) {
  // The chat tab keeps its frame mounted, including any unsent draft.
  if (mod.id === primaryChatModule.value?.id) {
    tab.value = 'chat';
    return;
  }
  activeModuleId.value = mod.id;
  tab.value = 'modules';
}

async function doLogout() {
  try {
    await logoutDevice();
  } finally {
    cleanupLive();
    bootstrap.value = null;
    activeModuleId.value = null;
    phase.value = 'pair';
    pairError.value = '';
  }
}

const themeLabels: Record<Appearance, string> = {
  ocean: '海盐极光',
  sakura: '樱月星光',
  light: '晴空晶白',
  dusk: '暮霭柔暗',
  dark: '曜石暗夜',
};

onMounted(async () => {
  const hashToken = extractHashToken();
  if (hashToken) {
    // Strip the one-time token from the browser bar immediately.
    window.history.replaceState(null, '', '/');
    await submitPair(hashToken);
    return;
  }
  await loadBootstrap();
});

onUnmounted(cleanupLive);
</script>

<template>
  <div class="mobile-root">
    <header class="mobile-topbar">
      <div class="mobile-brand">
        <Sparkles :size="18" />
        <strong>MokuDesk</strong>
      </div>
      <span v-if="phase === 'ready'" class="mobile-conn-pill" :class="{ online }">
        <span class="dot" />
        {{ online ? '已连 PC' : '重连中' }}
      </span>
    </header>

    <!-- Pairing View -->
    <main v-if="phase === 'pair'" class="mobile-body">
      <div class="mobile-scroll">
        <section class="mobile-card">
          <h3>配对桌面 MokuDesk</h3>
          <p>请在电脑端打开「设置 → 手机远程」生成 2 分钟配对二维码，用 iPhone 相机扫码，或在下方手动粘贴配对令牌。</p>
          <input
            v-model="pairDeviceName"
            type="text"
            class="mobile-input"
            placeholder="设备名称（例如 iPhone Safari）"
            :disabled="pairBusy"
          />
          <input
            v-model="pairTokenInput"
            type="password"
            class="mobile-input"
            placeholder="粘贴一次性配对令牌"
            :disabled="pairBusy"
            @keyup.enter="submitPair()"
          />
          <p v-if="pairError" style="color: #ef4444">{{ pairError }}</p>
          <button type="button" class="mobile-btn primary" :disabled="pairBusy" @click="submitPair()">
            {{ pairBusy ? '正在配对…' : '确认配对' }}
          </button>
        </section>
      </div>
    </main>

    <!-- Loading View -->
    <main v-else-if="phase === 'loading'" class="mobile-body">
      <div class="mobile-scroll">
        <section class="mobile-card">
          <h3>正在连接桌面工作台…</h3>
          <p>正在验证本机设备会话并同步已授权功能列表。</p>
        </section>
      </div>
    </main>

    <!-- Authenticated Mobile Workbench -->
    <template v-else-if="bootstrap">
      <main class="mobile-body">
        <!-- Tab 1: Home -->
        <div v-show="tab === 'home'" class="mobile-scroll">
          <p v-if="statusMessage" class="mobile-card" style="color: #ef4444">{{ statusMessage }}</p>

          <section v-if="bootstrap.smart" class="mobile-card">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <h3>阿沐 · 陪伴动态</h3>
              <span class="mobile-badge">{{ bootstrap.smart.thinking ? '回复中…' : (bootstrap.smart.status || '在线') }}</span>
            </div>
            <p>{{ smartSummary }}</p>
            <button
              v-if="primaryChatModule"
              type="button"
              class="mobile-btn primary"
              @click="tab = 'chat'"
            >
              <MessageCircle :size="16" />立即对话
            </button>
          </section>

          <section class="mobile-card">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <h3>已授权的手机功能</h3>
              <button type="button" class="mobile-back-btn" @click="loadBootstrap"><RefreshCw :size="13" /></button>
            </div>
            <p v-if="!bootstrap.modules.length">
              尚未在电脑端勾选允许手机访问的功能模块。请到电脑「设置 → 手机远程」勾选需要开放的插件。
            </p>
            <div v-for="mod in embeddedModules" :key="mod.id" class="mobile-card" style="padding:12px">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
                <div>
                  <strong>{{ mod.label }}</strong>
                  <p style="font-size:12px">v{{ mod.version }}</p>
                </div>
                <button type="button" class="mobile-btn primary" @click="openEmbedded(mod)">打开</button>
              </div>
            </div>
            <div v-for="mod in webAppModules" :key="mod.id" class="mobile-card" style="padding:12px">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
                <div>
                  <strong>{{ mod.label }}</strong>
                  <div style="display:flex;gap:6px;margin-top:4px;align-items:center">
                    <span class="mobile-badge" :class="{ running: mod.running }">{{ mod.running ? '运行中' : '未启动' }}</span>
                    <span style="font-size:12px;color:var(--muted)">v{{ mod.version }}</span>
                  </div>
                </div>
                <button
                  type="button"
                  class="mobile-btn primary"
                  :disabled="startingId === mod.id"
                  @click="openWebApp(mod)"
                >
                  <Play v-if="!mod.running" :size="15" />
                  <ArrowUpRight v-else :size="16" />
                  {{ startingId === mod.id ? '启动中…' : (mod.running ? '进入' : '启动并进入') }}
                </button>
              </div>
            </div>
          </section>
        </div>

        <!-- Tab 2: Quick Chat (Primary embedded mobile module) -->
        <div v-if="primaryChatModule" v-show="tab === 'chat'" class="mobile-body">
          <RemotePackageFrame
            :module="primaryChatModule"
            :appearance="resolvedAppearance"
            :frosted="resolvedFrosted"
            :visible="tab === 'chat'"
            @unauthorized="handleUnauthorized"
          />
        </div>
        <div v-else v-show="tab === 'chat'" class="mobile-scroll">
          <section class="mobile-card">
            <h3>暂无已开放的对话插件</h3>
            <p>请在电脑端安装并启用支持手机版的对话插件（如虚拟伙伴），并在「设置 → 手机远程」勾选开放。</p>
          </section>
        </div>

        <!-- Tab 3: Modules -->
        <div v-show="tab === 'modules'" class="mobile-body">
          <template v-if="activeModule">
            <div class="mobile-subbar">
              <button type="button" class="mobile-back-btn" @click="activeModuleId = null">← 返回</button>
              <strong>{{ activeModule.label }}</strong>
            </div>
            <RemotePackageFrame
              :module="activeModule"
              :appearance="resolvedAppearance"
              :frosted="resolvedFrosted"
              :visible="tab === 'modules'"
              @unauthorized="handleUnauthorized"
            />
          </template>
          <div v-else class="mobile-scroll">
            <section v-for="mod in embeddedModules" :key="mod.id" class="mobile-card">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <div>
                  <h3>{{ mod.label }}</h3>
                  <p>手机专用界面 · v{{ mod.version }}</p>
                </div>
                <button type="button" class="mobile-btn primary" @click="openEmbedded(mod)">进入</button>
              </div>
            </section>
            <section v-for="mod in webAppModules" :key="mod.id" class="mobile-card">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <div>
                  <h3>{{ mod.label }}</h3>
                  <p>远程编程控制面（专用加密端口）· v{{ mod.version }}</p>
                </div>
                <button type="button" class="mobile-btn primary" :disabled="startingId === mod.id" @click="openWebApp(mod)">
                  <ArrowUpRight :size="16" />{{ startingId === mod.id ? '启动中…' : '进入' }}
                </button>
              </div>
            </section>
          </div>
        </div>

        <!-- Tab 4: Control & Appearance -->
        <div v-show="tab === 'control'" class="mobile-scroll">
          <section class="mobile-card">
            <h3>外观主题（5 套配色同步）</h3>
            <div class="mobile-theme-grid">
              <button
                type="button"
                class="mobile-theme-btn"
                :class="{ active: themeOverride === null }"
                @click="setTheme(null)"
              >
                跟随电脑 ({{ themeLabels[resolvedAppearance] }})
              </button>
              <button
                v-for="t in SUPPORTED_APPEARANCES"
                :key="t"
                type="button"
                class="mobile-theme-btn"
                :class="{ active: themeOverride === t }"
                @click="setTheme(t)"
              >
                {{ themeLabels[t] }}
              </button>
            </div>
            <label style="display:flex;justify-content:space-between;align-items:center;padding-top:8px">
              <span style="font-size:13.5px;font-weight:550">磨砂玻璃层次</span>
              <input type="checkbox" :checked="resolvedFrosted" @change="setFrosted(($event.target as HTMLInputElement).checked)" />
            </label>
          </section>

          <section class="mobile-card">
            <h3>连接与设备安全</h3>
            <p>当前设备：<strong>{{ bootstrap.deviceName }}</strong></p>
            <p>桌面宿主版本：<code>v{{ bootstrap.hostVersion }}</code></p>
            <p>所有 AI 密钥、本地代理与 SQLite 记忆均安全保存在桌面电脑，本机不存储任何 API Key。</p>
            <button type="button" class="mobile-btn danger" @click="doLogout">注销并撤销此设备</button>
          </section>
        </div>
      </main>

      <nav class="mobile-tabbar" aria-label="主导航">
        <button type="button" class="mobile-tab" :class="{ active: tab === 'home' }" @click="tab = 'home'">
          <Home :size="20" /><span>首页</span>
        </button>
        <button type="button" class="mobile-tab" :class="{ active: tab === 'chat' }" @click="tab = 'chat'">
          <MessageCircle :size="20" /><span>对话</span>
        </button>
        <button type="button" class="mobile-tab" :class="{ active: tab === 'modules' }" @click="tab = 'modules'">
          <Layers :size="20" /><span>页签</span>
        </button>
        <button type="button" class="mobile-tab" :class="{ active: tab === 'control' }" @click="tab = 'control'">
          <SlidersHorizontal :size="20" /><span>控制</span>
        </button>
      </nav>
    </template>
  </div>
</template>
