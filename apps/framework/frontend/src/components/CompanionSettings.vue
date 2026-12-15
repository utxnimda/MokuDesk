<script setup lang="ts">
import { computed, inject, onUnmounted, ref, watch } from 'vue';
import { smartKey } from '../companions/smart-controller';
import SmartSettings from '../companions/SmartSettings.vue';
import { Check, Eye, LoaderCircle, Monitor, PawPrint, RotateCcw, Sparkles, Trash2 } from '@lucide/vue';
import { errorMessage, type CompanionStageConfig, type HostAdapter, type Settings } from '../core/host';
import type { PetActionMode, PetSettings } from '../core/personalization';
import { companionExtraActions, companionOpacity, findCompanion, type CompanionCatalog } from '../companions/contracts';
import { actionNames } from '../companions/menu';

const props = defineProps<{ host: HostAdapter; catalog?: CompanionCatalog; modelValue: PetSettings; disabled: boolean }>();
const emit = defineEmits<{ 'update:modelValue': [value: PetSettings]; saved: [settings: Settings] }>();
const failure = ref('');
const smart = inject(smartKey, undefined);
const notice = ref('');
const busy = ref(false);
const pendingId = ref<string | null>(null);
const locked = computed(() => props.disabled || busy.value);
const draggingOpacity = ref(false);
const draftOpacity = ref(companionOpacity(props.modelValue.opacity));
watch(() => props.modelValue.opacity, (value) => {
  if (!draggingOpacity.value) draftOpacity.value = companionOpacity(value);
});
const opacityPercent = computed(() => ((draftOpacity.value - 25) / 75) * 100);
let opacityTimer: ReturnType<typeof setTimeout> | undefined;
let pendingOpacity: number | null = null;
let opacityInFlight = false;

// Unified active character shared by both Workspace Hero Stage and Desktop Companion
const activeModel = computed(() =>
  findCompanion(props.catalog, props.modelValue.modelId) ?? findCompanion(props.catalog, null),
);
const stageActions = computed<Array<{ id: PetActionMode; label: string }>>(() => {
  const model = activeModel.value;
  if (!model) return [];
  const extras = companionExtraActions(model);
  const ordered: PetActionMode[] = [];
  if (extras.includes('thinking')) ordered.push('thinking');
  if (extras.includes('eat')) ordered.push('eat');
  if (extras.includes('wave')) ordered.push('wave');
  ordered.push('idle');
  for (const act of extras) {
    if (!ordered.includes(act)) ordered.push(act);
  }
  return ordered.map((id) => ({ id, label: model.actionLabels?.[id] ?? actionNames[id] }));
});
const activeStageAction = computed<PetActionMode>(() => {
  const available = stageActions.value.map((item) => item.id);
  return available.includes(props.modelValue.stageAction)
    ? props.modelValue.stageAction
    : (available[0] ?? 'idle');
});

let disposed = false;
onUnmounted(() => {
  disposed = true;
  if (opacityTimer) { clearTimeout(opacityTimer); opacityTimer = undefined; }
});

async function applyConfig(config: CompanionStageConfig, message: string, trackModelId: string | null = null) {
  if (locked.value) return;
  failure.value = ''; notice.value = '';
  if (!props.host.available) {
    emit('update:modelValue', {
      ...props.modelValue,
      modelId: config.modelId !== undefined ? config.modelId : props.modelValue.modelId,
      enabled: config.desktopEnabled !== undefined ? config.desktopEnabled : props.modelValue.enabled,
      stageEnabled: config.stageEnabled !== undefined ? config.stageEnabled : props.modelValue.stageEnabled,
      stageAction: config.stageAction !== undefined ? config.stageAction : props.modelValue.stageAction,
      opacity: config.opacity !== undefined ? companionOpacity(config.opacity) : props.modelValue.opacity,
      mode: config.desktopEnabled ? 'in-app' : props.modelValue.mode,
    });
    notice.value = `${message}（浏览器预览，未写入桌面设置）`;
    return;
  }
  busy.value = true;
  pendingId.value = trackModelId;
  try {
    const saved = props.host.configureCompanion
      ? await props.host.configureCompanion(config)
      : await props.host.selectCompanion(config.desktopEnabled === false ? null : (config.modelId ?? activeModel.value?.id ?? null));
    if (disposed) return;
    emit('saved', saved);
    notice.value = message;
  } catch (error) {
    if (!disposed) failure.value = errorMessage(error);
  } finally {
    if (!disposed) {
      busy.value = false;
      pendingId.value = null;
    }
  }
}

