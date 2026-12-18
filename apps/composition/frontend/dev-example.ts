import { createApp } from 'vue';
import example from '../../features/_examples/dev-example/frontend/module';
import ModuleFrame from '../../framework/frontend/src/components/ModuleFrame.vue';
import { host } from '../../framework/frontend/src/core/host';
import { buildModuleRegistry } from '../../framework/frontend/src/core/modules';

// Dedicated dev:example preview. Production discovers packages through the desktop catalog.
export function mountExample() {
  const [definition] = buildModuleRegistry([example], {
    development: import.meta.env.DEV,
    enableExamples: import.meta.env.VITE_ENABLE_EXAMPLE_MODULE === '1',
  });
  if (!definition) throw new Error('Development example is disabled');
  document.documentElement.dataset.uiStyle = 'lumen';
  document.documentElement.dataset.theme = 'ocean';
  createApp(ModuleFrame, { definition, services: { host } }).mount('#app');
}
