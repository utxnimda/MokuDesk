import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';
import vue from '@vitejs/plugin-vue';

export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { '@opendesk/module-sdk': fileURLToPath(new URL('../../apps/framework/module-sdk/src/index.ts', import.meta.url)) } },
  test: {
    environment: 'node',
    include: ['plugins/deepseek-harness/tests/**/*.test.ts'],
  },
});