function toggleStage(event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  void applyConfig(
    { stageEnabled: checked },
    checked ? '已开启工作台全息舞台角色展示（动态图形将自动缩至无遮挡上角）。' : '已关闭工作台全息舞台角色展示（动态图形已恢复居中展示）。',
  );
}

function selectStageAction(action: PetActionMode) {
  void applyConfig({ stageAction: action }, '已更新工作台舞台默认动作。');
}

async function pumpOpacity() {
  if (opacityInFlight || disposed) return;
  opacityInFlight = true;
  try {
    while (!disposed && pendingOpacity !== null) {
      const next = pendingOpacity;
      pendingOpacity = null;
      if (!props.host.available) {
        emit('update:modelValue', { ...props.modelValue, opacity: next });
        continue;
      }
      if (props.host.configureCompanion) {
        const saved = await props.host.configureCompanion({ opacity: next });
        if (!disposed) emit('saved', saved);
      }
    }
  } catch (error) {
    if (!disposed) failure.value = errorMessage(error);
  } finally {
    opacityInFlight = false;
    if (!disposed && pendingOpacity !== null) void pumpOpacity();
  }
}

function queueOpacity(value: number) {
  pendingOpacity = companionOpacity(value);
  void pumpOpacity();
}

function onOpacityInput(event: Event) {
  if (locked.value) return;
  draggingOpacity.value = true;
  const next = companionOpacity(Number((event.target as HTMLInputElement).value));
  draftOpacity.value = next;
  if (opacityTimer) return;
  opacityTimer = setTimeout(() => {
    opacityTimer = undefined;
    if (!disposed) queueOpacity(draftOpacity.value);
  }, 55);
}

function commitOpacity(value: number) {
  draggingOpacity.value = false;
  if (opacityTimer) { clearTimeout(opacityTimer); opacityTimer = undefined; }
  const next = companionOpacity(value);
  draftOpacity.value = next;
  queueOpacity(next);
  notice.value = props.host.available
    ? `已将宠物透明度调整为 ${next}%。`
    : `已将宠物透明度调整为 ${next}%（浏览器预览，未写入桌面设置）`;
}

function onOpacityChange(event: Event) {
  commitOpacity(Number((event.target as HTMLInputElement).value));
}

function toggleDesktop(event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  const ensureModel = checked && !props.modelValue.modelId && activeModel.value ? activeModel.value.id : undefined;
  void applyConfig(
    { desktopEnabled: checked, ...(ensureModel ? { modelId: ensureModel } : {}) },
    checked ? '已开启独立桌面悬浮宠物。' : '已关闭桌面悬浮宠物（工作台舞台不受影响）。',
  );
}

async function recallDesktop() {
  if (locked.value || !props.host.available || !activeModel.value) return;
  busy.value = true; failure.value = ''; notice.value = '';
  try {
    const saved = await props.host.selectCompanion(activeModel.value.id);
    if (disposed) return;
    emit('saved', saved);
    notice.value = '已将桌面宠物召回至屏幕可见区域。';
  } catch (error) {
    if (!disposed) failure.value = errorMessage(error);
  } finally {
    if (!disposed) busy.value = false;
  }
}

function chooseCharacter(modelId: string, label: string) {
  if (!props.catalog?.models.some((model) => model.id === modelId)) {
    failure.value = '所选宠物资源不可用，请重新选择。';
    return;
  }
  void applyConfig({ modelId }, `已切换陪伴角色为「${label}」，工作台舞台与桌面悬浮窗已同步联动。`, modelId);
}

