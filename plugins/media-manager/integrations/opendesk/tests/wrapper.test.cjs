const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Use the MokuDesk root's locked TypeScript dependency, including when this test
// is invoked from another working directory.
const hostRoot = process.env.OPENDESK_TEST_ROOT || process.argv[2];
let typescript;
try {
  typescript = require(require.resolve('typescript', {
    paths: hostRoot ? [path.resolve(hostRoot)] : [__dirname, process.cwd()],
  }));
} catch (error) {
  throw new Error('Set OPENDESK_TEST_ROOT to an MokuDesk checkout with locked TypeScript installed.', { cause: error });
}
const source = fs.readFileSync(path.join(__dirname, '../frontend/main.ts'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));

test('inner documents use the host palette for text, surfaces and accents', () => {
  const project = hostRoot || path.resolve(__dirname, '../../../../..');
  const host = fs.readFileSync(path.join(project, 'apps/framework/frontend/src/themes.css'), 'utf8');
  const inner = fs.readFileSync(path.join(__dirname, '../../../apps/framework/frontend/styles/app.css'), 'utf8');
  function readTokens(css, selector) {
    const block = css.split(selector + ' {')[1].split('}')[0];
    return Object.fromEntries([...block.matchAll(/--([\w-]+):\s*([^;]+);/g)]
      .map(([, key, value]) => [key, value.replace(/\s+/g, ' ').trim()]));
  }
  for (const theme of ['ocean', 'sakura', 'light', 'dark', 'dusk']) {
    const expected = readTokens(host, `[data-theme-preview="${theme}"]`);
    const actual = readTokens(inner, `html[data-mokudesk-theme="${theme}"]`);
    if (theme === 'dusk' || theme === 'dark') {
      assert.equal(actual['btn-on-accent'], '#0b0e15');
      assert.match(inner, /html\[data-mokudesk-theme\] \.btn\.primary\s*\{[^}]*color:\s*var\(--on-accent\)/);
    }
    for (const key of ['bg', 'bg-ambient', 'surface', 'surface-soft', 'control-border', 'border',
      'text', 'muted', 'accent', 'accent-gradient', 'accent-glow', 'shadow']) {
      assert.ok(expected[key], key);
      assert.equal(actual[key], expected[key], `${theme}: --${key}`);
    }
  }
});

async function fixture(configured = false) {
  const elements = new Map(), timers = new Map(), calls = [], frames = [];
  const windowListeners = new Map(), posted = [], backdrops = [];
  const appearance = { theme: 'sakura', uiStyle: 'lumen', backdrop: 'transparent', frosted: true };
  let appearanceListener;
  let nextTimer = 0, configureFailure = null, presentationFailure = null;
  let session = { url: 'http://127.0.0.1:45678/#nimda_session=synthetic', mode: 'embedded', configured };
  class Element {
    constructor(tag) {
      this.tagName = tag;
      this.hidden = false;
      this.disabled = false;
      this.value = '';
      this.textContent = '';
      this.children = [];
      this.attributes = {};
      this.listeners = new Map();
      this.navigations = 0;
      this.contentDocument = { unsavedInput: '' };
      this.contentWindow = { postMessage(value, origin) { posted.push({ value, origin }); } };
    }
    set src(value) { this.source = value; this.navigations++; }
    get src() { return this.source; }
    setAttribute(name, value) { this.attributes[name] = value; }
    addEventListener(name, callback) {
      const listeners = this.listeners.get(name) || [];
      listeners.push(callback);
      this.listeners.set(name, listeners);
    }
    appendChild(child) { this.children.push(child); }
    async dispatch(name) {
      for (const callback of this.listeners.get(name) || []) await callback({ preventDefault() {} });
      await settle();
    }
  }
  const bridge = {
    ready: Promise.resolve(),
    dispose() {},
    host: {
      appearance: {
        getSnapshot: () => appearance,
        onChange(fn) { appearanceListener = fn; return () => { appearanceListener = null; }; },
        async setBackdrop(value) { appearance.backdrop = value; backdrops.push(value); appearanceListener(appearance); },
      },
      async callWorker(method, params) {
        calls.push({ method, params });
        if (method === 'nimda.configure') {
          if (configureFailure) throw new Error(configureFailure);
          session = { ...session, configured: true, workspace: params.workspace };
        } else if (method === 'nimda.presentation') {
          if (presentationFailure) throw new Error(presentationFailure);
          session = { ...session, mode: params.mode };
        } else if (method !== 'nimda.status') {
          throw new Error('Unexpected worker method: ' + method);
        }
        return { ...session };
      },
    },
  };
  const context = {
    exports: {}, URL, console,
    require(name) {
      if (name === '@opendesk/module-sdk') return { createModuleBridge: () => bridge, errorMessage: error => error.message };
      if (name === './style.css') return {};
      throw new Error('Unexpected wrapper import: ' + name);
    },
    document: {
      getElementById(id) {
        if (!elements.has(id)) elements.set(id, new Element(id));
        return elements.get(id);
      },
      createElement(tag) {
        const element = new Element(tag);
        if (tag === 'iframe') frames.push(element);
        return element;
      },
    },
    window: { addEventListener(type, fn) { windowListeners.set(type, fn); }, removeEventListener(type) { windowListeners.delete(type); } },
    setTimeout(callback) { const id = ++nextTimer; timers.set(id, callback); return id; },
    clearTimeout(id) { timers.delete(id); },
  };
  const compiled = typescript.transpileModule(source, {
    compilerOptions: { target: typescript.ScriptTarget.ES2022, module: typescript.ModuleKind.CommonJS },
    fileName: 'wrapper.ts',
  });
  vm.runInNewContext(compiled.outputText, context, { filename: 'wrapper.js' });
  await settle();
  return {
    elements, calls, frames, posted, backdrops, windowListeners,
    setHostTheme(value) { appearance.theme = value; appearanceListener(appearance); },
    failConfiguration(message) { configureFailure = message; },
    failPresentation(message) { presentationFailure = message; },
    async poll() {
      assert.equal(timers.size, 1, 'the wrapper must own one status polling timer');
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      await callback();
      await settle();
    },
  };
}

