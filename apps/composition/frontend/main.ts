import { createApp } from 'vue';
import App from '../../framework/frontend/src/App.vue';
import ModuleSurfaceApp from '../../framework/frontend/src/components/ModuleSurfaceApp.vue';
import DesktopCompanionApp from '../../framework/frontend/src/companions/DesktopCompanionApp.vue';
import DesktopSmartPanel from '../../framework/frontend/src/companions/DesktopSmartPanel.vue';
import DesktopCompanionMenuApp from '../../framework/frontend/src/companions/DesktopCompanionMenuApp.vue';
import { companions } from './companions';
import { installContextMenuPolicy } from '../../framework/frontend/src/core/context-menu';
import '../../framework/frontend/src/styles.css';
import '../../framework/frontend/src/companions/companion.css';

const releaseContextMenuPolicy = installContextMenuPolicy(document);
if (import.meta.hot) import.meta.hot.dispose(releaseContextMenuPolicy);

const surface = new URLSearchParams(window.location.search).get('surface');
if (new URLSearchParams(window.location.search).get('window') === 'companion-panel') {
  document.documentElement.dataset.surface = 'companion-panel';
  createApp(DesktopSmartPanel).mount('#app');
} else if (surface === 'module-surface') {
  document.documentElement.dataset.surface = 'module-surface';
  createApp(ModuleSurfaceApp).mount('#app');
} else if (surface === 'companion-menu') {
  document.documentElement.dataset.surface = 'companion-menu';
  createApp(DesktopCompanionMenuApp, { catalog: companions }).mount('#app');
} else if (surface === 'companion') {
  document.documentElement.dataset.surface = 'companion';
  createApp(DesktopCompanionApp, { catalog: companions }).mount('#app');
} else if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_EXAMPLE_MODULE === '1') {
  void import('./dev-example').then(({ mountExample }) => mountExample()).catch(error => {
    console.error('Development example failed', error);
    document.querySelector('#app')!.textContent = '开发示例加载失败，请检查开发服务器日志。';
  });
} else {
  createApp(App, { companions }).mount('#app');
}
