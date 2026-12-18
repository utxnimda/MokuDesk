import { computed, onUnmounted, ref, watch, type Ref } from 'vue';
import {
  clonePackageUpdateSettings, DEFAULT_SETTINGS, errorMessage, type Settings, type SettingsHost,
  type DesktopHost, type StageVisual, type Theme, type UIStyle,
} from './host';
import type { BuiltinPage } from './navigation';
import { clonePersonalization, type Personalization } from './personalization';
import { surfaceEffects } from './appearance-state';

type AppearanceHost = Pick<DesktopHost, 'available'> &
  Pick<SettingsHost, 'getSettings' | 'saveAppearance' | 'subscribeSettingsChanged'>;

export function useShellSettings(host: AppearanceHost, currentPage: Readonly<Ref<BuiltinPage | undefined>>) {
  const settings = ref<Settings>({
    ...DEFAULT_SETTINGS,
    personalization: clonePersonalization(DEFAULT_SETTINGS.personalization),
    packageUpdates: clonePackageUpdateSettings(DEFAULT_SETTINGS.packageUpdates),
  });
  const theme = ref<Theme>('system');
  const uiStyle = ref<UIStyle>(DEFAULT_SETTINGS.uiStyle);
  const frostedGlass = ref<boolean>(DEFAULT_SETTINGS.frostedGlass ?? false);
  const stageVisual = ref<StageVisual>(DEFAULT_SETTINGS.stageVisual ?? 'orbit');
  const personalization = ref(clonePersonalization(DEFAULT_SETTINGS.personalization));
  const companionRecall = ref(0);
  const resolvedSurfaceEffects = computed(() => surfaceEffects(uiStyle.value, frostedGlass.value));
  const settingsReady = ref(false);
  const resolvedTheme = ref<Exclude<Theme, 'system'>>('light');
  const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');
  const settingsError = ref('');
  let disposed = false;
  let settingsRequest = 0;
  let visualRequest = 0;
  let savingVisual = false;

  function applyTheme() { resolvedTheme.value = theme.value === 'system' ? (systemTheme.matches ? 'dark' : 'light') : theme.value; document.documentElement.dataset.theme = resolvedTheme.value; }
  watch(theme, applyTheme, { immediate: true });
  watch(uiStyle, (value) => { document.documentElement.dataset.uiStyle = value; }, { immediate: true });
  watch(frostedGlass, (value) => { document.documentElement.dataset.frosted = value ? 'true' : 'false'; }, { immediate: true });
  systemTheme.addEventListener('change', applyTheme);
  onUnmounted(() => {
    disposed = true;
    systemTheme.removeEventListener('change', applyTheme);
  });

  watch(currentPage, (_, previous) => {
    if (!host.available) return;
    visualRequest++;
    savingVisual = false;
    if (previous === 'workspace') stageVisual.value = settings.value.stageVisual;
    if (previous === 'settings') {
      theme.value = settings.value.theme;
      uiStyle.value = settings.value.uiStyle;
      frostedGlass.value = settings.value.frostedGlass ?? false;
      stageVisual.value = settings.value.stageVisual ?? 'orbit';
      personalization.value = clonePersonalization(settings.value.personalization);
    }
  }, { flush: 'sync' });

  watch(resolvedSurfaceEffects, (effects) => {
    const root = document.documentElement;
    root.dataset.material = effects.material;
    root.dataset.motion = effects.motion;
    root.style.setProperty('--glass-opacity', effects.transparency + '%');
  }, { immediate: true });

  async function loadSettings() {
    const request = ++settingsRequest;
    try {
      const value = await host.getSettings();
      if (disposed || request !== settingsRequest) return;
      updateSettings(value);
      settingsReady.value = true;
      settingsError.value = '';
      return settings.value;
    } catch (error) {
      if (!disposed && request === settingsRequest) settingsError.value = errorMessage(error);
    }
  }

  function subscribeSettings() {
    return host.subscribeSettingsChanged(() => {
      if (!disposed) void loadSettings();
    });
  }

  function updateSettings(value: Settings) {
    if (disposed) return;
    settingsRequest++;
    // Native save broadcasts may arrive after its response. An identical saved
    // value must not cancel a new preview made while that notification was in flight.
    if (JSON.stringify(settings.value) !== JSON.stringify(value)) {
      const previous = settings.value;
      const preserveTheme = currentPage.value === 'settings' && theme.value !== previous.theme && value.theme === previous.theme;
      const preserveStyle = currentPage.value === 'settings' && uiStyle.value !== previous.uiStyle && value.uiStyle === previous.uiStyle;
      const preserveFrosted = currentPage.value === 'settings' && frostedGlass.value !== (previous.frostedGlass ?? false) && (value.frostedGlass ?? false) === (previous.frostedGlass ?? false);
      const preserveVisual = currentPage.value === 'settings' && stageVisual.value !== (previous.stageVisual ?? 'orbit') && (value.stageVisual ?? 'orbit') === (previous.stageVisual ?? 'orbit');
      settings.value = {
        ...value,
        frostedGlass: value.frostedGlass ?? false,
        stageVisual: value.stageVisual ?? 'orbit',
        personalization: clonePersonalization(value.personalization),
        packageUpdates: clonePackageUpdateSettings(value.packageUpdates),
      };
      if (!preserveTheme) theme.value = value.theme;
      if (!preserveStyle) uiStyle.value = value.uiStyle;
      if (!preserveFrosted) frostedGlass.value = value.frostedGlass ?? false;
      if (!savingVisual && !preserveVisual) stageVisual.value = value.stageVisual ?? 'orbit';
      personalization.value = clonePersonalization(value.personalization);
    }
    // Native preference commands own companion window effects. Replaying them
    // from an asynchronous settings mirror can hide a newer menu or window.
  }
  function previewTheme(value: Theme) {
    theme.value = value;
    if (!host.available) settings.value = { ...settings.value, theme: value };
  }
  function previewStyle(value: UIStyle) {
    uiStyle.value = value;
    if (!host.available) settings.value = { ...settings.value, uiStyle: value };
  }
  function previewFrosted(value: boolean) {
    frostedGlass.value = value;
    if (!host.available) settings.value = { ...settings.value, frostedGlass: value };
  }
  function previewStageVisual(value: StageVisual) {
    stageVisual.value = value;
    if (!host.available) settings.value = { ...settings.value, stageVisual: value };
  }
  async function selectWorkspaceVisual(value: StageVisual) {
    if (disposed) return;
    if (!host.available) {
      previewStageVisual(value);
      return;
    }
    if (!settingsReady.value) return;
    const request = ++visualRequest;
    const before = settings.value;
    savingVisual = true;
    stageVisual.value = value;
    settingsError.value = '';
    try {
      const saved = await host.saveAppearance({ ...settings.value, stageVisual: value });
      if (disposed || request !== visualRequest) return;
      // A concurrent native notification may already contain newer, unrelated preferences.
      savingVisual = false;
      updateSettings(settings.value === before ? saved : { ...settings.value, stageVisual: saved.stageVisual });
      stageVisual.value = settings.value.stageVisual;
    } catch (error) {
      if (disposed || request !== visualRequest) return;
      savingVisual = false;
      stageVisual.value = settings.value.stageVisual;
      settingsError.value = errorMessage(error);
    }
  }

  function previewPersonalization(value: Personalization) {
    personalization.value = clonePersonalization(value);
    if (!host.available) {
      settings.value = { ...settings.value, personalization: clonePersonalization(value) };
      if (value.pet.enabled) companionRecall.value++;
    }
  }

  return {
    settings, settingsError, settingsReady, theme, uiStyle, stageVisual, frostedGlass, personalization,
    resolvedTheme, resolvedSurfaceEffects, companionRecall, updateSettings, loadSettings, subscribeSettings,
    previewTheme, previewStyle, previewFrosted, previewStageVisual, previewPersonalization, selectWorkspaceVisual,
  };
}
