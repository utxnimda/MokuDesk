<script setup lang="ts">
import { computed } from 'vue';
import { Activity, ArrowUpRight, Blocks, Eye, EyeOff, Grid2X2, Layers3, Monitor, Package, Pause, Play, Plug, Settings2, Sparkles } from '@lucide/vue';
import type { UIStyle } from '../core/host';
import type { InstalledModule } from '../core/packages';
import type { CompanionAction, CompanionModel } from '../companions/contracts';
import {
  FRACTAL_FUNCTIONS,
  fractalFunction,
  fractalMeta,
  fractalPaused,
  fractalSpeed,
  setFractalFunction,
  setFractalSpeed,
  toggleFractalPaused,
  type FractalSpeed,
} from '../core/fractal-state';
import LumenHeroVisual from './LumenHeroVisual.vue';

const props = withDefaults(defineProps<{
  modules: readonly Pick<InstalledModule, 'id' | 'label' | 'selectedVersion'>[];
  desktop: boolean;
  uiStyle: UIStyle;
  loading?: boolean;
  companion?: CompanionModel;
  companionAction?: CompanionAction;
  zen?: boolean;
}>(), { zen: false });
defineEmits<{ navigate: [page: string]; toggleZen: [value: boolean] }>();

const copyByStyle: Record<UIStyle, {
  eyebrow: string;
  title: string;
  subtitle: string;
  description: string;
  moduleTitle: string;
}> = {
  lumen: {
    eyebrow: 'MOKUDESK / UE5 LUMEN',
    title: '明透流光视口，',
    subtitle: '让每个工具触手可及。',
    description: '实时光场着色器、晶透毛玻璃层次与模块化工作流。挑选今天要用的工具，即刻启程。',
    moduleTitle: '空间工具模块',
  },
  fractal: {
    eyebrow: 'MOKUDESK / UE5 FRACTAL DIVE',
    title: '无限嵌套视界，',
    subtitle: '深入数学分形维度。',
    description: '实时 GPU 2D/3D 嵌套分形无限下潜，支持随时切换曼德盒、门格海绵、阿波罗球体与复平面分形函数。',
    moduleTitle: '空间工具模块',
  },
};
const copy = computed(() => copyByStyle[props.uiStyle]);
const activeFractal = computed(() => fractalMeta(fractalFunction.value));
const speedChoices: Array<{ id: FractalSpeed; label: string }> = [
  { id: 'slow', label: '慢' },
  { id: 'normal', label: '中' },
  { id: 'fast', label: '快' },
];
const shortcuts = [
  { page: 'workspace', label: '工作台', icon: Grid2X2 },
  { page: 'packages', label: '功能管理', icon: Package },
  { page: 'settings', label: '外观与设置', icon: Settings2 },
  { page: 'diagnostics', label: '运行诊断', icon: Activity },
];
</script>

