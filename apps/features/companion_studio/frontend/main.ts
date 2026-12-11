import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '../../../framework/module-sdk/src/index';
import '../../../framework/frontend/src/styles.css';
import '../../../framework/module-sdk/src/surface.css';
import '../../../framework/module-sdk/src/lumen-kit.css';
import './style.css';
import StudioApp from './StudioApp.vue';

const bridge = createModuleBridge({ companions: true, backdrop: 'transparent' });
bridge.ready.then(() => createApp(StudioApp, { host: bridge.host }).mount('#app')).catch(error => {
  const outlet = document.getElementById('app');
  if (outlet) {
    outlet.setAttribute('role', 'alert');
    outlet.textContent = errorMessage(error);
  }
});
