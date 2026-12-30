(function () {
  "use strict";
  var params = new URLSearchParams(location.hash.slice(1));
  var token = params.get("nimda_session");
  var sessionKey = "opendesk.nimda.session";
  try {
    if (token) sessionStorage.setItem(sessionKey, token);
    else token = sessionStorage.getItem(sessionKey);
  } catch (_) {}
  if (params.has("nimda_session")) {
    params.delete("nimda_session");
    history.replaceState(null, "", location.pathname + location.search + (params.toString() ? "#" + params : ""));
  }
  var rawFetch = window.fetch.bind(window);
  function protectedUrl(value) {
    try {
      var u = new URL(String(value), location.href);
      return u.origin === location.origin && (/^\/api(?:\/|$)/.test(u.pathname) || /^\/__opendesk\/(?:status|preferences|appearance)$/.test(u.pathname)) ? u : null;
    } catch (_) { return null; }
  }
  window.fetch = function (input, init) {
    var url = input instanceof Request ? input.url : input;
    if (!token || !protectedUrl(url)) return rawFetch(input, init);
    var request = new Request(input, init);
    var headers = new Headers(request.headers);
    headers.set("X-Nimda-Session", token);
    return rawFetch(new Request(request, { headers: headers, referrerPolicy: "no-referrer" }));
  };
  function resource(value) {
    var u = protectedUrl(value);
    if (!token || !u || !(/^\/api\/catalog-library\/(?:people\/)?assets\/[^/]+$/.test(u.pathname) ||
        /^\/api\/image-manager\/page\/[0-9a-f]{64}\/(?:thumb|original)$/.test(u.pathname) ||
        /^\/api\/site-collection\/thumbnail\/(?:pool|post)\/[1-9][0-9]{0,9}$/.test(u.pathname) ||
        /^\/api\/operations\/[^/]+\/log\/file$/.test(u.pathname))) return value;
    u.searchParams.set("__nimda_session", token);
    return u.href;
  }
  [[HTMLImageElement.prototype, "src"], [HTMLAnchorElement.prototype, "href"]].forEach(function (pair) {
    var descriptor = Object.getOwnPropertyDescriptor(pair[0], pair[1]);
    if (!descriptor || !descriptor.set) return;
    Object.defineProperty(pair[0], pair[1], Object.assign({}, descriptor, { set: function (value) { descriptor.set.call(this, resource(value)); } }));
  });
  var setAttribute = Element.prototype.setAttribute;
  Element.prototype.setAttribute = function (name, value) {
    if ((this instanceof HTMLImageElement && String(name).toLowerCase() === "src") || (this instanceof HTMLAnchorElement && String(name).toLowerCase() === "href")) value = resource(value);
    return setAttribute.call(this, name, value);
  };
  var preferenceKey = /^(?:nimda\.|jp-tv-browse-)/;
  var storageSet = Storage.prototype.setItem, storageRemove = Storage.prototype.removeItem;
  var pending = new Map(), saveChain = Promise.resolve(), preferenceRevision = 0;
  function notice(message) {
    var id = "nimda-opendesk-adapter-notice";
    var el = document.getElementById(id);
    if (!el) { el = document.createElement("div"); el.id = id; el.setAttribute("role", "alert"); el.style.cssText = "position:fixed;bottom:8px;right:8px;max-width:420px;z-index:2147483647;background:#7a251d;color:white;padding:10px;border-radius:6px;font:13px sans-serif"; document.body.appendChild(el); }
    el.textContent = message;
  }
  function save(key, value) {
    if (!preferenceKey.test(key)) return;
    var revision = ++preferenceRevision;
    pending.set(key, revision);
    saveChain = saveChain.catch(function () {}).then(function () {
      return window.fetch("/__opendesk/preferences", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: key, value: value }) }).then(function (response) {
        if (!response.ok) throw Error("preference save failed");
        if (pending.get(key) === revision) pending.delete(key);
      });
    }).catch(function () { notice("界面偏好已在当前窗口保留，但共享保存失败；重启前请检查模块连接。"); });
  }
  Storage.prototype.setItem = function (key, value) {
    storageSet.call(this, key, value);
    if (this === localStorage) save(String(key), String(value));
  };
  Storage.prototype.removeItem = function (key) {
    storageRemove.call(this, key);
    if (this === localStorage) save(String(key), null);
  };
  window.NimdaOpenDeskReady = token ? window.fetch("/__opendesk/preferences").then(function (r) {
    if (!r.ok) throw Error("preferences unavailable");
    return r.json();
  }).then(function (values) {
    Object.keys(values).forEach(function (key) {
      if (!preferenceKey.test(key)) return;
      if (values[key] === null) storageRemove.call(localStorage, key);
      else storageSet.call(localStorage, key, values[key]);
    });
  }).catch(function () { addEventListener("DOMContentLoaded", function () { notice("共享界面偏好暂不可用，当前窗口仍可使用。"); }, { once: true }); }) : Promise.resolve();
  // The frame receives the SDK snapshot immediately. The native window runs in
  // a different WebView profile and reads the same snapshot from this session.
  var embedded = window.parent && window.parent !== window;
  var parentOrigin, host, mode, listener, published, publishChain = Promise.resolve();
  function reportMode(value) {
    mode = value;
    if (parentOrigin) window.parent.postMessage({ type: "nimda:appearance-mode", mode: mode }, parentOrigin);
  }
  async function publishHost() {
    if (!host) return;
    var snapshot = JSON.stringify({ theme: host.theme, uiStyle: host.uiStyle, frosted: host.frosted });
    if (snapshot === published) return;
    var r = await window.fetch("/__opendesk/appearance", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: snapshot,
    });
    if (!r.ok) throw Error("Host appearance could not be shared");
    published = snapshot;
  }
  function receiveHost(event) {
    var next = event.data;
    if (event.source !== window.parent || !/^http:\/\/127\.0\.0\.1:\d+$/.test(event.origin) ||
        (location.ancestorOrigins && location.ancestorOrigins.length && location.ancestorOrigins[0] !== event.origin) ||
        !next || next.type !== "mokudesk:appearance" || !["ocean", "sakura", "light", "dark", "dusk"].includes(next.theme) ||
        !["lumen", "fractal"].includes(next.uiStyle) || typeof next.frosted !== "boolean") return;
    parentOrigin = event.origin;
    host = { theme: next.theme, uiStyle: next.uiStyle, frosted: next.frosted, transparentHost: next.transparentHost === true };
    if (listener) listener(host);
    if (mode) reportMode(mode);
    queueHost().catch(function () { notice("宿主外观尚未同步到弹出窗口，将自动重试。"); });
  }
  if (token && embedded) window.addEventListener("message", receiveHost);

  function queueHost() {
    publishChain = publishChain.then(publishHost, publishHost);
    return publishChain;
  }

  function watchAppearance(callback) {
    listener = callback;
    if (host) callback(host);
    var active = true, refreshing = false, outage = false;
    async function refresh() {
      if (!active || refreshing || document.hidden) return;
      refreshing = true;
      var revision = preferenceRevision;
      try {
        if (embedded) await queueHost();
        await saveChain;
        if (!active || revision !== preferenceRevision) return;
        var r = await window.fetch("/__opendesk/appearance", { cache: "no-store" });
        if (!r.ok) throw Error("Appearance unavailable");
        var shared = await r.json();
        if (!active || revision !== preferenceRevision) return;
        var prefs = {};
        Object.entries(shared.preferences || {}).forEach(function (entry) {
          var key = entry[0], value = entry[1];
          if (!pending.has(key)) {
            prefs[key] = value;
            if (localStorage.getItem(key) !== value) {
              if (value === null) storageRemove.call(localStorage, key);
              else storageSet.call(localStorage, key, value);
            }
          }
        });
        if (!embedded) host = shared.host;
        callback(host, prefs);
        outage = false;
      } catch (error) {
        if (active && !outage) notice("暂时无法同步窗口外观，将自动重试。");
        outage = true;
      } finally { refreshing = false; }
    }
    refresh();
    var timer = window.setInterval(refresh, 2000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return function () {
      active = false;
      listener = null;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }
  window.NimdaOpenDeskAdapter = { resource: resource, appearance: token ? {
    watch: watchAppearance, reportMode: reportMode,
  } : null };
})();
