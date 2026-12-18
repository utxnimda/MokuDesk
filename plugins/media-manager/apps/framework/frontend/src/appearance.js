(function () {
  "use strict";

  var THEME_KEY = "jp-tv-browse-theme";
  var FONT_KEY = "jp-tv-browse-font";
  var MODE_KEY = "jp-tv-browse-appearance-mode";
  var THEMES = ["midnight", "paper", "forest", "rose", "contrast", "ocean", "sunset", "slate", "sakura"];
  var FONTS = ["reference", "system", "yahei", "song", "mono"];

  function create(options) {
    options = options || {};
    var doc = options.document || window.document;
    var mounted = false;
    var listeners = [];
    var adapter = window.NimdaOpenDeskAdapter && window.NimdaOpenDeskAdapter.appearance;
    var mode, theme, font, host;

    function read(key) {
      return window.NimdaCommon.readPreference(key, options.storage);
    }
    function save(key, value) {
      return window.NimdaCommon.writePreference(key, value, options.storage);
    }
    function validated(value, choices) {
      return choices.indexOf(value) >= 0 ? value : choices[0];
    }
    function setControl(id, value) {
      var select = doc.getElementById(id);
      if (select && select.value !== value) select.value = value;
    }
    function render() {
      var root = doc.documentElement;
      var follow = mode === "host" && host;
      root.setAttribute("data-appearance-mode", mode);
      if (follow) {
        root.setAttribute("data-mokudesk-theme", host.theme);
        root.setAttribute("data-mokudesk-ui-style", host.uiStyle);
        root.setAttribute("data-mokudesk-frosted", String(host.frosted));
        root.setAttribute("data-mokudesk-transparent", String(host.transparentHost === true));
      } else {
        ["theme", "ui-style", "frosted", "transparent"].forEach(function (key) {
          root.removeAttribute("data-mokudesk-" + key);
        });
      }
      // Legacy light and dark tokens also cover controls outside the host palette.
      var base = follow ? (["dark", "dusk"].includes(host.theme) ? "midnight" : "paper") : theme;
      if (base === "midnight") root.removeAttribute("data-theme");
      else root.setAttribute("data-theme", base);
      root.setAttribute("data-font", font);
      setControl("appearance-mode", mode);
      setControl("theme-select", theme);
      setControl("font-select", font);
      var sourceControl = doc.getElementById("appearance-mode-control");
      var paletteControl = doc.getElementById("theme-control");
      if (sourceControl) sourceControl.hidden = !adapter;
      if (paletteControl) paletteControl.hidden = mode === "host";
    }
    function applyTheme(value) {
      theme = validated(value, THEMES);
      save(THEME_KEY, theme);
      render();
      return theme;
    }
    function applyFont(value) {
      font = validated(value, FONTS);
      save(FONT_KEY, font);
      render();
      return font;
    }
    function bind(id, callback) {
      var select = doc.getElementById(id);
      if (!select) return;
      select.addEventListener("change", callback);
      listeners.push(function () { select.removeEventListener("change", callback); });
    }
    function receiveShared(snapshot, prefs) {
      var nextMode = prefs && MODE_KEY in prefs ? (prefs[MODE_KEY] === "independent" ? "independent" : "host") : mode;
      var nextTheme = prefs && THEME_KEY in prefs ? validated(prefs[THEME_KEY], THEMES) : theme;
      var nextFont = prefs && FONT_KEY in prefs ? validated(prefs[FONT_KEY], FONTS) : font;
      var sameHost = host === snapshot || (host && snapshot && host.theme === snapshot.theme &&
        host.frosted === snapshot.frosted && host.uiStyle === snapshot.uiStyle && host.transparentHost === snapshot.transparentHost);
      if (sameHost && nextMode === mode && nextTheme === theme && nextFont === font) return;
      if (nextMode !== mode) adapter.reportMode(nextMode);
      mode = nextMode;
      theme = nextTheme;
      font = nextFont;
      host = snapshot;
      render();
    }
    function mount() {
      if (mounted) return;
      mounted = true;
      mode = adapter && read(MODE_KEY) !== "independent" ? "host" : "independent";
      theme = validated(read(THEME_KEY), THEMES);
      font = validated(read(FONT_KEY), FONTS);
      render();
      if (adapter) {
        listeners.push(adapter.watch(receiveShared));
        adapter.reportMode(mode);
        bind("appearance-mode", function () {
          mode = doc.getElementById("appearance-mode").value === "independent" ? "independent" : "host";
          save(MODE_KEY, mode);
          adapter.reportMode(mode);
          render();
        });
      }
      bind("theme-select", function () {
        var value = applyTheme(doc.getElementById("theme-select").value);
        if (typeof options.onThemeChanged === "function") options.onThemeChanged(value);
      });
      bind("font-select", function () {
        var value = applyFont(doc.getElementById("font-select").value);
        if (typeof options.onFontChanged === "function") options.onFontChanged(value);
      });
    }
    function dispose() {
      listeners.splice(0).forEach(function (remove) { remove(); });
      mounted = false;
    }
    return { mount: mount, dispose: dispose, applyTheme: applyTheme, applyFont: applyFont };
  }

  window.NimdaAppearance = { create: create };
})();