<template>
  <div v-if="zen" class="workspace-zen-stage" aria-label="纯净背景展示模式">
    <div class="workspace-zen-dock">
      <template v-if="uiStyle === 'fractal'">
        <div class="zen-fractal-pills" role="radiogroup" aria-label="切换分形函数">
          <button
            v-for="item in FRACTAL_FUNCTIONS"
            :key="item.id"
            type="button"
            role="radio"
            class="zen-pill"
            :class="{ active: fractalFunction === item.id }"
            :aria-checked="fractalFunction === item.id"
            :title="`${item.label}（${item.formula}）`"
            @click="setFractalFunction(item.id)"
          >{{ item.label }}</button>
        </div>
        <span class="zen-dock-sep" aria-hidden="true"></span>
        <div class="fractal-speed-group" role="radiogroup" aria-label="深潜速度">
          <button
            v-for="item in speedChoices"
            :key="item.id"
            type="button"
            role="radio"
            class="fractal-mini-btn"
            :class="{ active: fractalSpeed === item.id }"
            :aria-checked="fractalSpeed === item.id"
            @click="setFractalSpeed(item.id)"
          >{{ item.label }}</button>
        </div>
        <button
          type="button"
          class="fractal-mini-btn"
          :aria-pressed="fractalPaused"
          @click="toggleFractalPaused"
        >
          <Play v-if="fractalPaused" :size="12" /><Pause v-else :size="12" />{{ fractalPaused ? '继续' : '暂停' }}
        </button>
        <span class="zen-dock-sep" aria-hidden="true"></span>
      </template>
      <button type="button" class="zen-restore-btn" @click="$emit('toggleZen', false)">
        <Eye :size="14" />显示工作台面板
      </button>
    </div>
  </div>

  <div v-else class="workspace-page">
    <section class="welcome-panel">
      <div class="welcome-content">
        <p class="eyebrow"><span class="small-line"></span> {{ copy.eyebrow }}</p>
        <h2>{{ copy.title }}<br /><span>{{ copy.subtitle }}</span></h2>
        <p class="welcome-description">{{ copy.description }}</p>
        <div class="welcome-actions">
          <button class="button button-primary" @click="$emit('navigate', 'packages')">
            管理功能 <ArrowUpRight :size="16" />
          </button>
          <button type="button" class="button button-secondary" title="隐藏工作台面板以完整展示动态背景" @click="$emit('toggleZen', true)">
            <EyeOff :size="15" />纯净背景
          </button>
        </div>
      </div>
      <LumenHeroVisual :companion="companion" :preferred-action="companionAction" />
    </section>

    <section v-if="uiStyle === 'fractal'" class="fractal-control-bar" aria-label="嵌套分形函数切换">
      <div class="fractal-bar-head">
        <span class="fractal-bar-title"><Sparkles :size="14" />嵌套函数</span>
        <code class="fractal-formula-badge">{{ activeFractal.dimension }} · {{ activeFractal.formula }}</code>
        <div class="fractal-bar-controls">
          <div class="fractal-speed-group" role="radiogroup" aria-label="深潜速度">
            <button
              v-for="item in speedChoices"
              :key="item.id"
              type="button"
              role="radio"
              class="fractal-mini-btn"
              :class="{ active: fractalSpeed === item.id }"
              :aria-checked="fractalSpeed === item.id"
              @click="setFractalSpeed(item.id)"
            >{{ item.label }}</button>
          </div>
          <button
            type="button"
            class="fractal-mini-btn"
            :aria-pressed="fractalPaused"
            :title="fractalPaused ? '继续下潜' : '暂停下潜'"
            @click="toggleFractalPaused"
          >
            <Play v-if="fractalPaused" :size="12" /><Pause v-else :size="12" />{{ fractalPaused ? '继续' : '暂停' }}
          </button>
        </div>
      </div>
      <div class="fractal-pill-list" role="radiogroup" aria-label="选择分形函数">
        <button
          v-for="item in FRACTAL_FUNCTIONS"
          :key="item.id"
          type="button"
          role="radio"
          class="fractal-fn-pill"
          :class="{ active: fractalFunction === item.id }"
          :aria-checked="fractalFunction === item.id"
          :title="`${item.label}（${item.formula}）`"
          @click="setFractalFunction(item.id)"
        >
          <span class="fractal-dim-tag">{{ item.dimension }}</span>
          <span>{{ item.label }}</span>
        </button>
      </div>
    </section>

    <nav class="workspace-shortcuts" aria-label="工作台快捷入口">
      <button v-for="shortcut in shortcuts" :key="shortcut.page" class="workspace-shortcut" @click="$emit('navigate', shortcut.page)">
        <component :is="shortcut.icon" :size="17" :stroke-width="1.7" aria-hidden="true" />
        <span>{{ shortcut.label }}</span>
      </button>
    </nav>

    <section class="modules-section" aria-labelledby="modules-heading">
      <div class="section-heading">
        <div><p class="eyebrow">WORKSPACE</p><h3 id="modules-heading">{{ copy.moduleTitle }}</h3></div>
        <span class="subtle-badge">{{ !desktop ? '浏览器预览' : loading ? '正在读取' : `${modules.length} 个可打开` }}</span>
      </div>
      <div v-if="!desktop" class="empty-modules">
        <div class="empty-icon"><Monitor :size="25" :stroke-width="1.5" aria-hidden="true" /></div>
        <div><h4>当前为浏览器预览</h4><p>可以预览界面与外观；打开桌面应用后，才会读取和运行本地功能。</p></div>
      </div>
      <div v-else-if="loading" class="empty-modules" role="status">
        <div class="empty-icon"><Layers3 :size="25" :stroke-width="1.5" aria-hidden="true" /></div>
        <div><h4>正在读取功能目录…</h4><p>可打开的功能将在这里显示。</p></div>
      </div>
      <div v-else-if="modules.length === 0" class="empty-modules">
        <div class="empty-icon"><Plug :size="25" :stroke-width="1.5" aria-hidden="true" /></div>
        <div><h4>暂无可打开的功能</h4><p>在「功能管理」中导入功能包，或启用已有的兼容版本。</p></div>
        <span class="outline-tag">等待扩展</span>
      </div>
      <div v-else class="workspace-module-grid">
        <button v-for="module in modules" :key="module.id" class="workspace-module-card" :aria-label="`打开${module.label}`" @click="$emit('navigate', module.id)">
          <span class="workspace-module-icon"><Blocks :size="24" :stroke-width="1.5" aria-hidden="true" /></span>
          <span class="workspace-module-copy"><strong>{{ module.label }}</strong><small>{{ module.selectedVersion ? `已选版本 ${module.selectedVersion}` : '版本信息待确认' }}</small></span>
          <ArrowUpRight class="workspace-module-arrow" :size="18" aria-hidden="true" />
        </button>
      </div>
    </section>

    <div class="foundation-grid">
      <article class="foundation-card"><span class="card-index">01 / DESKTOP</span><h4>桌面宿主</h4><p>窗口与系统能力，统一管理。</p><span class="card-footnote">{{ desktop ? 'Tauri 桌面环境' : '当前为浏览器预览' }}</span></article>
      <article class="foundation-card"><span class="card-index">02 / MODULES</span><h4>独立功能包</h4><p>各自启用，各自选择版本。</p><span class="card-footnote">前端与后台随同一个包交付</span></article>
      <article class="foundation-card"><span class="card-index">03 / WORKER</span><h4>按需运行</h4><p>需要后台能力时，再启动处理。</p><span class="card-footnote">运行状态可在诊断页查看</span></article>
    </div>
  </div>
</template>
