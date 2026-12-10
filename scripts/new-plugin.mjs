/** Scaffold a new architecture-compliant OpenDesk versioned module plugin. */
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { root } from './environment.mjs';

const [, , rawId, rawLabel] = process.argv;
if (!rawId || !/^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/.test(rawId) || rawId.length > 64) {
  console.error('用法：npm run plugin:new -- <module-id> "<显示名称>"');
  console.error('示例：npm run plugin:new -- my-notes "随手笔记"');
  console.error('要求：module-id 只能包含小写字母、数字和连字符（如 my-notes）。');
  process.exit(1);
}

const moduleId = rawId;
const folder = moduleId.replaceAll('-', '_');
const label = (rawLabel && rawLabel.trim()) ? rawLabel.trim() : moduleId;
const methodPrefix = moduleId.replaceAll('-', '');
const targetDir = join(root, 'apps/features', folder);

if (existsSync(targetDir)) {
  console.error(`目录已存在，未覆盖：${targetDir}`);
  process.exit(1);
}

mkdirSync(join(targetDir, 'frontend'), { recursive: true });
mkdirSync(join(targetDir, 'backend'), { recursive: true });
mkdirSync(join(targetDir, 'tests'), { recursive: true });

writeFileSync(join(targetDir, 'manifest.json'), JSON.stringify({
  schemaVersion: 1,
  id: moduleId,
  label,
  version: '0.1.0',
  hostApi: 1,
  target: 'windows-x64',
  frontend: 'frontend/index.html',
  worker: 'worker/module-worker.exe',
  methods: [`${methodPrefix}.ping`, `${methodPrefix}.state.get`, `${methodPrefix}.state.save`],
  dataSchema: 1,
  source: { commit: null, dirty: true },
}, null, 2) + '\n', 'utf8');

writeFileSync(join(targetDir, 'frontend/index.html'), `<!doctype html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${label}</title></head>
<body><div id="app"></div><script type="module" src="/main.ts"></script></body>
</html>
`, 'utf8');

writeFileSync(join(targetDir, 'frontend/main.ts'), `import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '../../../framework/module-sdk/src/index';
import '../../../framework/frontend/src/styles.css';
import '../../../framework/module-sdk/src/surface.css';
import App from './App.vue';

const bridge = createModuleBridge();
bridge.ready.then(() => createApp(App, { host: bridge.host }).mount('#app')).catch((error) => {
  const outlet = document.getElementById('app');
  if (outlet) {
    outlet.setAttribute('role', 'alert');
    outlet.textContent = errorMessage(error);
  }
});
`, 'utf8');

writeFileSync(join(targetDir, 'frontend/App.vue'), `<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';

const props = defineProps<{ host: LimitedHost }>();
const note = ref('');
const status = ref('');
const error = ref('');
const busy = ref(false);

async function loadState() {
  busy.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ note: string }>('${methodPrefix}.state.get', {});
    note.value = res.note ?? '';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

async function saveState() {
  busy.value = true;
  error.value = '';
  status.value = '';
  try {
    const res = await props.host.callWorker<{ note: string }>('${methodPrefix}.state.save', { note: note.value });
    note.value = res.note;
    status.value = '已保存到本模块隔离数据目录。';
  } catch (cause) {
    error.value = errorMessage(cause);
  } finally {
    busy.value = false;
  }
}

onMounted(() => void loadState());
</script>

<template>
  <main class="page-stack" style="padding:20px;max-width:760px;margin:0 auto">
    <section class="panel">
      <div class="panel-heading"><h3>${label}</h3><span class="panel-caption">${moduleId}</span></div>
      <div v-if="error" class="alert alert-error" role="alert">{{ error }}</div>
      <div v-if="status" class="alert alert-success" role="status">{{ status }}</div>
      <label style="display:flex;flex-direction:column;gap:8px;margin-bottom:14px">
        <span>本地持久示例内容（保存在 OPENDESK_MODULE_DATA_DIR）</span>
        <textarea v-model="note" rows="4" maxlength="2000" :disabled="busy" style="padding:10px;border:1px solid var(--control-border);border-radius:8px;background:var(--bg);color:var(--text)" />
      </label>
      <button class="button button-primary" :disabled="busy" @click="saveState">保存</button>
    </section>
  </main>
</template>
`, 'utf8');

