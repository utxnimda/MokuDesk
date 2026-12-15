"""Live MokuDesk theme & UE5 Lumen effects bridge injected into proxied T3 Code web HTML.

Synchronizes T3 Code's complete CSS variable hierarchy (--app-theme-* AND direct
shadcn/Tailwind tokens --background/--sidebar/--card/--popover/--foreground/etc.)
with MokuDesk's UE5 Lumen design system:
- Uses !important on overridden theme tokens so MokuDesk wins cleanly over both
  T3 Code's default :root/[data-app-sidebar] rules and inline html.style theme writes.
- Transparent host backdrop passthrough reveals MokuDesk's live WebGL2 LumenBackdrop.
- Deep frosted glass blur restricted to major structural chrome for smooth 60fps scroll.
- Clean 100% unload back to untouched native T3 Code themes on palette='native'.
"""
from __future__ import annotations

import json

THEME_BRIDGE_PATH = "/__mokudesk_theme.js"
THEME_API_PATH = "/__mokudesk_theme"
VALID_PALETTES = frozenset({"native", "ocean", "sakura", "light", "dusk", "dark"})

_SCRIPT_TEMPLATE = r"""(() => {
  const STYLE_ID = 'mokudesk-t3-theme-style';
  const INITIAL = __INITIAL_SPEC__;

  const PALETTE_CSS = {
    ocean: {
      dark: false,
      accent: '#0284c7',
      accentGrad: 'linear-gradient(110deg, #0284c7 0%, #4f46e5 52%, #0ea5e9 100%)',
      accentGlow: 'rgba(14, 165, 233, 0.34)',
      borderSpecular: 'rgba(255, 255, 255, 0.72)',
      canvasOpaque: 'rgba(238, 246, 255, 0.86)',
      canvasTransparent: 'rgba(238, 246, 255, 0.36)',
      canvasFrosted: 'rgba(238, 246, 255, 0.16)',
      chromeOpaque: 'rgba(234, 245, 255, 0.88)',
      chromeTransparent: 'rgba(234, 245, 255, 0.44)',
      chromeFrosted: 'rgba(234, 245, 255, 0.24)',
      toolbarBg: 'rgba(242, 249, 255, 0.64)',
      toolbarFrosted: 'rgba(242, 249, 255, 0.40)',
      surfaceBg: 'rgba(255, 255, 255, 0.78)',
      surfaceFrosted: 'rgba(255, 255, 255, 0.50)',
      surfaceRaisedBg: 'rgba(248, 252, 255, 0.86)',
      surfaceRaisedFrosted: 'rgba(255, 255, 255, 0.60)',
      overlayBg: 'rgba(250, 253, 255, 0.94)',
      overlayFrosted: 'rgba(250, 253, 255, 0.84)',
      sidebarBg: 'rgba(232, 244, 255, 0.62)',
      sidebarFrosted: 'rgba(232, 244, 255, 0.36)',
      msgBg: 'rgba(224, 242, 254, 0.80)',
      msgFrosted: 'rgba(224, 242, 254, 0.62)',
      text: '#0f172a',
      textMuted: '#334155',
      placeholder: '#64748b',
      border: 'rgba(14, 165, 233, 0.22)',
      input: 'rgba(2, 132, 199, 0.28)',
      secondary: 'rgba(224, 242, 254, 0.78)',
      secondaryFg: '#0c4a6e',
      muted: 'rgba(224, 242, 254, 0.64)',
      accentSurface: 'rgba(14, 165, 233, 0.15)',
      accentSurfaceFg: '#0c4a6e',
      sidebarHover: 'rgba(14, 165, 233, 0.12)',
      sidebarActive: 'rgba(14, 165, 233, 0.20)',
      sidebarSelected: 'rgba(14, 165, 233, 0.24)',
      codeBg: 'rgba(240, 248, 255, 0.86)',
      codeFg: '#0c4a6e',
      termBg: 'rgba(242, 249, 255, 0.88)',
      termFg: '#0f172a',
      termSel: 'rgba(14, 165, 233, 0.24)',
      ambient: 'radial-gradient(ellipse at 14% 12%, rgba(125, 211, 252, 0.42), transparent 54%), radial-gradient(ellipse at 86% 18%, rgba(196, 181, 253, 0.36), transparent 52%), linear-gradient(180deg, #eef6ff 0%, #e4f0fd 100%)',
    },
    sakura: {
      dark: false,
      accent: '#b3476a',
      accentGrad: 'linear-gradient(110deg, #b3476a 0%, #d46b8e 55%, #8b63a8 100%)',
      accentGlow: 'rgba(179, 71, 106, 0.30)',
      borderSpecular: 'rgba(255, 255, 255, 0.78)',
      canvasOpaque: 'rgba(253, 246, 250, 0.88)',
      canvasTransparent: 'rgba(253, 246, 250, 0.36)',
      canvasFrosted: 'rgba(253, 246, 250, 0.16)',
      chromeOpaque: 'rgba(252, 243, 248, 0.90)',
      chromeTransparent: 'rgba(252, 243, 248, 0.46)',
      chromeFrosted: 'rgba(252, 243, 248, 0.24)',
      toolbarBg: 'rgba(253, 245, 249, 0.66)',
      toolbarFrosted: 'rgba(253, 245, 249, 0.42)',
      surfaceBg: 'rgba(255, 255, 255, 0.80)',
      surfaceFrosted: 'rgba(255, 252, 254, 0.52)',
      surfaceRaisedBg: 'rgba(255, 252, 254, 0.88)',
      surfaceRaisedFrosted: 'rgba(255, 252, 254, 0.64)',
      overlayBg: 'rgba(255, 252, 254, 0.95)',
      overlayFrosted: 'rgba(255, 252, 254, 0.86)',
      sidebarBg: 'rgba(252, 242, 247, 0.64)',
      sidebarFrosted: 'rgba(252, 242, 247, 0.38)',
      msgBg: 'rgba(252, 236, 243, 0.82)',
      msgFrosted: 'rgba(252, 236, 243, 0.64)',
      text: '#252333',
      textMuted: '#575168',
      placeholder: '#7c788e',
      border: 'rgba(179, 71, 106, 0.19)',
      input: 'rgba(179, 71, 106, 0.26)',
      secondary: 'rgba(252, 236, 243, 0.80)',
      secondaryFg: '#5d374d',
      muted: 'rgba(252, 236, 243, 0.66)',
      accentSurface: 'rgba(179, 71, 106, 0.13)',
      accentSurfaceFg: '#5d374d',
      sidebarHover: 'rgba(179, 71, 106, 0.10)',
      sidebarActive: 'rgba(179, 71, 106, 0.16)',
      sidebarSelected: 'rgba(179, 71, 106, 0.21)',
      codeBg: 'rgba(250, 245, 249, 0.88)',
      codeFg: '#5d374d',
      termBg: 'rgba(253, 247, 250, 0.90)',
      termFg: '#252333',
      termSel: 'rgba(179, 71, 106, 0.20)',
      ambient: 'radial-gradient(ellipse at 16% 14%, rgba(251, 207, 220, 0.38), transparent 54%), radial-gradient(ellipse at 86% 20%, rgba(212, 218, 240, 0.38), transparent 54%), linear-gradient(180deg, #fdfafa 0%, #f4f5f9 100%)',
    },
    light: {
      dark: false,
      accent: '#2563eb',
      accentGrad: 'linear-gradient(110deg, #2563eb 0%, #0284c7 55%, #38bdf8 100%)',
      accentGlow: 'rgba(37, 99, 235, 0.30)',
      borderSpecular: 'rgba(255, 255, 255, 0.82)',
      canvasOpaque: 'rgba(245, 248, 253, 0.90)',
      canvasTransparent: 'rgba(245, 248, 253, 0.42)',
      canvasFrosted: 'rgba(245, 248, 253, 0.18)',
      chromeOpaque: 'rgba(242, 246, 252, 0.92)',
      chromeTransparent: 'rgba(242, 246, 252, 0.50)',
      chromeFrosted: 'rgba(242, 246, 252, 0.28)',
      toolbarBg: 'rgba(248, 251, 255, 0.72)',
      toolbarFrosted: 'rgba(248, 251, 255, 0.46)',
      surfaceBg: 'rgba(255, 255, 255, 0.84)',
      surfaceFrosted: 'rgba(255, 255, 255, 0.56)',
      surfaceRaisedBg: 'rgba(255, 255, 255, 0.92)',
      surfaceRaisedFrosted: 'rgba(255, 255, 255, 0.68)',
      overlayBg: 'rgba(255, 255, 255, 0.96)',
      overlayFrosted: 'rgba(255, 255, 255, 0.86)',
      sidebarBg: 'rgba(238, 243, 251, 0.68)',
      sidebarFrosted: 'rgba(238, 243, 251, 0.42)',
      msgBg: 'rgba(232, 241, 255, 0.86)',
      msgFrosted: 'rgba(232, 241, 255, 0.66)',
      text: '#0f172a',
      textMuted: '#475569',
      placeholder: '#64748b',
      border: 'rgba(37, 99, 235, 0.17)',
      input: 'rgba(37, 99, 235, 0.24)',
      secondary: 'rgba(219, 234, 254, 0.80)',
      secondaryFg: '#1e3a8a',
      muted: 'rgba(226, 236, 252, 0.70)',
      accentSurface: 'rgba(37, 99, 235, 0.12)',
      accentSurfaceFg: '#1e3a8a',
      sidebarHover: 'rgba(37, 99, 235, 0.09)',
      sidebarActive: 'rgba(37, 99, 235, 0.15)',
      sidebarSelected: 'rgba(37, 99, 235, 0.19)',
      codeBg: 'rgba(244, 248, 254, 0.92)',
      codeFg: '#1e3a8a',
      termBg: 'rgba(248, 251, 255, 0.92)',
      termFg: '#0f172a',
      termSel: 'rgba(37, 99, 235, 0.20)',
      ambient: 'radial-gradient(ellipse at 14% 12%, rgba(186, 230, 253, 0.36), transparent 52%), radial-gradient(ellipse at 86% 18%, rgba(224, 231, 255, 0.40), transparent 50%), linear-gradient(180deg, #f5f8fd 0%, #edf3fb 100%)',
    },
    dark: {
      dark: true,
      accent: '#38bdf8',
      accentGrad: 'linear-gradient(110deg, #0284c7 0%, #4f46e5 52%, #38bdf8 100%)',
      accentGlow: 'rgba(56, 189, 248, 0.34)',
      borderSpecular: 'rgba(255, 255, 255, 0.16)',
      canvasOpaque: 'rgba(11, 14, 21, 0.88)',
      canvasTransparent: 'rgba(11, 14, 21, 0.38)',
      canvasFrosted: 'rgba(11, 14, 21, 0.18)',
      chromeOpaque: 'rgba(15, 20, 32, 0.90)',
      chromeTransparent: 'rgba(15, 20, 32, 0.48)',
      chromeFrosted: 'rgba(15, 20, 32, 0.28)',
      toolbarBg: 'rgba(17, 23, 36, 0.66)',
      toolbarFrosted: 'rgba(17, 23, 36, 0.42)',
      surfaceBg: 'rgba(19, 25, 38, 0.80)',
      surfaceFrosted: 'rgba(18, 25, 40, 0.52)',
      surfaceRaisedBg: 'rgba(24, 33, 50, 0.86)',
      surfaceRaisedFrosted: 'rgba(22, 30, 48, 0.62)',
      overlayBg: 'rgba(18, 24, 38, 0.95)',
      overlayFrosted: 'rgba(16, 22, 35, 0.84)',
      sidebarBg: 'rgba(15, 20, 32, 0.64)',
      sidebarFrosted: 'rgba(15, 20, 32, 0.40)',
      msgBg: 'rgba(24, 38, 62, 0.82)',
      msgFrosted: 'rgba(24, 38, 62, 0.62)',
      text: '#f1f5f9',
      textMuted: '#a6b3c6',
      placeholder: '#7e90aa',
      border: 'rgba(148, 163, 184, 0.16)',
      input: 'rgba(56, 189, 248, 0.26)',
      secondary: 'rgba(30, 41, 61, 0.84)',
      secondaryFg: '#cbd5e1',
      muted: 'rgba(24, 34, 52, 0.74)',
      accentSurface: 'rgba(56, 189, 248, 0.18)',
      accentSurfaceFg: '#e0f2fe',
      sidebarHover: 'rgba(56, 189, 248, 0.12)',
      sidebarActive: 'rgba(56, 189, 248, 0.20)',
      sidebarSelected: 'rgba(56, 189, 248, 0.26)',
      codeBg: 'rgba(15, 21, 34, 0.90)',
      codeFg: '#cbd5e1',
      termBg: 'rgba(11, 16, 26, 0.90)',
      termFg: '#e2e8f0',
      termSel: 'rgba(56, 189, 248, 0.26)',
      ambient: 'radial-gradient(ellipse at 18% 18%, rgba(16, 56, 108, 0.50) 0%, transparent 56%), radial-gradient(ellipse at 82% 22%, rgba(56, 36, 108, 0.46) 0%, transparent 54%), #0b0e15',
    },
    dusk: {
      dark: true,
      accent: '#60a5fa',
      accentGrad: 'linear-gradient(110deg, #3b82f6 0%, #6366f1 52%, #38bdf8 100%)',
      accentGlow: 'rgba(96, 165, 250, 0.34)',
      borderSpecular: 'rgba(226, 238, 255, 0.22)',
      canvasOpaque: 'rgba(30, 37, 54, 0.90)',
      canvasTransparent: 'rgba(30, 37, 54, 0.36)',
      canvasFrosted: 'rgba(30, 37, 54, 0.16)',
      chromeOpaque: 'rgba(36, 44, 64, 0.92)',
      chromeTransparent: 'rgba(36, 44, 64, 0.48)',
      chromeFrosted: 'rgba(36, 44, 64, 0.26)',
      toolbarBg: 'rgba(39, 48, 70, 0.68)',
      toolbarFrosted: 'rgba(39, 48, 70, 0.44)',
      surfaceBg: 'rgba(42, 52, 76, 0.82)',
      surfaceFrosted: 'rgba(42, 52, 76, 0.54)',
      surfaceRaisedBg: 'rgba(48, 59, 85, 0.88)',
      surfaceRaisedFrosted: 'rgba(48, 59, 85, 0.64)',
      overlayBg: 'rgba(36, 45, 66, 0.96)',
      overlayFrosted: 'rgba(36, 45, 66, 0.86)',
      sidebarBg: 'rgba(36, 44, 64, 0.66)',
      sidebarFrosted: 'rgba(36, 44, 64, 0.42)',
      msgBg: 'rgba(49, 64, 96, 0.84)',
      msgFrosted: 'rgba(49, 64, 96, 0.64)',
      text: '#f3f6fc',
      textMuted: '#bcc9de',
      placeholder: '#93a5c2',
      border: 'rgba(191, 214, 248, 0.18)',
      input: 'rgba(147, 197, 253, 0.30)',
      secondary: 'rgba(51, 64, 92, 0.86)',
      secondaryFg: '#e2eaf6',
      muted: 'rgba(46, 57, 82, 0.76)',
      accentSurface: 'rgba(96, 165, 250, 0.20)',
      accentSurfaceFg: '#eff6ff',
      sidebarHover: 'rgba(96, 165, 250, 0.15)',
      sidebarActive: 'rgba(96, 165, 250, 0.22)',
      sidebarSelected: 'rgba(96, 165, 250, 0.28)',
      codeBg: 'rgba(31, 40, 60, 0.90)',
      codeFg: '#e2eaf6',
      termBg: 'rgba(26, 33, 50, 0.92)',
      termFg: '#eaf0fa',
      termSel: 'rgba(96, 165, 250, 0.28)',
      ambient: 'radial-gradient(ellipse at 18% 18%, rgba(59, 130, 246, 0.32) 0%, transparent 56%), radial-gradient(ellipse at 82% 22%, rgba(99, 102, 241, 0.30) 0%, transparent 54%), #1e2536',
    },
  };

  let activeSpec = INITIAL;
  let rootObserver = null;
  let headObserver = null;
  let nativeDarkSnapshot = null;

  function keepStyleLast() {
    const head = document.head;
    const el = document.getElementById(STYLE_ID);
    if (head && el && head.lastElementChild !== el) {
      head.appendChild(el);
    }
  }

  function clearInlineBackgroundIfTransparent() {
    if (activeSpec.transparentHost && document.documentElement.style.backgroundColor && document.documentElement.style.backgroundColor !== 'transparent') {
      document.documentElement.style.backgroundColor = 'transparent';
    }
  }

  function ensureObserver() {
    if (!rootObserver) {
      rootObserver = new MutationObserver(() => {
        const def = PALETTE_CSS[activeSpec.palette];
        if (!def) return;
        if (document.documentElement.classList.contains('dark') !== def.dark) {
          document.documentElement.classList.toggle('dark', def.dark);
        }
        clearInlineBackgroundIfTransparent();
      });
      rootObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style', 'data-theme-id'] });
    }
    if (!headObserver && document.head) {
      headObserver = new MutationObserver(() => {
        if (activeSpec.palette !== 'native') keepStyleLast();
      });
      headObserver.observe(document.head, { childList: true });
    }
  }

  function stopObserver() {
    if (rootObserver) {
      rootObserver.disconnect();
      rootObserver = null;
    }
    if (headObserver) {
      headObserver.disconnect();
      headObserver = null;
    }
  }

  function buildTokenBlock(def, frosted, transparentHost) {
    const canvas = transparentHost
      ? (frosted ? def.canvasFrosted : def.canvasTransparent)
      : (frosted ? def.canvasTransparent : def.canvasOpaque);
    const chrome = transparentHost
      ? (frosted ? def.chromeFrosted : def.chromeTransparent)
      : (frosted ? def.chromeTransparent : def.chromeOpaque);
    const toolbar = frosted ? def.toolbarFrosted : def.toolbarBg;
    const surface = frosted ? def.surfaceFrosted : def.surfaceBg;
    const raised = frosted ? def.surfaceRaisedFrosted : def.surfaceRaisedBg;
    const overlay = frosted ? def.overlayFrosted : def.overlayBg;
    const sidebar = frosted ? def.sidebarFrosted : def.sidebarBg;
    const msg = frosted ? def.msgFrosted : def.msgBg;
    const primaryFg = '#ffffff';
    const actionColor = def.dark ? '#0284c7' : def.accent;

    return `
      --app-theme-canvas: ${canvas} !important;
      --app-theme-chrome: ${chrome} !important;
      --app-theme-toolbar: ${toolbar} !important;
      --app-theme-toolbar-foreground: ${def.text} !important;
      --app-theme-toolbar-border: ${def.border} !important;
      --app-theme-toolbar-control: ${surface} !important;
      --app-theme-toolbar-control-foreground: ${def.text} !important;
      --app-theme-toolbar-control-hover: ${def.accentSurface} !important;
      --app-theme-surface: ${surface} !important;
      --app-theme-surface-raised: ${raised} !important;
      --app-theme-surface-overlay: ${overlay} !important;
      --app-theme-text: ${def.text} !important;
      --app-theme-text-muted: ${def.textMuted} !important;
      --app-theme-border: ${def.border} !important;
      --app-theme-input: ${def.input} !important;
      --app-theme-focus: ${def.accent} !important;
      --app-theme-accent: ${def.accent} !important;
      --app-theme-accent-foreground: ${primaryFg} !important;
      --app-theme-secondary: ${def.secondary} !important;
      --app-theme-secondary-foreground: ${def.secondaryFg} !important;
      --app-theme-muted: ${def.muted} !important;
      --app-theme-muted-foreground: ${def.textMuted} !important;
      --app-theme-placeholder: ${def.placeholder} !important;
      --app-theme-secondary-label: ${def.textMuted} !important;
      --app-theme-icon-muted: ${def.textMuted} !important;
      --app-theme-accent-surface: ${def.accentSurface} !important;
      --app-theme-accent-surface-foreground: ${def.accentSurfaceFg} !important;
      --app-theme-message-surface: ${msg} !important;
      --app-theme-message-foreground: ${def.text} !important;
      --app-theme-message-action: ${actionColor} !important;
      --app-theme-message-action-foreground: ${primaryFg} !important;
      --app-theme-message-action-hover: ${def.accent} !important;
      --app-theme-code-background: ${def.codeBg} !important;
      --app-theme-code-foreground: ${def.codeFg} !important;
      --app-theme-sidebar: ${sidebar} !important;
      --app-theme-sidebar-foreground: ${def.text} !important;
      --app-theme-sidebar-muted-foreground: ${def.textMuted} !important;
      --app-theme-sidebar-control-surface: ${surface} !important;
      --app-theme-sidebar-row-hover: ${def.sidebarHover} !important;
      --app-theme-sidebar-row-active: ${def.sidebarActive} !important;
      --app-theme-sidebar-row-selected: ${def.sidebarSelected} !important;
      --app-theme-sidebar-border: ${def.border} !important;
      --app-theme-terminal-background: ${def.termBg} !important;
      --app-theme-terminal-foreground: ${def.termFg} !important;
      --app-theme-terminal-cursor: ${def.accent} !important;
      --app-theme-terminal-selection-background: ${def.termSel} !important;

      --background: ${canvas} !important;
      --app-chrome-background: ${chrome} !important;
      --toolbar-background: ${toolbar} !important;
      --toolbar-foreground: ${def.text} !important;
      --toolbar-border: ${def.border} !important;
      --toolbar-control: ${surface} !important;
      --toolbar-control-foreground: ${def.text} !important;
      --toolbar-control-hover: ${def.accentSurface} !important;
      --surface-raised: ${raised} !important;
      --foreground: ${def.text} !important;
      --card: ${surface} !important;
      --card-foreground: ${def.text} !important;
      --popover: ${overlay} !important;
      --popover-foreground: ${def.text} !important;
      --primary: ${actionColor} !important;
      --primary-foreground: ${primaryFg} !important;
      --secondary: ${def.secondary} !important;
      --secondary-foreground: ${def.secondaryFg} !important;
      --muted: ${def.muted} !important;
      --muted-foreground: ${def.textMuted} !important;
      --placeholder: ${def.placeholder} !important;
      --secondary-label: ${def.textMuted} !important;
      --icon-muted: ${def.textMuted} !important;
      --accent: ${def.accentSurface} !important;
      --accent-foreground: ${def.accentSurfaceFg} !important;
      --message-surface: ${msg} !important;
      --message-foreground: ${def.text} !important;
      --message-action: ${actionColor} !important;
      --message-action-foreground: ${primaryFg} !important;
      --message-action-hover: ${def.accent} !important;
      --border: ${def.border} !important;
      --input: ${def.input} !important;
      --ring: ${def.accent} !important;
      --sidebar: ${sidebar} !important;
      --sidebar-foreground: ${def.text} !important;
      --sidebar-muted-foreground: ${def.textMuted} !important;
      --sidebar-control-surface: ${surface} !important;
      --sidebar-row-hover: ${def.sidebarHover} !important;
      --sidebar-row-active: ${def.sidebarActive} !important;
      --sidebar-row-selected: ${def.sidebarSelected} !important;
      --sidebar-border: ${def.border} !important;
      --sidebar-stage-fade: transparent !important;
      --code-background: ${def.codeBg} !important;
      --code-foreground: ${def.codeFg} !important;
      --terminal-background: ${def.termBg} !important;
      --terminal-foreground: ${def.termFg} !important;
      --terminal-cursor: ${def.accent} !important;
      --terminal-selection-background: ${def.termSel} !important;

      --contrast-foreground: ${def.text} !important;
      --contrast-muted-foreground: ${def.textMuted} !important;
      --contrast-card-foreground: ${def.text} !important;
      --contrast-popover-foreground: ${def.text} !important;
      --contrast-sidebar-foreground: ${def.text} !important;
      --contrast-sidebar-muted-foreground: ${def.textMuted} !important;
      --contrast-toolbar-foreground: ${def.text} !important;
      --contrast-toolbar-control-foreground: ${def.text} !important;
      --contrast-toolbar-border: ${def.border} !important;
      --contrast-message-foreground: ${def.text} !important;
      --contrast-placeholder: ${def.placeholder} !important;
      --contrast-secondary-label: ${def.textMuted} !important;
      --contrast-icon-muted: ${def.textMuted} !important;
      --contrast-secondary-foreground: ${def.secondaryFg} !important;
      --contrast-border: ${def.border} !important;
      --contrast-input: ${def.input} !important;
      --contrast-ring: ${def.accent} !important;
      --contrast-accent: ${def.accentSurface} !important;
      --contrast-accent-foreground: ${def.accentSurfaceFg} !important;
      --contrast-sidebar-border: ${def.border} !important;
      --contrast-sidebar-row-hover: ${def.sidebarHover} !important;
      --contrast-sidebar-row-active: ${def.sidebarActive} !important;
      --contrast-sidebar-row-selected: ${def.sidebarSelected} !important;
      --boot-background: ${transparentHost ? 'transparent' : canvas} !important;
      --boot-foreground: ${def.text} !important;
    `;
  }

  function buildCss(palette, frosted, transparentHost) {
    const def = PALETTE_CSS[palette];
    if (!def) return '';
    const tokens = buildTokenBlock(def, frosted, transparentHost);
    const blurPx = frosted ? '28px' : '18px';
    const satPct = frosted ? '190%' : '155%';
    const canvasRule = transparentHost
      ? `
        html, body, #root, #boot-shell,
        [data-slot="sidebar-wrapper"],
        [data-slot="sidebar-inset"],
        [data-workspace-area="conversation"] {
          background: transparent !important;
          background-color: transparent !important;
          background-image: none !important;
        }
        [data-app-sidebar], [data-slot="sidebar-inner"] {
          background-color: ${frosted ? def.sidebarFrosted : def.sidebarBg} !important;
        }
      `
      : `
        html { background: ${def.ambient} !important; }
        body, #root, #boot-shell { background: transparent !important; background-color: transparent !important; }
      `;

    return `
      @keyframes mokudesk-t3-sweep {
        0% { transform: translateX(-140%) skewX(-24deg); }
        100% { transform: translateX(340%) skewX(-24deg); }
      }
      :root,
      html,
      html.dark,
      html:not(.dark),
      html[data-theme-id],
      html[data-theme-id]:not([data-theme-id=""]),
      [data-app-sidebar],
      html[data-theme-id] [data-app-sidebar] {
        color-scheme: ${def.dark ? 'dark' : 'light'} !important;
        ${tokens}
      }
      ${canvasRule}
      /* UE5 Lumen frosted structural chrome (bounded to major containers for crisp 60fps scroll) */
      aside, nav, header, [data-app-sidebar], [data-chat-header], [role="dialog"], [role="menu"], [role="listbox"] {
        backdrop-filter: blur(${blurPx}) saturate(${satPct});
        -webkit-backdrop-filter: blur(${blurPx}) saturate(${satPct});
      }
      [role="dialog"], [role="menu"], [role="listbox"] {
        box-shadow: inset 0 1px 0 ${def.borderSpecular}, 0 16px 40px ${def.dark ? 'rgba(0,0,0,0.48)' : 'rgba(15,45,92,0.14)'} !important;
      }
      [data-slot="button"], button {
        transition: transform 0.15s ease, box-shadow 0.2s ease, border-color 0.16s ease, background-color 0.16s ease;
      }
      button[type="submit"]:not(:disabled),
      [data-slot="button"][data-variant="default"]:not(:disabled) {
        position: relative;
        overflow: hidden;
        background: ${def.accentGrad} !important;
        background-size: 200% 100% !important;
        color: #ffffff !important;
        border-color: rgba(255, 255, 255, 0.36) !important;
        box-shadow: 0 6px 18px ${def.accentGlow}, inset 0 1px 0 rgba(255, 255, 255, 0.42) !important;
      }
      button[type="submit"]:not(:disabled)::after,
      [data-slot="button"][data-variant="default"]:not(:disabled)::after {
        content: "";
        position: absolute;
        inset: 0;
        width: 44%;
        background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.52), transparent);
        transform: translateX(-140%) skewX(-24deg);
        pointer-events: none;
      }
      button[type="submit"]:hover:not(:disabled),
      [data-slot="button"][data-variant="default"]:hover:not(:disabled) {
        background-position: 100% 50% !important;
        transform: translateY(-1px);
        box-shadow: 0 10px 24px ${def.accentGlow}, inset 0 1px 0 rgba(255, 255, 255, 0.65) !important;
      }
      button[type="submit"]:hover:not(:disabled)::after,
      [data-slot="button"][data-variant="default"]:hover:not(:disabled)::after {
        animation: mokudesk-t3-sweep 0.72s ease-out;
      }
      button:focus-visible, textarea:focus-visible, input:focus-visible {
        outline: 2px solid ${def.accent} !important;
        outline-offset: 1px;
      }
      @media (prefers-reduced-motion: reduce) {
        [data-slot="button"], button, button[type="submit"]::after, [data-slot="button"][data-variant="default"]::after {
          transition: none !important;
          animation: none !important;
        }
      }
    `;
  }

  function applySpec(spec) {
    if (!spec || typeof spec !== 'object') return;
    const palette = Object.prototype.hasOwnProperty.call(PALETTE_CSS, spec.palette) ? spec.palette : 'native';
    const frosted = Boolean(spec.frosted) && palette !== 'native';
    const transparentHost = Boolean(spec.transparentHost) && palette !== 'native' && window.parent !== window;
    activeSpec = { palette, frosted, transparentHost };

    const existing = document.getElementById(STYLE_ID);
    if (palette === 'native') {
      stopObserver();
      if (existing) existing.remove();
      if (nativeDarkSnapshot !== null) {
        document.documentElement.classList.toggle('dark', nativeDarkSnapshot);
        nativeDarkSnapshot = null;
      }
      document.documentElement.removeAttribute('data-mokudesk-theme');
      document.documentElement.removeAttribute('data-mokudesk-frosted');
      return;
    }

    const def = PALETTE_CSS[palette];
    let el = existing;
    if (!el) {
      el = document.createElement('style');
      el.id = STYLE_ID;
    }
    el.textContent = buildCss(palette, frosted, transparentHost);
    // Always append at end of <head> so source order stays after T3 Code's stylesheet bundles.
    (document.head || document.documentElement).appendChild(el);
    document.documentElement.setAttribute('data-mokudesk-theme', palette);
    document.documentElement.setAttribute('data-mokudesk-frosted', frosted ? 'true' : 'false');

    if (nativeDarkSnapshot === null) {
      nativeDarkSnapshot = document.documentElement.classList.contains('dark');
    }
    document.documentElement.classList.toggle('dark', def.dark);
    clearInlineBackgroundIfTransparent();
    keepStyleLast();
    ensureObserver();
  }

  applySpec(INITIAL);
  document.addEventListener('DOMContentLoaded', () => {
    if (activeSpec && activeSpec.palette !== 'native') applySpec(activeSpec);
  }, { once: true });

  window.addEventListener('message', (event) => {
    if (event.source !== window.parent) return;
    const data = event.data;
    if (!data || typeof data !== 'object' || data.type !== 'mokudesk:t3-theme') return;
    applySpec({ palette: data.palette, frosted: data.frosted, transparentHost: data.transparentHost });
  });

  function mountStandaloneSwitcher() {
    if (window.parent !== window || !INITIAL.standalone || document.getElementById('mokudesk-standalone-style-root')) return;
    let state = {
      themeMode: INITIAL.themeMode || 'host',
      independentTheme: INITIAL.independentTheme || 'native',
      independentFrosted: Boolean(INITIAL.independentFrosted),
      hostPalette: INITIAL.hostPalette || 'ocean',
      hostFrosted: Boolean(INITIAL.hostFrosted),
    };
    const root = document.createElement('div');
    root.id = 'mokudesk-standalone-style-root';
    root.style.cssText = 'position:fixed;right:14px;bottom:14px;z-index:2147483000;font:12px/1.4 system-ui,-apple-system,sans-serif;';
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.textContent = '风格';
    trigger.title = '切换 T3 Code 独立窗口外观风格';
    trigger.style.cssText = 'padding:5px 11px;border-radius:999px;border:1px solid rgba(148,163,184,0.38);background:rgba(15,23,42,0.72);color:#f8fafc;backdrop-filter:blur(16px);cursor:pointer;font-size:11.5px;box-shadow:0 6px 18px rgba(0,0,0,0.22);opacity:0.72;transition:opacity .15s;';
    trigger.onmouseenter = () => { trigger.style.opacity = '1'; };
    trigger.onmouseleave = () => { if (panel.hidden) trigger.style.opacity = '0.72'; };

    const panel = document.createElement('div');
    panel.hidden = true;
    panel.style.cssText = 'position:absolute;right:0;bottom:36px;width:248px;padding:12px;border-radius:14px;border:1px solid rgba(148,163,184,0.32);background:rgba(18,24,38,0.94);color:#f1f5f9;backdrop-filter:blur(24px);box-shadow:0 16px 40px rgba(0,0,0,0.38);display:flex;flex-direction:column;gap:9px;';

    const labels = { native: 'T3 原生', ocean: '海盐极光', sakura: '樱月星光', light: '晴空晶白', dusk: '暮霭柔暗', dark: '曜石暗夜' };

    async function persist(patch) {
      state = { ...state, ...patch };
      const pal = state.themeMode === 'host' ? state.hostPalette : state.independentTheme;
      const fr = state.themeMode === 'host' ? state.hostFrosted : (pal !== 'native' && state.independentFrosted);
      applySpec({ palette: pal, frosted: fr, transparentHost: false });
      renderPanel();
      try {
        const res = await fetch('/__mokudesk_theme', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(patch),
        });
        if (res.ok) {
          const data = await res.json();
          if (data && typeof data === 'object') {
            state = { ...state, ...data };
            applySpec({ palette: data.palette, frosted: data.frosted, transparentHost: false });
            renderPanel();
          }
        }
      } catch { /* keep local preview */ }
    }

    function renderPanel() {
      const dark = activeSpec.palette === 'dark' || activeSpec.palette === 'dusk' || activeSpec.palette === 'native';
      panel.style.background = activeSpec.palette === 'dusk' ? 'rgba(38,47,68,0.95)' : (dark ? 'rgba(18,24,38,0.94)' : 'rgba(255,255,255,0.94)');
      panel.style.color = dark ? '#f1f5f9' : '#0f172a';
      panel.innerHTML = '';

      const head = document.createElement('div');
      head.style.cssText = 'display:flex;justify-content:space-between;align-items:center;font-weight:600;font-size:12px;';
      head.innerHTML = '<span>T3 Code 独立窗口风格</span><span style="opacity:.65;font-size:10.5px;font-weight:400;">实时生效</span>';
      panel.appendChild(head);

      const seg = document.createElement('div');
      seg.style.cssText = 'display:grid;grid-template-columns:1fr 1fr;gap:4px;';
      for (const [m, txt] of [['host', '跟随主页'], ['independent', '独立控制']]) {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = txt;
        const on = state.themeMode === m;
        b.style.cssText = `padding:5px 6px;border-radius:8px;border:1px solid ${on ? '#0ea5e9' : 'rgba(148,163,184,0.3)'};background:${on ? 'rgba(14,165,233,0.18)' : 'transparent'};color:inherit;cursor:pointer;font-size:11.5px;font-weight:${on ? 600 : 400};`;
        b.onclick = () => { void persist({ themeMode: m }); };
        seg.appendChild(b);
      }
      panel.appendChild(seg);

      if (state.themeMode === 'host') {
        const note = document.createElement('div');
        note.style.cssText = 'font-size:11px;opacity:.78;';
        note.textContent = `当前沿用 MokuDesk：${labels[state.hostPalette] || state.hostPalette}${state.hostFrosted ? ' · 磨砂' : ''}`;
        panel.appendChild(note);
      } else {
        const grid = document.createElement('div');
        grid.style.cssText = 'display:flex;flex-wrap:wrap;gap:5px;';
        for (const id of ['native', 'ocean', 'sakura', 'light', 'dusk', 'dark']) {
          const b = document.createElement('button');
          b.type = 'button';
          b.textContent = labels[id];
          const on = state.independentTheme === id;
          b.style.cssText = `padding:4px 8px;border-radius:7px;border:1px solid ${on ? '#0ea5e9' : 'rgba(148,163,184,0.3)'};background:${on ? 'rgba(14,165,233,0.18)' : 'transparent'};color:inherit;cursor:pointer;font-size:11px;font-weight:${on ? 600 : 400};`;
          b.onclick = () => { void persist({ independentTheme: id }); };
          grid.appendChild(b);
        }
        panel.appendChild(grid);
        if (state.independentTheme !== 'native') {
          const lbl = document.createElement('label');
          lbl.style.cssText = 'display:flex;align-items:center;gap:6px;font-size:11.5px;cursor:pointer;';
          const cb = document.createElement('input');
          cb.type = 'checkbox';
          cb.checked = state.independentFrosted;
          cb.onchange = () => { void persist({ independentFrosted: cb.checked }); };
          lbl.appendChild(cb);
          lbl.appendChild(document.createTextNode('叠加深度磨砂玻璃'));
          panel.appendChild(lbl);
        }
      }
    }

    trigger.onclick = (e) => {
      e.stopPropagation();
      panel.hidden = !panel.hidden;
      trigger.style.opacity = panel.hidden ? '0.72' : '1';
      if (!panel.hidden) renderPanel();
    };
    document.addEventListener('click', (e) => {
      if (!panel.hidden && !root.contains(e.target)) {
        panel.hidden = true;
        trigger.style.opacity = '0.72';
      }
    });
    root.appendChild(panel);
    root.appendChild(trigger);
    document.body.appendChild(root);
  }

  if (document.body) mountStandaloneSwitcher();
  else document.addEventListener('DOMContentLoaded', mountStandaloneSwitcher, { once: true });
})();
"""


