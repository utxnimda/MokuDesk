/**
 * Scaffold a new architecture-compliant MokuDesk versioned module plugin.
 *
 * Usage:
 *   npm run plugin:new -- <module-id> "<显示名称>" [--style host|standalone|hybrid] [--type internal|external]
 */
import { copyFileSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { root } from './environment.mjs';
import { isReservedId } from './distribution.mjs';
import { validateManifest } from './module-pack.mjs';

const args = process.argv.slice(2);
let rawId = '';
let rawLabel = '';
let styleMode = 'host';
let pluginType = 'internal';

for (let i = 0; i < args.length; i++) {
  const tok = args[i];
  if (tok === '--style' && args[i + 1]) { styleMode = args[++i]; continue; }
  if (tok.startsWith('--style=')) { styleMode = tok.slice(8); continue; }
  if (tok === '--type' && args[i + 1]) { pluginType = args[++i]; continue; }
  if (tok.startsWith('--type=')) { pluginType = tok.slice(7); continue; }
  if (!tok.startsWith('--')) {
    if (!rawId) rawId = tok;
    else if (!rawLabel) rawLabel = tok;
  }
}

if (isReservedId(rawId) || !rawId || !/^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/.test(rawId) || rawId.length > 64) {
  console.error('用法：npm run plugin:new -- <module-id> "<显示名称>" [--style host|standalone|hybrid] [--type internal|external]');
  console.error('示例：npm run plugin:new -- my-notes "随手笔记" --style host');
  console.error('      npm run plugin:new -- my-webapp "外部工具" --type external --style hybrid');
  process.exit(1);
}
if (!['host', 'standalone', 'hybrid'].includes(styleMode)) {
  console.error(`不支持的 --style 参数：${styleMode}（仅支持 host | standalone | hybrid）。`);
  process.exit(1);
}
if (!['internal', 'external'].includes(pluginType)) {
  console.error(`不支持的 --type 参数：${pluginType}（仅支持 internal | external）。`);
  process.exit(1);
}

const moduleId = rawId;
const folder = moduleId.replaceAll('-', '_');
const label = (rawLabel && rawLabel.trim()) ? rawLabel.trim() : moduleId;
const htmlLabel = label.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('{', '&#123;');
if (label.length > 100) throw new Error('显示名称不能超过 100 字。');
const methodPrefix = moduleId.replaceAll('-', '');
const isExternal = pluginType === 'external';
const targetDir = isExternal
  ? join(root, 'plugins', moduleId, 'integrations', 'opendesk')
  : join(root, 'apps', 'features', folder);
const backendDir = isExternal
  ? join(root, 'plugins', moduleId, 'backend', folder)
  : join(targetDir, 'backend');
const testsDir = isExternal
  ? join(root, 'plugins', moduleId, 'tests')
  : join(targetDir, 'tests');

if (existsSync(targetDir) || (isExternal && (existsSync(backendDir) || existsSync(join(testsDir, 'test_service.py'))))) {
  console.error(`目录已存在，未覆盖：${targetDir}`);
  process.exit(1);
}

const manifest = validateManifest({
  schemaVersion: 1,
  id: moduleId,
  label,
  version: '0.1.0',
  hostApi: isExternal ? 2 : 1,
  ...(isExternal ? { webApp: true } : {}),
  target: 'windows-x64',
  frontend: 'frontend/index.html',
  worker: 'worker/module-worker.exe',
  methods: [`${methodPrefix}.ping`, `${methodPrefix}.state.get`, `${methodPrefix}.state.save`, ...(isExternal ? [`${methodPrefix}.preview`] : [])],
  dataSchema: 1,
  source: { commit: null, dirty: true },
});
mkdirSync(join(targetDir, 'frontend'), { recursive: true });
mkdirSync(backendDir, { recursive: true });
mkdirSync(testsDir, { recursive: true });
writeFileSync(join(targetDir, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n', 'utf8');

writeFileSync(join(targetDir, 'frontend/index.html'), `<!doctype html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${htmlLabel}</title></head>
<body><div id="app"></div><script type="module" src="/main.ts"></script></body>
</html>
`, 'utf8');

const sdkPrefix = isExternal ? '../../../../../apps/framework' : '../../../framework';
const backdropOpt = styleMode === 'standalone' ? 'opaque' : 'transparent';
const kitImport = styleMode === 'standalone'
  ? `import '${sdkPrefix}/frontend/src/themes.css';\nimport '${sdkPrefix}/module-sdk/src/surface.css';`
  : `import '${sdkPrefix}/frontend/src/themes.css';\nimport '${sdkPrefix}/module-sdk/src/surface.css';\nimport '${sdkPrefix}/module-sdk/src/lumen-kit.css';`;

writeFileSync(join(targetDir, 'frontend/main.ts'), `import { createApp } from 'vue';
import { createModuleBridge, errorMessage } from '${sdkPrefix}/module-sdk/src/index';
${kitImport}
import App from './App.vue';

const bridge = createModuleBridge({ backdrop: '${backdropOpt}' });
bridge.ready.then(() => createApp(App, { host: bridge.host }).mount('#app')).catch((error) => {
  const outlet = document.getElementById('app');
  if (outlet) {
    outlet.setAttribute('role', 'alert');
    outlet.textContent = errorMessage(error);
  }
});
`, 'utf8');

const hybridBlock = styleMode === 'hybrid' ? `
const followHost = ref(true);
function toggleStyleMode() {
  followHost.value = !followHost.value;
  void props.host.appearance?.setBackdrop(followHost.value ? 'transparent' : 'opaque');
}
` : '';

const hybridBtn = styleMode === 'hybrid'
  ? `<button type="button" class="md-btn" @click="toggleStyleMode">{{ followHost ? '当前：跟随主框架（点此切独立底）' : '当前：独立实底（点此跟随主框架）' }}</button>`
  : '';

writeFileSync(join(targetDir, 'frontend/App.vue'), `<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { errorMessage, type LimitedHost } from '${sdkPrefix}/module-sdk/src/index';

const props = defineProps<{ host: LimitedHost }>();
const note = ref('');
const status = ref('');
const error = ref('');
const busy = ref(false);${hybridBlock}${isExternal ? "\nconst preview = ref('');\nconst revision = ref(0);" : ''}

async function loadState() {
  busy.value = true;
  error.value = '';
  try {
    const res = await props.host.callWorker<{ note: string }>('${methodPrefix}.state.get', {});
    note.value = res.note ?? '';${isExternal ? `
    const endpoint = await props.host.callWorker<{ url: string }>('${methodPrefix}.preview', {});
    const url = new URL(endpoint.url);
    if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || url.username || url.password) {
      throw new Error('无效的本地预览地址。');
    }
    preview.value = url.href;` : ''}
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
    note.value = res.note;${isExternal ? '\n    revision.value++;' : ''}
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
  <main style="padding:20px;max-width:780px;margin:0 auto;display:grid;gap:14px">
    <section class="md-card" style="padding:18px 20px;display:grid;gap:12px">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
        <h3 style="margin:0;font-size:16px">${htmlLabel}</h3>
        <div style="display:flex;align-items:center;gap:8px">
          ${hybridBtn}
          <span class="md-badge">${moduleId} · ${styleMode}</span>
        </div>
      </div>
      <div v-if="error" role="alert" style="padding:8px 12px;border-radius:8px;background:var(--error-bg,#fee2e2);color:var(--error-text,#991b1b)">{{ error }}</div>
      <div v-if="status" role="status" style="padding:8px 12px;border-radius:8px;background:var(--success-bg,#dcfce7);color:var(--success-text,#166534)">{{ status }}</div>
      <label style="display:flex;flex-direction:column;gap:8px">
        <span style="font-size:12.5px;color:var(--muted)">本地持久示例内容（保存在 OPENDESK_MODULE_DATA_DIR）</span>
        <textarea v-model="note" class="md-input" rows="4" maxlength="2000" :disabled="busy" style="padding:10px;width:100%" />
      </label>
      <div><button class="md-btn md-btn-primary" :disabled="busy" @click="saveState">保存</button></div>${isExternal ? '\n      <iframe v-if="preview" :key="revision" :src="preview" title="已保存的内容" referrerpolicy="no-referrer" style="border:1px solid var(--border);width:100%;border-radius:8px" />' : ''}
    </section>
  </main>
</template>
`, 'utf8');

writeFileSync(join(backendDir, '__init__.py'), `"""${moduleId} MokuDesk plugin backend."""\n`, 'utf8');
if (isExternal) copyFileSync(new URL('./webapp-template.py', import.meta.url), join(backendDir, 'webapp.py'));

writeFileSync(join(backendDir, 'service.py'), `"""Worker methods for ${moduleId}. Data stays inside OPENDESK_MODULE_DATA_DIR."""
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
    registry.register('${methodPrefix}.state.save', state_save)${isExternal ? `
    from .webapp import register_preview
    register_preview(registry, '${methodPrefix}.preview', get_store)` : ''}
`, 'utf8');

const pyImport = isExternal ? `${folder}.service` : `apps.features.${folder}.backend.service`;
writeFileSync(join(testsDir, 'test_service.py'), `import tempfile
import unittest
from pathlib import Path
from ${pyImport} import PluginStore


class PluginStoreTests(unittest.TestCase):
    def test_roundtrip_persists_with_schema_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PluginStore(Path(tmp))
            self.assertEqual(store.get()['note'], '')
            saved = store.save('hello mokudesk')
            self.assertEqual(saved['schemaVersion'], 1)
            self.assertEqual(store.get()['note'], 'hello mokudesk')


if __name__ == '__main__':
    unittest.main()
`, 'utf8');

console.log(`已创建插件脚手架：${targetDir}（type=${pluginType}, style=${styleMode}）`);
console.log('\n下一步（可直接手工执行或交由 manage-mokudesk-plugins / create-opendesk-plugin Skill 编排）：');
const regArgs = isExternal
  ? `npm run plugin:ops -- register --id ${moduleId} --source-path plugins/${moduleId}/integrations/opendesk --python-path plugins/${moduleId}/backend --backend ${folder}.service`
  : `npm run plugin:ops -- register --id ${moduleId}`;
console.log(`1. 登记本地源码（默认不公开）：${regArgs}`);
console.log(`2. 检查边界与类型：npm run plugin:ops -- doctor --id ${moduleId}`);
console.log(`3. 打包 .ndpkg：   npm run plugin:ops -- build --id ${moduleId}`);
console.log(`4. 本地导入：npm run plugin:ops -- import --file .cache/local-modules/${moduleId}/0.1.0/${moduleId}-0.1.0.ndpkg`);