writeFileSync(join(targetDir, 'backend/__init__.py'), `"""${label} OpenDesk plugin backend."""\n`, 'utf8');

writeFileSync(join(targetDir, 'backend/service.py'), `"""Worker methods for ${moduleId}. Data stays inside OPENDESK_MODULE_DATA_DIR."""
from __future__ import annotations

import os
from pathlib import Path

from opendesk_worker.ai_storage import MISSING, config_lock, read_json, write_json
from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodRegistry, MethodResult


class PluginStore:
    def __init__(self, data_dir: Path):
        if not data_dir.is_absolute():
            raise ProtocolError('DATA_DIRECTORY', '数据目录必须是绝对路径。')
        data_dir.mkdir(parents=True, exist_ok=True)
        self._file = data_dir / 'state.json'
        self._lock = data_dir / 'state.lock'

    def get(self) -> dict:
        with config_lock(self._lock):
            raw = read_json(self._file, 64 * 1024)
            if raw is MISSING or not isinstance(raw, dict) or raw.get('schemaVersion') != 1:
                return {'schemaVersion': 1, 'note': ''}
            return {'schemaVersion': 1, 'note': str(raw.get('note') or '')}

    def save(self, note: str) -> dict:
        if not isinstance(note, str) or len(note) > 2000:
            raise ProtocolError('INVALID_PARAMS', 'note 必须是不超过 2000 字的字符串。')
        state = {'schemaVersion': 1, 'note': note}
        with config_lock(self._lock):
            write_json(self._file, state)
        return state


def register(registry: MethodRegistry) -> None:
    store: PluginStore | None = None

    def get_store() -> PluginStore:
        nonlocal store
        if store is None:
            directory = Path(os.environ.get('OPENDESK_MODULE_DATA_DIR', ''))
            if not directory.is_absolute():
                raise ProtocolError('DATA_DIRECTORY', '宿主未提供模块数据目录。')
            store = PluginStore(directory)
        return store

    def ping(params: dict) -> MethodResult:
        if params:
            raise ProtocolError('INVALID_PARAMS', 'ping 不接受参数。')
        return MethodResult({'ok': True, 'module': '${moduleId}'})

    def state_get(params: dict) -> MethodResult:
        if params:
            raise ProtocolError('INVALID_PARAMS', 'state.get 不接受参数。')
        return MethodResult(get_store().get())

    def state_save(params: dict) -> MethodResult:
        if set(params.keys()) != {'note'}:
            raise ProtocolError('INVALID_PARAMS', 'state.save 仅接受 note 字段。')
        return MethodResult(get_store().save(params['note']))

    registry.register('${methodPrefix}.ping', ping)
    registry.register('${methodPrefix}.state.get', state_get)
    registry.register('${methodPrefix}.state.save', state_save)
`, 'utf8');

writeFileSync(join(targetDir, 'tests/test_service.py'), `import tempfile
import unittest
from pathlib import Path
from apps.features.${folder}.backend.service import PluginStore


class PluginStoreTests(unittest.TestCase):
    def test_roundtrip_persists_with_schema_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PluginStore(Path(tmp))
            self.assertEqual(store.get()['note'], '')
            saved = store.save('hello opendesk')
            self.assertEqual(saved['schemaVersion'], 1)
            self.assertEqual(store.get()['note'], 'hello opendesk')


if __name__ == '__main__':
    unittest.main()
`, 'utf8');

console.log(`已创建插件脚手架：apps/features/${folder}`);
console.log('\n下一步（将模块登记到构建清单后即可打包 .ndpkg）：');
console.log(`1. 在 scripts/distribution.mjs 的 MODULE_DEFINITIONS 加入：`);
console.log(`   '${moduleId}': Object.freeze({ folder: '${folder}', backend: 'apps.features.${folder}.backend.service', marker: '${moduleId}', testFixture: false }),`);
console.log(`2. 在 config/distribution.json 的 publicModules 加入 "${moduleId}"`);
console.log(`3. 构建页签包：npm run build:module -- ${moduleId}`);
console.log(`4. 检查边界与类型：npm run test:architecture && npm run typecheck`);
