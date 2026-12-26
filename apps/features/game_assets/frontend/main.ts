import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '../../../framework/module-sdk/src/index';
import '../../../framework/frontend/src/themes.css';
import '../../../framework/module-sdk/src/surface.css';
import '../../../framework/module-sdk/src/lumen-kit.css';
import App from './App.vue';

const bridge = createModuleBridge({ backdrop: 'transparent', visibility: true });
bridge.ready.then(() => createApp(App, { host: bridge.host }).mount('#app')).catch((error) => {
  const outlet = document.getElementById('app');
  if (outlet) {
    outlet.setAttribute('role', 'alert');
    outlet.textContent = errorMessage(error);
  }
});