test('requesting selection on restart leaves the current document mounted', async () => {
  const f = await fixture(true);
  const button = f.elements.get('choose-on-restart');
  assert.ok(button && !button.hidden);
  await button.dispatch('click');
  assert.equal(f.calls.at(-1).method, 'nimda.configure');
  assert.equal(f.calls.at(-1).params.chooseOnRestart, true);
  assert.equal(f.frames.length, 1);
  assert.equal(f.frames[0].navigations, 1);
});

test('host updates reach the single inner frame and only that service may negotiate its backdrop', async () => {
  const f = await fixture(true);
  const frame = f.frames[0], origin = 'http://127.0.0.1:45678';
  await frame.dispatch('load');
  assert.equal(f.posted.at(-1).origin, origin);
  assert.equal(f.posted.at(-1).value.theme, 'sakura');
  await f.elements.get('popup').dispatch('click');
  assert.equal(f.elements.get('viewport').hidden, true);
  f.setHostTheme('dark');
  assert.equal(f.posted.at(-1).value.theme, 'dark');
  f.setHostTheme('dusk');
  assert.equal(f.posted.at(-1).value.theme, 'dusk');
  const negotiate = (source, origin, mode) => f.windowListeners.get('message')({ source, origin, data: { type: 'nimda:appearance-mode', mode } });
  negotiate({}, origin, 'independent');
  negotiate(frame.contentWindow, 'http://127.0.0.1:18181', 'independent');
  negotiate(frame.contentWindow, origin, 'unknown');
  assert.deepEqual(f.backdrops, []);
  negotiate(frame.contentWindow, origin, 'independent');
  assert.equal(f.posted.at(-1).value.transparentHost, false);
  negotiate(frame.contentWindow, origin, 'host');
  assert.deepEqual(f.backdrops, ['opaque', 'transparent']);
  f.windowListeners.get('pagehide')();
  assert.equal(f.windowListeners.has('message'), false);
});

test('configuration errors survive successful status polling until the user edits or retries', async () => {
  const f = await fixture();
  const workspace = f.elements.get('workspace'), error = f.elements.get('error');
  workspace.value = 'C:/synthetic-workspace';
  f.failConfiguration('Choose an existing Nimda workspace.');
  await f.elements.get('configuration').dispatch('submit');
  assert.equal(error.textContent, 'Choose an existing Nimda workspace.');
  for (let index = 0; index < 3; index++) await f.poll();
  assert.equal(f.calls.filter(call => call.method === 'nimda.status').length, 4);
  assert.equal(error.hidden, false);
  assert.equal(error.textContent, 'Choose an existing Nimda workspace.');
  assert.equal(f.frames.length, 0);

  await workspace.dispatch('input');
  assert.equal(error.hidden, true);
  await f.elements.get('configuration').dispatch('submit');
  await f.poll();
  assert.equal(error.hidden, false);
  f.failConfiguration(null);
  await f.elements.get('configuration').dispatch('submit');
  await f.poll();
  assert.equal(error.textContent, '');
  assert.equal(error.hidden, true);
  assert.equal(f.frames.length, 1);
});

test('presentation errors survive status polling and a successful retry clears them', async () => {
  const f = await fixture(true), error = f.elements.get('error');
  f.failPresentation('The desktop window is still starting.');
  await f.elements.get('popup').dispatch('click');
  await f.poll();
  assert.equal(error.hidden, false);
  assert.equal(error.textContent, 'The desktop window is still starting.');
  assert.equal(f.elements.get('viewport').hidden, false);
  f.failPresentation(null);
  await f.elements.get('popup').dispatch('click');
  await f.poll();
  assert.equal(error.hidden, true);
  assert.equal(f.elements.get('detached').hidden, false);
});

test('popup and embedded transitions retain one iframe, its document and unsaved input', async () => {
  const f = await fixture(true), viewport = f.elements.get('viewport');
  const frame = f.frames[0], document = frame.contentDocument;
  document.unsavedInput = 'Unsaved synthetic draft';
  for (const mode of ['popup', 'embedded', 'popup']) {
    await f.elements.get(mode).dispatch('click');
    await f.poll();
    assert.equal(viewport.hidden, mode === 'popup');
    assert.equal(f.elements.get('detached').hidden, mode !== 'popup');
    assert.equal(f.frames.length, 1);
    assert.equal(viewport.children.length, 1);
    assert.equal(viewport.children[0], frame);
    assert.equal(frame.contentDocument, document);
    assert.equal(frame.navigations, 1);
    assert.equal(document.unsavedInput, 'Unsaved synthetic draft');
  }
  await f.elements.get('return').dispatch('click');
  assert.equal(viewport.hidden, false);
  assert.equal(viewport.children[0], frame);
  assert.equal(frame.navigations, 1);
});
