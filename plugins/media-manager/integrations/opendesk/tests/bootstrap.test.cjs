const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../nimda_opendesk/bootstrap.js'), 'utf8');

async function fixture(options = {}) {
  const requests = [], responses = [];
  const listeners = new Map(), timers = new Map();
  class Element {
    constructor() { this.attributes = {}; this.style = {}; }
    setAttribute(name, value) { this.attributes[name] = value; }
    appendChild() {}
  }
  class HTMLImageElement extends Element {}
  class HTMLAnchorElement extends Element {}
  for (const [type, key] of [[HTMLImageElement, 'src'], [HTMLAnchorElement, 'href']]) {
    Object.defineProperty(type.prototype, key, { configurable: true, get() { return this.attributes[key]; }, set(value) { this.attributes[key] = value; } });
  }
  class Storage {
    constructor() { this.values = new Map(); }
    getItem(key) { return this.values.get(key) ?? null; }
    setItem(key, value) { this.values.set(key, String(value)); }
    removeItem(key) { this.values.delete(key); }
  }
  const origin = 'http://127.0.0.1:45678';
  class BrowserRequest extends Request {
    constructor(input, init) { super(typeof input === 'string' ? new URL(input, origin + '/').href : input, init); }
  }
  const context = { console, URL, URLSearchParams, Headers, Request: BrowserRequest, Response, Promise,
    Storage, localStorage: new Storage(), sessionStorage: new Storage(), Element, HTMLImageElement, HTMLAnchorElement,
    location: { origin, href: origin + '/#nimda_session=synthetic-token', hash: '#nimda_session=synthetic-token', pathname: '/', search: '' },
    history: { replaceState() {} }, parent: options.parent,
    addEventListener(type, fn) { listeners.set(type, fn); }, removeEventListener(type) { listeners.delete(type); },
    setInterval(fn) { timers.set(1, fn); return 1; }, clearInterval(id) { timers.delete(id); },
    document: { getElementById() { return null; }, createElement() { return new Element(); }, body: new Element(),
      addEventListener() {}, removeEventListener() {} },
    fetch: async (input, init) => {
      const request = input instanceof Request ? input : new BrowserRequest(input, init);
      requests.push(request);
      let body = {};
      if (options.session && request.url.endsWith('/__opendesk/appearance')) {
        if (request.method === 'POST') options.session.host = await request.json();
        else body = options.session;
      }
      const response = new Response(JSON.stringify(body), { status: request.url.includes('/failure') ? 409 : 200, headers: { 'Content-Type': 'application/json' } });
      responses.push(response);
      return response;
    } };
  context.window = context;
  vm.runInNewContext(source, context, { filename: 'bootstrap.js' });
  await context.NimdaOpenDeskReady;
  requests.length = 0; responses.length = 0;
  return { context, requests, responses, origin, listeners, timers };
}

