import { npm } from './environment.mjs';
for (const script of ['version:check', 'test:versioning', 'typecheck', 'test:architecture', 'test:frontend', 'test:worker', 'test:registration', 'test:companion-studio', 'test:game-assets', 'test:dsh', 'test:t3-code', 'test:partner', 'test:ue-launcher']) {
  console.log('\nChecking ' + script);
  npm(['run', script]);
}