async function removeCustom(modelId: string, label: string) {
  if (locked.value || !props.host.available || !props.host.deleteCustomCompanion) return;
  busy.value = true; failure.value = ''; notice.value = '';
  try {
    await props.host.deleteCustomCompanion(modelId);
    if (!disposed) notice.value = `已移除自定义桌宠「${label}」。`;
  } catch (error) {
    if (!disposed) failure.value = errorMessage(error);
  } finally {
    if (!disposed) busy.value = false;
  }
}
</script>

<template>
  <div class="companion-settings-stack" :aria-busy="busy">
    <section v-if="catalog?.models.length" class="panel companion-controls-panel">
      <div class="panel-heading">
        <div class="panel-title"><Sparkles :size="17" /><h3>显示与呈现控制</h3></div>
        <span class="panel-caption">双开关独立控制 · 立即生效</span>
      </div>
      <p class="panel-description">工作台右上角全息舞台与独立桌面悬浮宠物互不干扰，可按喜好单独开关，且始终共享下方选定的同一位陪伴角色。</p>
      <div v-if="failure" class="alert alert-error" role="alert"><strong>宠物设置未保存</strong><span>{{ failure }}</span></div>
      <div v-if="notice" class="alert alert-success" role="status">{{ notice }}</div>

      <div class="companion-switch-list">
        <div class="setting-row companion-control-card">
          <div class="companion-control-copy">
            <strong><Sparkles :size="14" />工作台全息舞台展示角色</strong>
            <small>开启后在「工作台」右上角全息舞台居中展示当前伙伴动画（点击角色可临时切换动作），原有动态图形会自动缩小并避让至无遮挡的左上角或右上角；关闭后动态图形恢复居中展示。</small>
            <div v-if="modelValue.stageEnabled && stageActions.length > 1" class="stage-action-bar" role="radiogroup" aria-label="工作台默认动作">
              <span class="stage-action-label">默认动作：</span>
              <button
                v-for="act in stageActions"
                :key="act.id"
                type="button"
                role="radio"
                class="stage-action-chip"
                :class="{ active: activeStageAction === act.id }"
                :aria-checked="activeStageAction === act.id"
                :disabled="locked"
                @click="selectStageAction(act.id)"
              >{{ act.label }}</button>
            </div>
          </div>
          <input
            class="switch"
            type="checkbox"
            aria-label="工作台全息舞台展示角色"
            :checked="modelValue.stageEnabled"
            :disabled="locked"
            @change="toggleStage"
          />
        </div>

        <div class="setting-row companion-control-card">
          <div class="companion-control-copy">
            <strong><Monitor :size="14" />独立桌面悬浮宠物</strong>
            <small>在 Windows 桌面上悬浮透明宠物窗口（支持拖动，右键宠物可调大小、透明度、置顶、暂停与动作模式，且自动同步主界面配色）。</small>
            <div v-if="modelValue.enabled && host.available" class="desktop-quick-actions">
              <button type="button" class="button button-secondary button-small" :disabled="locked" @click="recallDesktop">
                <RotateCcw :size="13" />召回桌宠到屏幕
              </button>
            </div>
          </div>
          <input
            class="switch"
            type="checkbox"
            aria-label="独立桌面悬浮宠物"
            :checked="modelValue.enabled"
            :disabled="locked"
            @change="toggleDesktop"
          />
        </div>

        <div class="setting-row companion-control-card companion-opacity-card">
          <div class="companion-control-copy">
            <div class="opacity-header-row">
              <strong><Eye :size="14" />宠物透明度</strong>
              <span class="opacity-value-badge">{{ draftOpacity }}%</span>
            </div>
            <small>控制宠物形象的柔和透底程度（降低透明度时自动补偿色彩层次，悬停、拖动或聊天时平滑恢复 100% 清晰度）。冒泡聊天栏与独立小窗的透明和磨砂可在下方「智能陪伴」中独立组合调节。</small>
            <div class="opacity-control-row">
              <span class="opacity-bound" aria-hidden="true">25%</span>
              <input
                class="opacity-range"
                type="range"
                min="25"
                max="100"
                step="1"
                aria-label="宠物透明度"
                :value="draftOpacity"
                :disabled="locked"
                :style="{ '--slider-pct': opacityPercent + '%' }"
                @input="onOpacityInput"
                @change="onOpacityChange"
              />
              <span class="opacity-bound" aria-hidden="true">100%</span>
            </div>
          </div>
        </div>
      </div>
    </section>
    <SmartSettings v-if="smart?.provider" :settings="smart.settings" :summary="smart.summary"
      :busy="smart.busy" :failure="smart.failure" @save="smart.save" @preview="smart.preview">
      <div class="button-row">
        <button v-if="smart.settings.enabled" class="button button-secondary button-small" @click="smart.show('chat')">独立对话窗</button>
        <button v-if="smart.settings.enabled" class="button button-secondary button-small" @click="smart.show('feed')">独立见闻窗</button>
        <button class="button button-quiet button-small" @click="smart.openProvider">打开虚拟伙伴</button>
      </div>
    </SmartSettings>

    <section class="panel companion-settings">
      <div class="panel-heading">
        <div class="panel-title"><PawPrint :size="18" /><h3>陪伴角色</h3></div>
        <span class="panel-caption">工作台与桌面同步联动</span>
      </div>
      <p class="panel-description">选择一位伙伴，工作台全息舞台与桌面悬浮窗会自动同步换人。你也可以在「桌宠工坊」制作并注册新的自定义角色。</p>
      <div class="companion-options" role="group" aria-label="宠物角色选择">
        <div v-for="model in catalog?.models ?? []" :key="model.id" class="companion-choice-wrap">
          <button
            class="companion-choice"
            :class="{ selected: activeModel?.id === model.id }"
            :aria-pressed="activeModel?.id === model.id"
            :disabled="locked"
            @click="chooseCharacter(model.id, model.label)"
          >
            <span class="companion-choice-avatar"><img :src="model.assets.still" :alt="model.label" /></span>
            <span class="companion-choice-heading">
              <strong>{{ model.label }}</strong>
              <span v-if="model.custom" class="subtle-badge">自定义</span>
              <LoaderCircle v-if="busy && pendingId === model.id" class="spinning" :size="16" aria-hidden="true" />
              <Check v-else-if="activeModel?.id === model.id" :size="16" aria-hidden="true" />
            </span>
            <span class="companion-choice-description">{{ model.description }}</span>
          </button>
          <button
            v-if="model.custom && host.available && host.deleteCustomCompanion"
            type="button"
            class="companion-delete-btn"
            :aria-label="`删除自定义桌宠 ${model.label}`"
            :title="`删除自定义桌宠 ${model.label}`"
            :disabled="locked"
            @click.stop="removeCustom(model.id, model.label)"
          >
            <Trash2 :size="13" aria-hidden="true" />
          </button>
        </div>
      </div>
      <div v-if="!catalog?.models.length" class="companion-empty-state" role="status"><PawPrint :size="28" :stroke-width="1.5" /><strong>暂无可用宠物资源，等待添加已授权资源</strong></div>
      <p v-if="!host.available" class="inline-note companion-menu-help">浏览器只预览应用内宠物，不会写入桌面设置，也不提供系统托盘。</p>
    </section>
  </div>