def normalize_theme_spec(palette: str, frosted: bool, transparent_host: bool = False) -> tuple[str, bool, bool]:
    clean_palette = palette if palette in VALID_PALETTES else "native"
    clean_frosted = bool(frosted) and clean_palette != "native"
    clean_transparent = bool(transparent_host) and clean_palette != "native"
    return clean_palette, clean_frosted, clean_transparent


def build_theme_bridge_js(
    palette: str,
    frosted: bool,
    transparent_host: bool = False,
    context: dict | None = None,
) -> bytes:
    clean_palette, clean_frosted, clean_transparent = normalize_theme_spec(palette, frosted, transparent_host)
    payload_obj = {
        "palette": clean_palette,
        "frosted": clean_frosted,
        "transparentHost": clean_transparent,
        "standalone": bool((context or {}).get("standalone", False)),
        "themeMode": (context or {}).get("themeMode", "host"),
        "independentTheme": (context or {}).get("independentTheme", "native"),
        "independentFrosted": bool((context or {}).get("independentFrosted", False)),
        "hostPalette": (context or {}).get("hostPalette", "ocean"),
        "hostFrosted": bool((context or {}).get("hostFrosted", False)),
    }
    payload = json.dumps(payload_obj, ensure_ascii=False)
    return _SCRIPT_TEMPLATE.replace("__INITIAL_SPEC__", payload).encode("utf-8")


def inject_theme_script(html_bytes: bytes) -> bytes:
    """Inject the local theme bridge script tag into an HTML shell document."""
    tag = f'<script src="{THEME_BRIDGE_PATH}"></script>'.encode("ascii")
    if tag in html_bytes:
        return html_bytes
    lower = html_bytes.lower()
    for marker in (b"</head>", b"</body>"):
        idx = lower.rfind(marker)
        if idx != -1:
            return html_bytes[:idx] + tag + html_bytes[idx:]
    return html_bytes + tag
