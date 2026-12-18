import { computed, nextTick, ref, watch, type Ref } from 'vue';
import { moduleRoute, resolveRoute, type Route } from './navigation';
import { canOpenPackage, type PackageCatalog } from './packages';

export function useNavigation(catalog: Ref<PackageCatalog>) {
  const route = ref<Route>('workspace');
  const settingsInitialSection = ref<string>('style');
  const packagesInitialTab = ref<'installed' | 'library'>('installed');
  const content = ref<HTMLElement | null>(null);
  const visited = ref(new Set<string>());
  const modules = computed(() => catalog.value.modules.filter(canOpenPackage));
  const mountedModules = computed(() => modules.value.filter((module) => visited.value.has(module.id)));
  const resolvedRoute = computed(() => resolveRoute(route.value, modules.value));
  const currentPage = computed(() => resolvedRoute.value.page);
  const selectedModule = computed(() => resolvedRoute.value.selected);
  const pageLabel = computed(() => (currentPage.value ? { workspace: '工作台', packages: '功能管理', diagnostics: '运行诊断', settings: '设置', version: '版本与更新' }[currentPage.value] : selectedModule.value?.label ?? '工作台'));

  watch(modules, available => {
    const ids = new Set(available.map(item => item.id));
    for (const id of visited.value) if (!ids.has(id)) visited.value.delete(id);
    if (typeof route.value !== 'string' && !ids.has(route.value.id)) route.value = 'packages';
  }, { flush: 'sync' });

  function openModule(id: string, focus: boolean) {
    if (!modules.value.some(module => module.id === id)) return;
    if (focus) navigateModule(id);
    else visited.value.add(id);
  }

  function openUpdateSettings() {
    settingsInitialSection.value = 'updates';
    navigate('settings');
  }
  function navigateModule(id: string) {
    navigate(moduleRoute(id));
  }
  function navigate(page: Route) {
    if (page !== 'settings') settingsInitialSection.value = 'style';
    if (page !== 'packages') packagesInitialTab.value = 'installed';
    route.value = page;
    if (typeof page !== 'string' && selectedModule.value) visited.value.add(page.id);
    void nextTick(() => { content.value?.scrollTo({ top: 0, behavior: 'instant' }); });
  }

  return {
    route, settingsInitialSection, packagesInitialTab, content, modules, mountedModules, currentPage,
    selectedModule, pageLabel, openModule, openUpdateSettings, navigateModule, navigate,
  };
}