</template>

<style scoped>
.companion-settings-stack { display: flex; flex-direction: column; gap: 18px; }
.companion-switch-list { display: flex; flex-direction: column; gap: 12px; }
.companion-control-card { align-items: flex-start; gap: 18px; padding: 16px 18px; }
.companion-control-copy { display: flex; flex-direction: column; gap: 6px; min-width: 0; flex: 1; }
.companion-control-copy strong { display: inline-flex; align-items: center; gap: 7px; font-size: 13.5px; color: var(--text); }
.companion-control-copy strong svg { color: var(--accent); flex: none; }
.stage-action-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 6px; }
.stage-action-label { font-size: 11.5px; color: var(--muted); }
.stage-action-chip {
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--muted);
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.stage-action-chip:hover:not(:disabled) { border-color: var(--accent); color: var(--text); }
.stage-action-chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 620;
}
.desktop-quick-actions { margin-top: 6px; }
.opacity-header-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.opacity-value-badge { font-size: 12px; font-weight: 650; font-variant-numeric: tabular-nums; color: var(--accent); padding: 2px 9px; border-radius: 999px; background: var(--accent-soft); border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent); }
.opacity-control-row { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
.opacity-bound { font-size: 11px; color: var(--muted); font-variant-numeric: tabular-nums; user-select: none; }
.opacity-range {
  -webkit-appearance: none; appearance: none; flex: 1 1 200px; min-width: 140px; height: 6px; border-radius: 999px; cursor: pointer; outline: none;
  background: linear-gradient(90deg, var(--accent) 0%, var(--accent) var(--slider-pct, 100%), var(--border) var(--slider-pct, 100%), var(--border) 100%);
}
.opacity-range:disabled { opacity: .45; cursor: default; }
.opacity-range:focus-visible { outline: 2px solid var(--accent); outline-offset: 4px; }
.opacity-range::-webkit-slider-thumb {
  -webkit-appearance: none; appearance: none; width: 17px; height: 17px; border-radius: 50%;
  background: #ffffff; border: 2.5px solid var(--accent); box-shadow: 0 2px 10px var(--accent-glow);
  transition: transform .12s ease, box-shadow .12s ease;
}
.opacity-range:not(:disabled)::-webkit-slider-thumb:hover { transform: scale(1.12); box-shadow: 0 0 0 4px var(--accent-soft), 0 2px 10px var(--accent-glow); }
.opacity-range::-moz-range-thumb {
  width: 17px; height: 17px; border-radius: 50%;
  background: #ffffff; border: 2.5px solid var(--accent); box-shadow: 0 2px 10px var(--accent-glow);
}

.companion-options { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-top: 14px; }
.companion-choice-wrap { position: relative; display: flex; min-width: 0; }
.companion-choice-wrap > .companion-choice { flex: 1; width: 100%; }
.companion-delete-btn { position: absolute; top: 8px; right: 8px; width: 26px; height: 26px; border-radius: 6px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); display: grid; place-items: center; }
.companion-delete-btn:hover:not(:disabled) { color: var(--error-text); border-color: var(--error-text); }
.companion-choice { display: flex; flex-direction: column; gap: 12px; min-width: 0; padding: 16px; text-align: left; border: 1px solid var(--border); border-radius: 14px; color: var(--text); background: var(--surface-soft); transition: border-color .16s ease, background-color .16s ease, box-shadow .16s ease; }
.companion-choice:hover:not(:disabled) { border-color: var(--accent); }
.companion-choice.selected { border-color: var(--accent); background: var(--accent-soft); box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent) 32%, transparent); }
.companion-choice-avatar { display: grid; place-items: center; width: 100%; height: 136px; border: 1px solid var(--border); border-radius: 10px; color: var(--muted); background: var(--surface); }
.companion-choice-avatar img { display: block; width: 100%; height: 100%; min-height: 0; padding: 7px; object-fit: contain; }
.companion-choice-heading { display: flex; align-items: center; justify-content: space-between; gap: 9px; width: 100%; }
.companion-choice-heading strong { font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
.companion-choice-heading > svg { flex-shrink: 0; color: var(--accent); }
.companion-choice-description { color: var(--muted); font-size: 11.5px; line-height: 1.75; overflow-wrap: anywhere; }
.companion-menu-help { margin-top: 16px; }
</style>
