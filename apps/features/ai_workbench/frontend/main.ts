import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '../../../framework/module-sdk/src/index';
import '../../../framework/frontend/src/styles.css';
import '../../../framework/module-sdk/src/surface.css';
import './style.css';
import Workbench from './Workbench.vue';

const bridge = createModuleBridge();
bridge.ready.then(() => createApp(Workbench, { host: bridge.host }).mount('#app')).catch((error) => {
  const outlet = document.getElementById('app');
  if (outlet) { outlet.setAttribute('role', 'alert'); outlet.textContent = errorMessage(error); }
});
