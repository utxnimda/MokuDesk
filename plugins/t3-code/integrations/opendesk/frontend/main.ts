import { createApp } from 'vue';
import { createModuleBridge } from '@opendesk/module-sdk';
import App from './App.vue';
import './style.css';

const bridge = createModuleBridge({ backdrop: 'transparent', visibility: true });
const app = createApp(App, { bridge });
app.mount('#app');

window.addEventListener(
  'pagehide',
  () => {
    app.unmount();
    bridge.dispose();
  },
  { once: true },
);