test('a hidden frame relays only valid parent snapshots and the native window reads them without transparency', async () => {
  const session = { host: null, preferences: { 'jp-tv-browse-theme': 'forest' } };
  const parentOrigin = 'http://127.0.0.1:44567';
  const parent = { messages: [], postMessage(value, target) { this.messages.push({ value, target }); } };
  const frame = await fixture({ session, parent });
  frame.context.location.ancestorOrigins = [parentOrigin];
  frame.context.document.hidden = true;
  const receive = (source, origin, theme, uiStyle) => frame.listeners.get('message')({
    source, origin, data: { type: 'mokudesk:appearance', theme, uiStyle, frosted: true, transparentHost: true },
  });
  receive({}, parentOrigin, 'dark', 'lumen');
  receive(parent, 'http://127.0.0.1:42222', 'dark', 'lumen');
  receive(parent, parentOrigin, 'bogus', 'lumen');
  assert.equal(frame.requests.length, 0);
  receive(parent, parentOrigin, 'sakura', 'fractal');
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(session.host, { theme: 'sakura', uiStyle: 'fractal', frosted: true });
  assert.equal(frame.requests.at(-1).headers.get('X-Nimda-Session'), 'synthetic-token');
  frame.context.NimdaOpenDeskAdapter.appearance.reportMode('independent');
  assert.equal(parent.messages.at(-1).target, parentOrigin);
  assert.equal(parent.messages.at(-1).value.mode, 'independent');

  const popup = await fixture({ session });
  const seen = [];
  const stop = popup.context.NimdaOpenDeskAdapter.appearance.watch((host, prefs) => seen.push({ host, prefs }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(seen.at(-1).host.theme, 'sakura');
  assert.equal(seen.at(-1).host.transparentHost, undefined);
  assert.equal(seen.at(-1).prefs['jp-tv-browse-theme'], 'forest');
  receive(parent, parentOrigin, 'dark', 'lumen');
  await new Promise(resolve => setImmediate(resolve));
  await popup.timers.get(1)();
  assert.equal(seen.at(-1).host.theme, 'dark');
  for (const theme of ['ocean', 'sakura', 'light', 'dark', 'dusk']) {
    receive(parent, parentOrigin, theme, 'lumen');
    await new Promise(resolve => setImmediate(resolve));
    await popup.timers.get(1)();
    assert.equal(seen.at(-1).host.theme, theme);
    const reopened = await fixture({ session });
    let initial;
    const dispose = reopened.context.NimdaOpenDeskAdapter.appearance.watch(host => { initial = host; });
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(initial.theme, theme);
    assert.equal(initial.transparentHost, undefined);
    dispose();
  }
  receive(parent, parentOrigin, 'unknown', 'lumen');
  assert.equal(session.host.theme, 'dusk');
  stop();
  assert.equal(popup.timers.size, 0);
  assert.equal(popup.listeners.has('focus'), false);
});

test('same-origin API fetch authenticates Request objects without changing failure responses', async () => {
  const f = await fixture();
  const response = await f.context.fetch(new f.context.Request('/api/failure', { method: 'POST', body: 'payload', headers: { 'X-Test': 'preserved' } }));
  assert.equal(f.requests[0].headers.get('X-Nimda-Session'), 'synthetic-token');
  assert.equal(f.requests[0].headers.get('X-Test'), 'preserved');
  assert.equal(await f.requests[0].text(), 'payload');
  assert.equal(response, f.responses[0]);
  assert.equal(response.status, 409);
});

test('FormData preserves multipart content and browser-generated boundary', async () => {
  const f = await fixture(), form = new FormData();
  form.append('file', new Blob(['synthetic yaml']), 'synthetic.yaml');
  await f.context.fetch('/api/browse', { method: 'POST', body: form });
  assert.match(f.requests[0].headers.get('Content-Type'), /^multipart\/form-data; boundary=/);
  const parsed = await f.requests[0].formData();
  assert.equal(parsed.get('file').name, 'synthetic.yaml');
  assert.equal(await parsed.get('file').text(), 'synthetic yaml');
});

test('external HTTP and similar-looking authorities never receive the session', async () => {
  const f = await fixture();
  for (const url of ['https://example.com/api/read', 'http://127.0.0.1:45679/api/read', 'http://127.0.0.1.evil.example:45678/api/read']) {
    await f.context.fetch(url, { headers: { 'X-Test': 'kept' } });
    assert.equal(f.requests.at(-1).headers.get('X-Nimda-Session'), null);
    assert.equal(f.requests.at(-1).headers.get('X-Test'), 'kept');
  }
});

test('private img src and log download href are authenticated before assignment', async () => {
  const f = await fixture();
  const img = new f.context.HTMLImageElement(), anchor = new f.context.HTMLAnchorElement();
  img.src = '/api/catalog-library/people/assets/a.webp';
  assert.equal(new URL(img.src).searchParams.get('__nimda_session'), 'synthetic-token');
  anchor.href = '/api/operations/synthetic/log/file?download=1';
  assert.equal(new URL(anchor.href).searchParams.get('download'), '1');
  assert.equal(new URL(anchor.href).searchParams.get('__nimda_session'), 'synthetic-token');
  img.setAttribute('src', '/api/catalog-library/assets/b.jpg');
  assert.equal(new URL(img.attributes.src).searchParams.get('__nimda_session'), 'synthetic-token');
  anchor.setAttribute('href', '/api/operations/synthetic/log/file?download=1');
  assert.equal(new URL(anchor.attributes.href).searchParams.get('__nimda_session'), 'synthetic-token');
});

test('external links and arbitrary API links are unchanged', async () => {
  const f = await fixture();
  for (const value of ['https://example.com/api/catalog-library/assets/a.jpg', '/api/write', '/features/catalog-library/tmdb-logo.svg']) {
    const anchor = new f.context.HTMLAnchorElement(); anchor.href = value;
    assert.equal(anchor.href, value);
  }
});

test('preferences share only application keys and never serialize the session token', async () => {
  const f = await fixture();
  f.context.sessionStorage.setItem('another-session-key', 'private');
  f.context.localStorage.setItem('unrelated', 'private');
  assert.equal(f.requests.length, 0);
  f.context.localStorage.setItem('jp-tv-browse-theme', 'sakura');
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(f.requests.length, 1);
  assert.deepEqual(await f.requests[0].json(), { key: 'jp-tv-browse-theme', value: 'sakura' });
});
