import { delimiter, join } from 'node:path';
import { root, pythonExecutable, run } from '../../scripts/environment.mjs';

const project = join(root, 'plugins', 'ue-launcher');
run(process.execPath, [join(root, 'node_modules/vue-tsc/bin/vue-tsc.js'), '--noEmit', '-p', join(project, 'tsconfig.json')]);
run(process.execPath, [join(root, 'node_modules/vitest/vitest.mjs'), 'run', '--config', join(project, 'vitest.config.ts')]);
run(pythonExecutable(), ['-X', 'utf8', '-m', 'unittest', 'discover', '-s', join(project, 'tests'), '-v'], {
  env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1',
    PYTHONPATH: [join(project, 'backend'), join(root, 'apps/framework/worker')].join(delimiter) },
});
