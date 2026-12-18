import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '../../../framework/module-sdk/src/index';
import '../../../framework/frontend/src/themes.css';
import '../../../framework/module-sdk/src/surface.css';
import MobilePartnerApp from './MobilePartnerApp.vue';

const bridge = createModuleBridge({ visibility: true, backdrop: 'transparent' });
bridge.ready
  .then(() => createApp(MobilePartnerApp, { host: bridge.host }).mount('#app'))
  .catch((error) => {
    const outlet = document.getElementById('app');
    if (outlet) {
      outlet.setAttribute('role', 'alert');
      outlet.style.padding = '16px';
      outlet.textContent = errorMessage(error);
    }
  });
