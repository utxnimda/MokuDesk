import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '../../../framework/module-sdk/src/index';
import '../../../framework/frontend/src/styles.css';
import '../../../framework/module-sdk/src/surface.css';
import './style.css';
import ProgramIndexPage from './ProgramIndexPage.vue';

const bridge = createModuleBridge();
bridge.ready.then(() => createApp(ProgramIndexPage, { host: bridge.host }).mount('#app')).catch(error => {
  const outlet = document.getElementById('app');
  if (outlet) {
    outlet.className = 'alert alert-error';
    outlet.setAttribute('role', 'alert');
    outlet.textContent = errorMessage(error);
  }
});
