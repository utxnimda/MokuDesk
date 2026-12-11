import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '../../../framework/module-sdk/src/index';
import '../../../framework/frontend/src/styles.css';
import '../../../framework/module-sdk/src/surface.css';
import '../../../framework/module-sdk/src/lumen-kit.css';
import './style.css';
import PartnerApp from './PartnerApp.vue';

const bridge = createModuleBridge({ petPortraits: true, backdrop: 'transparent' });
bridge.ready.then(() => createApp(PartnerApp, { host: bridge.host }).mount('#app')).catch(error => {
  const outlet = document.getElementById('app');
  if (outlet) {
    outlet.setAttribute('role', 'alert');
    outlet.textContent = errorMessage(error);
  }
});
