"""Live MokuDesk theme & UE5 Lumen effects bridge injected into proxied dsh web HTML.

Synchronizes dsh web with MokuDesk's full UE5 Lumen design system:
- Semantic --dsw-alias-* and --dsw-specific-* tokens for ocean/sakura/light/dark
- Transparent host backdrop passthrough (revealing MokuDesk's live WebGL2 LumenBackdrop)
- Deep frosted crystal glass overlay (backdrop-filter blur + specular rim)
- UE5 Lumen button glow, hover lift, energy sweep sheen, and refined scrollbars
- Clean 100% unload back to untouched native dsh appearance on palette='native'
"""
from __future__ import annotations

import json

THEME_BRIDGE_PATH = "/__mokudesk_theme.js"
THEME_API_PATH = "/__mokudesk_theme"
VALID_PALETTES = frozenset({"native", "ocean", "sakura", "light", "dusk", "dark"})

_SCRIPT_TEMPLATE = r"""(() => {
  const STYLE_ID = 'mokudesk-dsh-theme-style';
  const INITIAL = __INITIAL_SPEC__;

  const PALETTE_CSS = {
    ocean: {
      dark: false,
      accent: '#0284c7',
      accentGrad: 'linear-gradient(110deg, #0284c7 0%, #4f46e5 52%, #0ea5e9 100%)',
      accentGlow: 'rgba(14, 165, 233, 0.34)',
      borderSpecular: 'rgba(255, 255, 255, 0.72)',
      vars: `
        --dsw-alias-bg-base: rgba(238, 246, 255, 0.74);
        --dsw-alias-bg-layer-1: rgba(255, 255, 255, 0.78);
        --dsw-alias-bg-layer-2: rgba(244, 249, 255, 0.80);
        --dsw-alias-bg-layer-3: rgba(232, 244, 255, 0.84);
        --dsw-alias-bg-module-platform: rgba(236, 246, 255, 0.74);
        --dsw-alias-bg-multi-select: rgba(224, 242, 254, 0.82);
        --dsw-alias-bg-overlay: rgba(224, 242, 254, 0.90);
        --dsw-alias-card-fill: rgba(255, 255, 255, 0.76);
        --dsw-alias-card-fill-hover: rgba(240, 249, 255, 0.92);
        --dsw-alias-border-l1: rgba(14, 165, 233, 0.14);
        --dsw-alias-border-l2: rgba(14, 165, 233, 0.24);
        --dsw-alias-border-l3: rgba(2, 132, 199, 0.30);
        --dsw-alias-border-l4: rgba(2, 132, 199, 0.36);
        --dsw-alias-border-selected: #0284c7;
        --dsw-alias-brand-primary: #0284c7;
        --dsw-alias-brand-primary-invert: #0284c7;
        --dsw-alias-brand-primary-new-colorprimary-new-color: #0284c7;
        --dsw-alias-brand-text: #0369a1;
        --dsw-alias-button-primary-fill: #0284c7;
        --dsw-alias-button-primary-hover: #0369a1;
        --dsw-alias-button-info-fill: #0284c7;
        --dsw-alias-button-info-hover: #0369a1;
        --dsw-alias-button-elevated-fill: rgba(255, 255, 255, 0.86);
        --dsw-alias-button-floating-fill: rgba(255, 255, 255, 0.88);
        --dsw-alias-button-floating-hover: #e0f2fe;
        --dsw-alias-label-primary: #0f172a;
        --dsw-alias-label-primary-dimmed: #1e293b;
        --dsw-alias-label-primary-bluish: #0c4a6e;
        --dsw-alias-label-secondary: #334155;
        --dsw-alias-label-tertiary: #475569;
        --dsw-alias-label-caption: #64748b;
        --dsw-alias-link: #0284c7;
        --dsw-alias-state-business-primary: #0284c7;
        --dsw-alias-state-business-tertiary: #e0f2fe;
        --dsw-alias-interactive-bg-hover: rgba(14, 165, 233, 0.11);
        --dsw-alias-interactive-bg-active: rgba(14, 165, 233, 0.18);
        --dsw-alias-interactive-bg-hover-accent: rgba(14, 165, 233, 0.22);
        --dsw-alias-interactive-bg-hover-solid: #e0f2fe;
        --dsw-alias-markdown-code-block: rgba(240, 248, 255, 0.86);
        --dsw-alias-markdown-code-block-banner: rgba(226, 241, 255, 0.90);
        --dsw-alias-markdown-inline-code: rgba(224, 242, 254, 0.72);
        --dsw-alias-scrollbar-bg-l1: rgba(14, 165, 233, 0.30);
        --dsw-alias-scrollbar-hover-l1: rgba(2, 132, 199, 0.50);
        --dsw-specific-sidebar-fill: rgba(232, 244, 255, 0.72);
        --dsw-specific-sidebar-nav-item-active: rgba(14, 165, 233, 0.16);
        --dsw-specific-sidebar-nav-item-active-accent: rgba(14, 165, 233, 0.24);
        --dsw-specific-bubble: rgba(224, 242, 254, 0.82);
        --dsw-specific-bubble-highlight: rgba(186, 230, 253, 0.90);
        --dsw-specific-input-major: rgba(255, 255, 255, 0.84);
        --dsw-menu-surface-fill: rgba(250, 253, 255, 0.88);
        --dsw-specific-menu: rgba(250, 253, 255, 0.88);
        --dsw-alias-menu-group-header-fill: rgba(240, 248, 255, 0.92);
        --dsw-specific-selector: rgba(240, 248, 255, 0.84);
        --dsw-specific-tip: rgba(240, 248, 255, 0.84);
      `,
      ambient: 'radial-gradient(ellipse at 14% 12%, rgba(125, 211, 252, 0.42), transparent 54%), radial-gradient(ellipse at 86% 18%, rgba(196, 181, 253, 0.36), transparent 52%), linear-gradient(180deg, #eef6ff 0%, #e4f0fd 100%)',
      frostedVars: `
        --dsw-alias-bg-base: rgba(238, 246, 255, 0.26);
        --dsw-alias-bg-layer-1: rgba(255, 255, 255, 0.48);
        --dsw-alias-bg-layer-2: rgba(244, 249, 255, 0.44);
        --dsw-alias-bg-layer-3: rgba(235, 246, 255, 0.52);
        --dsw-alias-card-fill: rgba(255, 255, 255, 0.48);
        --dsw-alias-card-fill-hover: rgba(255, 255, 255, 0.68);
        --dsw-specific-sidebar-fill: rgba(234, 245, 255, 0.44);
        --dsw-specific-input-major: rgba(255, 255, 255, 0.58);
        --dsw-specific-bubble: rgba(224, 242, 254, 0.60);
        --dsw-menu-surface-fill: rgba(250, 253, 255, 0.72);
        --dsw-specific-menu: rgba(250, 253, 255, 0.72);
      `,
    },
    sakura: {
      dark: false,
      accent: '#b3476a',
      accentGrad: 'linear-gradient(110deg, #b3476a 0%, #d46b8e 55%, #8b63a8 100%)',
      accentGlow: 'rgba(179, 71, 106, 0.30)',
      borderSpecular: 'rgba(255, 255, 255, 0.76)',
      vars: `
        --dsw-alias-bg-base: rgba(253, 248, 250, 0.74);
        --dsw-alias-bg-layer-1: rgba(255, 255, 255, 0.80);
        --dsw-alias-bg-layer-2: rgba(253, 248, 250, 0.82);
        --dsw-alias-bg-layer-3: rgba(249, 242, 246, 0.86);
        --dsw-alias-bg-module-platform: rgba(252, 245, 248, 0.76);
        --dsw-alias-bg-multi-select: rgba(252, 231, 243, 0.72);
        --dsw-alias-bg-overlay: rgba(252, 236, 243, 0.90);
        --dsw-alias-card-fill: rgba(255, 255, 255, 0.78);
        --dsw-alias-card-fill-hover: rgba(253, 245, 248, 0.92);
        --dsw-alias-border-l1: rgba(179, 71, 106, 0.11);
        --dsw-alias-border-l2: rgba(179, 71, 106, 0.20);
        --dsw-alias-border-l3: rgba(179, 71, 106, 0.26);
        --dsw-alias-border-l4: rgba(179, 71, 106, 0.32);
        --dsw-alias-border-selected: #b3476a;
        --dsw-alias-brand-primary: #b3476a;
        --dsw-alias-brand-primary-invert: #b3476a;
        --dsw-alias-brand-primary-new-colorprimary-new-color: #b3476a;
        --dsw-alias-brand-text: #963354;
        --dsw-alias-button-primary-fill: #b3476a;
        --dsw-alias-button-primary-hover: #963354;
        --dsw-alias-button-info-fill: #b3476a;
        --dsw-alias-button-info-hover: #963354;
        --dsw-alias-button-elevated-fill: rgba(255, 255, 255, 0.88);
        --dsw-alias-button-floating-fill: rgba(255, 255, 255, 0.90);
        --dsw-alias-button-floating-hover: #fce7f0;
        --dsw-alias-label-primary: #252333;
        --dsw-alias-label-primary-dimmed: #353146;
        --dsw-alias-label-primary-bluish: #5d374d;
        --dsw-alias-label-secondary: #4e4b5e;
        --dsw-alias-label-tertiary: #666278;
        --dsw-alias-label-caption: #7c788e;
        --dsw-alias-link: #b3476a;
        --dsw-alias-state-business-primary: #b3476a;
        --dsw-alias-state-business-tertiary: #fce7f0;
        --dsw-alias-interactive-bg-hover: rgba(179, 71, 106, 0.09);
        --dsw-alias-interactive-bg-active: rgba(179, 71, 106, 0.15);
        --dsw-alias-interactive-bg-hover-accent: rgba(179, 71, 106, 0.20);
        --dsw-alias-interactive-bg-hover-solid: #fae8f0;
        --dsw-alias-markdown-code-block: rgba(250, 247, 250, 0.88);
        --dsw-alias-markdown-code-block-banner: rgba(246, 239, 244, 0.92);
        --dsw-alias-markdown-inline-code: rgba(252, 231, 240, 0.65);
        --dsw-alias-scrollbar-bg-l1: rgba(179, 71, 106, 0.26);
        --dsw-alias-scrollbar-hover-l1: rgba(179, 71, 106, 0.44);
        --dsw-specific-sidebar-fill: rgba(252, 245, 248, 0.74);
        --dsw-specific-sidebar-nav-item-active: rgba(179, 71, 106, 0.13);
        --dsw-specific-sidebar-nav-item-active-accent: rgba(179, 71, 106, 0.20);
        --dsw-specific-bubble: rgba(252, 236, 243, 0.82);
        --dsw-specific-bubble-highlight: rgba(249, 215, 231, 0.90);
        --dsw-specific-input-major: rgba(255, 255, 255, 0.86);
        --dsw-menu-surface-fill: rgba(255, 252, 254, 0.90);
        --dsw-specific-menu: rgba(255, 252, 254, 0.90);
        --dsw-alias-menu-group-header-fill: rgba(252, 245, 248, 0.92);
        --dsw-specific-selector: rgba(252, 246, 249, 0.86);
        --dsw-specific-tip: rgba(252, 246, 249, 0.86);
      `,
      ambient: 'radial-gradient(ellipse at 16% 14%, rgba(251, 207, 220, 0.36), transparent 54%), radial-gradient(ellipse at 86% 20%, rgba(212, 218, 240, 0.36), transparent 54%), linear-gradient(180deg, #fdfafa 0%, #f4f5f9 100%)',
      frostedVars: `
        --dsw-alias-bg-base: rgba(253, 248, 250, 0.28);
        --dsw-alias-bg-layer-1: rgba(255, 252, 254, 0.50);
        --dsw-alias-bg-layer-2: rgba(253, 247, 250, 0.46);
        --dsw-alias-bg-layer-3: rgba(250, 242, 247, 0.54);
        --dsw-alias-card-fill: rgba(255, 252, 254, 0.50);
        --dsw-alias-card-fill-hover: rgba(255, 252, 254, 0.70);
        --dsw-specific-sidebar-fill: rgba(253, 245, 249, 0.46);
        --dsw-specific-input-major: rgba(255, 255, 255, 0.62);
        --dsw-specific-bubble: rgba(252, 236, 243, 0.62);
        --dsw-menu-surface-fill: rgba(255, 252, 254, 0.74);
        --dsw-specific-menu: rgba(255, 252, 254, 0.74);
      `,
    },
    light: {
      dark: false,
      accent: '#2563eb',
      accentGrad: 'linear-gradient(110deg, #2563eb 0%, #0284c7 55%, #38bdf8 100%)',
      accentGlow: 'rgba(37, 99, 235, 0.30)',
      borderSpecular: 'rgba(255, 255, 255, 0.80)',
      vars: `
        --dsw-alias-bg-base: rgba(245, 248, 253, 0.78);
        --dsw-alias-bg-layer-1: rgba(255, 255, 255, 0.84);
        --dsw-alias-bg-layer-2: rgba(248, 251, 255, 0.86);
        --dsw-alias-bg-layer-3: rgba(240, 245, 253, 0.88);
        --dsw-alias-bg-module-platform: rgba(244, 248, 254, 0.80);
        --dsw-alias-card-fill: rgba(255, 255, 255, 0.84);
        --dsw-alias-card-fill-hover: rgba(245, 249, 255, 0.94);
        --dsw-alias-border-l1: rgba(37, 99, 235, 0.09);
        --dsw-alias-border-l2: rgba(37, 99, 235, 0.18);
        --dsw-alias-border-l3: rgba(37, 99, 235, 0.24);
        --dsw-alias-border-l4: rgba(37, 99, 235, 0.30);
        --dsw-alias-border-selected: #2563eb;
        --dsw-alias-brand-primary: #2563eb;
        --dsw-alias-brand-primary-invert: #2563eb;
        --dsw-alias-brand-primary-new-colorprimary-new-color: #2563eb;
        --dsw-alias-brand-text: #1d4ed8;
        --dsw-alias-button-primary-fill: #2563eb;
        --dsw-alias-button-primary-hover: #1d4ed8;
        --dsw-alias-button-info-fill: #2563eb;
        --dsw-alias-button-info-hover: #1d4ed8;
        --dsw-alias-label-primary: #0f172a;
        --dsw-alias-label-primary-dimmed: #1e293b;
        --dsw-alias-label-secondary: #3b4f6b;
        --dsw-alias-label-tertiary: #526581;
        --dsw-alias-link: #2563eb;
        --dsw-alias-state-business-primary: #2563eb;
        --dsw-alias-state-business-tertiary: #dbeafe;
        --dsw-alias-interactive-bg-hover: rgba(37, 99, 235, 0.08);
        --dsw-alias-interactive-bg-active: rgba(37, 99, 235, 0.14);
        --dsw-alias-interactive-bg-hover-solid: #e8f0fe;
        --dsw-specific-sidebar-fill: rgba(238, 243, 251, 0.78);
        --dsw-specific-sidebar-nav-item-active: rgba(37, 99, 235, 0.13);
        --dsw-specific-sidebar-nav-item-active-accent: rgba(37, 99, 235, 0.20);
        --dsw-specific-bubble: rgba(232, 241, 255, 0.86);
        --dsw-specific-bubble-highlight: rgba(214, 230, 255, 0.94);
        --dsw-specific-input-major: rgba(255, 255, 255, 0.90);
      `,
      ambient: 'radial-gradient(ellipse at 14% 12%, rgba(186, 230, 253, 0.36), transparent 52%), radial-gradient(ellipse at 86% 18%, rgba(224, 231, 255, 0.40), transparent 50%), linear-gradient(180deg, #f5f8fd 0%, #edf3fb 100%)',
      frostedVars: `
        --dsw-alias-bg-base: rgba(245, 248, 253, 0.28);
        --dsw-alias-bg-layer-1: rgba(255, 255, 255, 0.52);
        --dsw-alias-bg-layer-2: rgba(248, 251, 255, 0.46);
        --dsw-alias-card-fill: rgba(255, 255, 255, 0.50);
        --dsw-specific-sidebar-fill: rgba(240, 245, 253, 0.48);
        --dsw-specific-input-major: rgba(255, 255, 255, 0.64);
        --dsw-specific-bubble: rgba(232, 241, 255, 0.64);
      `,
    },
    dark: {
      dark: true,
      accent: '#38bdf8',
      accentGrad: 'linear-gradient(110deg, #0284c7 0%, #4f46e5 52%, #38bdf8 100%)',
      accentGlow: 'rgba(56, 189, 248, 0.34)',
      borderSpecular: 'rgba(255, 255, 255, 0.16)',
      vars: `
        --dsw-alias-bg-base: rgba(11, 14, 21, 0.72);
        --dsw-alias-bg-document-preview: rgba(13, 17, 26, 0.86);
        --dsw-alias-bg-layer-1: rgba(19, 25, 38, 0.80);
        --dsw-alias-bg-layer-2: rgba(23, 31, 48, 0.82);
        --dsw-alias-bg-layer-3: rgba(30, 41, 61, 0.86);
        --dsw-alias-bg-module-platform: rgba(21, 28, 43, 0.78);
        --dsw-alias-bg-multi-select: rgba(24, 34, 52, 0.86);
        --dsw-alias-bg-overlay: rgba(29, 40, 61, 0.90);
        --dsw-alias-card-fill: rgba(20, 27, 42, 0.80);
        --dsw-alias-card-fill-hover: rgba(28, 38, 58, 0.92);
        --dsw-alias-border-l1: rgba(255, 255, 255, 0.07);
        --dsw-alias-border-l2: rgba(255, 255, 255, 0.12);
        --dsw-alias-border-l3: rgba(255, 255, 255, 0.16);
        --dsw-alias-border-l4: rgba(56, 189, 248, 0.26);
        --dsw-alias-border-selected: #38bdf8;
        --dsw-alias-brand-primary: #38bdf8;
        --dsw-alias-brand-primary-invert: #38bdf8;
        --dsw-alias-brand-primary-new-colorprimary-new-color: #38bdf8;
        --dsw-alias-brand-text: #7dd3fc;
        --dsw-alias-button-primary-fill: #0284c7;
        --dsw-alias-button-primary-hover: #0ea5e9;
        --dsw-alias-button-info-fill: #38bdf8;
        --dsw-alias-button-info-hover: #7dd3fc;
        --dsw-alias-label-primary: #f1f5f9;
        --dsw-alias-label-primary-dimmed: #e2e8f0;
        --dsw-alias-label-primary-foreground: #0b0e15;
        --dsw-alias-label-secondary: #a6b3c6;
        --dsw-alias-label-tertiary: #8c9bb3;
        --dsw-alias-label-caption: #6e7f9a;
        --dsw-alias-link: #38bdf8;
        --dsw-alias-state-business-primary: #38bdf8;
        --dsw-alias-state-business-tertiary: rgba(56, 189, 248, 0.18);
        --dsw-alias-interactive-bg-hover: rgba(56, 189, 248, 0.11);
        --dsw-alias-interactive-bg-active: rgba(56, 189, 248, 0.19);
        --dsw-alias-interactive-bg-hover-accent: rgba(56, 189, 248, 0.25);
        --dsw-alias-interactive-bg-hover-solid: #1e293d;
        --dsw-alias-markdown-code-block: rgba(15, 21, 34, 0.88);
        --dsw-alias-markdown-code-block-banner: rgba(22, 31, 50, 0.92);
        --dsw-alias-markdown-inline-code: rgba(56, 189, 248, 0.14);
        --dsw-alias-scrollbar-bg-l1: rgba(148, 163, 184, 0.26);
        --dsw-alias-scrollbar-hover-l1: rgba(56, 189, 248, 0.48);
        --dsw-specific-sidebar-fill: rgba(15, 20, 32, 0.72);
        --dsw-specific-sidebar-nav-item-active: rgba(56, 189, 248, 0.15);
        --dsw-specific-sidebar-nav-item-active-accent: rgba(56, 189, 248, 0.23);
        --dsw-specific-bubble: rgba(24, 38, 62, 0.84);
        --dsw-specific-bubble-highlight: rgba(30, 52, 86, 0.92);
        --dsw-specific-input-major: rgba(20, 27, 42, 0.84);
        --dsw-menu-surface-fill: rgba(18, 24, 38, 0.88);
        --dsw-specific-menu: rgba(18, 24, 38, 0.88);
        --dsw-alias-menu-group-header-fill: rgba(22, 30, 46, 0.92);
        --dsw-specific-selector: rgba(24, 34, 52, 0.86);
        --dsw-specific-tip: rgba(24, 34, 52, 0.86);
      `,
      ambient: 'radial-gradient(ellipse at 18% 18%, rgba(16, 56, 108, 0.50) 0%, transparent 56%), radial-gradient(ellipse at 82% 22%, rgba(56, 36, 108, 0.46) 0%, transparent 54%), #0b0e15',
      frostedVars: `
        --dsw-alias-bg-base: rgba(11, 14, 21, 0.28);
        --dsw-alias-bg-layer-1: rgba(18, 25, 40, 0.50);
        --dsw-alias-bg-layer-2: rgba(22, 30, 48, 0.46);
        --dsw-alias-bg-layer-3: rgba(28, 38, 58, 0.54);
        --dsw-alias-card-fill: rgba(18, 25, 40, 0.50);
        --dsw-alias-card-fill-hover: rgba(26, 36, 56, 0.66);
        --dsw-specific-sidebar-fill: rgba(15, 20, 32, 0.46);
        --dsw-specific-input-major: rgba(18, 25, 40, 0.58);
        --dsw-specific-bubble: rgba(24, 38, 62, 0.62);
        --dsw-menu-surface-fill: rgba(16, 22, 35, 0.74);
        --dsw-specific-menu: rgba(16, 22, 35, 0.74);
      `,
    },
    dusk: {
      dark: true,
      accent: '#60a5fa',
      accentGrad: 'linear-gradient(110deg, #3b82f6 0%, #6366f1 52%, #38bdf8 100%)',
      accentGlow: 'rgba(96, 165, 250, 0.34)',
      borderSpecular: 'rgba(226, 238, 255, 0.22)',
      vars: `
        --dsw-alias-bg-base: rgba(30, 37, 54, 0.76);
        --dsw-alias-bg-document-preview: rgba(33, 41, 60, 0.88);
        --dsw-alias-bg-layer-1: rgba(41, 51, 74, 0.84);
        --dsw-alias-bg-layer-2: rgba(47, 58, 84, 0.86);
        --dsw-alias-bg-layer-3: rgba(55, 68, 96, 0.88);
        --dsw-alias-bg-module-platform: rgba(42, 52, 76, 0.82);
        --dsw-alias-bg-multi-select: rgba(48, 60, 88, 0.88);
        --dsw-alias-bg-overlay: rgba(44, 55, 80, 0.92);
        --dsw-alias-card-fill: rgba(43, 53, 77, 0.84);
        --dsw-alias-card-fill-hover: rgba(54, 66, 94, 0.92);
        --dsw-alias-border-l1: rgba(191, 214, 248, 0.12);
        --dsw-alias-border-l2: rgba(191, 214, 248, 0.18);
        --dsw-alias-border-l3: rgba(191, 214, 248, 0.24);
        --dsw-alias-border-l4: rgba(147, 197, 253, 0.32);
        --dsw-alias-border-selected: #60a5fa;
        --dsw-alias-brand-primary: #60a5fa;
        --dsw-alias-brand-primary-invert: #60a5fa;
        --dsw-alias-brand-primary-new-colorprimary-new-color: #60a5fa;
        --dsw-alias-brand-text: #93c5fd;
        --dsw-alias-button-primary-fill: #3b82f6;
        --dsw-alias-button-primary-hover: #60a5fa;
        --dsw-alias-button-info-fill: #60a5fa;
        --dsw-alias-button-info-hover: #93c5fd;
        --dsw-alias-label-primary: #f3f6fc;
        --dsw-alias-label-primary-dimmed: #e6eef9;
        --dsw-alias-label-primary-foreground: #1e2536;
        --dsw-alias-label-secondary: #bcc9de;
        --dsw-alias-label-tertiary: #a5b5cf;
        --dsw-alias-label-caption: #8fa2bf;
        --dsw-alias-link: #60a5fa;
        --dsw-alias-state-business-primary: #60a5fa;
        --dsw-alias-state-business-tertiary: rgba(96, 165, 250, 0.20);
        --dsw-alias-interactive-bg-hover: rgba(96, 165, 250, 0.14);
        --dsw-alias-interactive-bg-active: rgba(96, 165, 250, 0.22);
        --dsw-alias-interactive-bg-hover-accent: rgba(96, 165, 250, 0.28);
        --dsw-alias-interactive-bg-hover-solid: #33405c;
        --dsw-alias-markdown-code-block: rgba(31, 40, 60, 0.90);
        --dsw-alias-markdown-code-block-banner: rgba(39, 50, 74, 0.92);
        --dsw-alias-markdown-inline-code: rgba(96, 165, 250, 0.16);
        --dsw-alias-scrollbar-bg-l1: rgba(191, 214, 248, 0.30);
        --dsw-alias-scrollbar-hover-l1: rgba(96, 165, 250, 0.52);
        --dsw-specific-sidebar-fill: rgba(36, 44, 64, 0.76);
        --dsw-specific-sidebar-nav-item-active: rgba(96, 165, 250, 0.18);
        --dsw-specific-sidebar-nav-item-active-accent: rgba(96, 165, 250, 0.26);
        --dsw-specific-bubble: rgba(49, 64, 96, 0.86);
        --dsw-specific-bubble-highlight: rgba(58, 78, 118, 0.92);
        --dsw-specific-input-major: rgba(42, 52, 76, 0.86);
        --dsw-menu-surface-fill: rgba(36, 45, 66, 0.92);
        --dsw-specific-menu: rgba(36, 45, 66, 0.92);
        --dsw-alias-menu-group-header-fill: rgba(42, 52, 76, 0.94);
        --dsw-specific-selector: rgba(46, 57, 82, 0.88);
        --dsw-specific-tip: rgba(46, 57, 82, 0.88);
      `,
      ambient: 'radial-gradient(ellipse at 18% 18%, rgba(59, 130, 246, 0.32) 0%, transparent 56%), radial-gradient(ellipse at 82% 22%, rgba(99, 102, 241, 0.30) 0%, transparent 54%), #1e2536',
      frostedVars: `
        --dsw-alias-bg-base: rgba(30, 37, 54, 0.30);
        --dsw-alias-bg-layer-1: rgba(42, 52, 76, 0.54);
        --dsw-alias-bg-layer-2: rgba(47, 58, 84, 0.50);
        --dsw-alias-bg-layer-3: rgba(55, 68, 96, 0.58);
        --dsw-alias-card-fill: rgba(43, 53, 77, 0.54);
        --dsw-alias-card-fill-hover: rgba(54, 66, 94, 0.68);
        --dsw-specific-sidebar-fill: rgba(36, 44, 64, 0.48);
        --dsw-specific-input-major: rgba(42, 52, 76, 0.62);
        --dsw-specific-bubble: rgba(49, 64, 96, 0.64);
        --dsw-menu-surface-fill: rgba(36, 45, 66, 0.78);
        --dsw-specific-menu: rgba(36, 45, 66, 0.78);
      `,
    },
  };

  let activeSpec = INITIAL;
  let bodyObserver = null;
  let nativeDarkSnapshot = null;

  function ensureObserver() {
    if (bodyObserver || !document.body) return;
    bodyObserver = new MutationObserver(() => {
      const def = PALETTE_CSS[activeSpec.palette];
      if (!def) return;
      if (document.body.hasAttribute('data-ds-dark-theme') !== def.dark) {
        document.body.toggleAttribute('data-ds-dark-theme', def.dark);
      }
    });
    bodyObserver.observe(document.body, { attributes: true, attributeFilter: ['data-ds-dark-theme'] });
  }

  function stopObserver() {
    if (bodyObserver) {
      bodyObserver.disconnect();
      bodyObserver = null;
    }
  }

  function buildCss(palette, frosted, transparentHost) {
    const def = PALETTE_CSS[palette];
    if (!def) return '';
    const extraFrosted = frosted ? def.frostedVars : '';
    const blurPx = frosted ? '30px' : '18px';
    const satPct = frosted ? '195%' : '160%';
    // When embedded inside MokuDesk with transparentHost=true, keep html/body transparent
    // so MokuDesk's live WebGL2 LumenBackdrop dynamic light field shines directly through!
    const canvasRule = transparentHost
      ? `
        html, body { background: transparent !important; }
      `
      : `
        html { background: ${def.ambient} !important; }
        body { background: ${frosted ? 'transparent' : def.ambient} !important; }
      `;

    return `
      @keyframes mokudesk-dsh-sweep {
        0% { transform: translateX(-140%) skewX(-24deg); }
        100% { transform: translateX(340%) skewX(-24deg); }
      }
      :root { color-scheme: ${def.dark ? 'dark' : 'light'} !important; }
      html body, html body[data-ds-dark-theme] {
        ${def.vars}
        ${extraFrosted}
      }
      ${canvasRule}
      /* UE5 Lumen frosted structural surfaces (bounded to major containers for crisp 60fps scroll) */
      aside, nav, header, [role="dialog"], [role="menu"], [role="listbox"], form {
        backdrop-filter: blur(${blurPx}) saturate(${satPct});
        -webkit-backdrop-filter: blur(${blurPx}) saturate(${satPct});
      }
      [role="dialog"], [role="menu"], [role="listbox"] {
        box-shadow: inset 0 1px 0 ${def.borderSpecular}, 0 16px 40px ${def.dark ? 'rgba(0,0,0,0.48)' : 'rgba(15,45,92,0.14)'} !important;
      }
      /* UE5 Lumen signature luminous primary buttons & interactive elevation */
      button {
        transition: transform 0.15s ease, box-shadow 0.2s ease, border-color 0.16s ease, background-color 0.16s ease;
      }
      button[type="submit"]:not(:disabled),
      button[data-variant="primary"]:not(:disabled) {
        position: relative;
        overflow: hidden;
        background: ${def.accentGrad} !important;
        background-size: 200% 100% !important;
        color: #ffffff !important;
        border-color: rgba(255, 255, 255, 0.36) !important;
        box-shadow: 0 6px 18px ${def.accentGlow}, inset 0 1px 0 rgba(255, 255, 255, 0.42) !important;
      }
      button[type="submit"]:not(:disabled)::after,
      button[data-variant="primary"]:not(:disabled)::after {
        content: "";
        position: absolute;
        inset: 0;
        width: 44%;
        background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.52), transparent);
        transform: translateX(-140%) skewX(-24deg);
        pointer-events: none;
      }
      button[type="submit"]:hover:not(:disabled),
      button[data-variant="primary"]:hover:not(:disabled) {
        background-position: 100% 50% !important;
        transform: translateY(-1px);
        box-shadow: 0 10px 24px ${def.accentGlow}, inset 0 1px 0 rgba(255, 255, 255, 0.65) !important;
      }
      button[type="submit"]:hover:not(:disabled)::after,
      button[data-variant="primary"]:hover:not(:disabled)::after {
        animation: mokudesk-dsh-sweep 0.72s ease-out;
      }
      button:focus-visible, textarea:focus-visible, input:focus-visible {
        outline: 2px solid ${def.accent} !important;
        outline-offset: 1px;
      }
      @media (prefers-reduced-motion: reduce) {
        button, button[type="submit"]::after, button[data-variant="primary"]::after {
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
      if (document.body && nativeDarkSnapshot !== null) {
        document.body.toggleAttribute('data-ds-dark-theme', nativeDarkSnapshot);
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
      (document.head || document.documentElement).appendChild(el);
    }
    el.textContent = buildCss(palette, frosted, transparentHost);
    document.documentElement.setAttribute('data-mokudesk-theme', palette);
    document.documentElement.setAttribute('data-mokudesk-frosted', frosted ? 'true' : 'false');

    const syncBody = () => {
      if (!document.body) return;
      if (nativeDarkSnapshot === null) {
        nativeDarkSnapshot = document.body.hasAttribute('data-ds-dark-theme');
      }
      document.body.toggleAttribute('data-ds-dark-theme', def.dark);
      ensureObserver();
    };
    if (document.body) syncBody();
    else document.addEventListener('DOMContentLoaded', syncBody, { once: true });
  }

  applySpec(INITIAL);

  window.addEventListener('message', (event) => {
    if (event.source !== window.parent) return;
    const data = event.data;
    if (!data || typeof data !== 'object' || data.type !== 'mokudesk:dsh-theme') return;
    applySpec({ palette: data.palette, frosted: data.frosted, transparentHost: data.transparentHost });
  });

  // In standalone top-level desktop window mode (no MokuDesk wrapper toolbar),
  // provide a subtle floating bottom-right style switcher wired to POST /__mokudesk_theme.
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
    trigger.title = '切换独立窗口外观风格（跟随 MokuDesk 配色或独立控制）';
    trigger.style.cssText = 'padding:5px 11px;border-radius:999px;border:1px solid rgba(148,163,184,0.38);background:rgba(15,23,42,0.72);color:#f8fafc;backdrop-filter:blur(16px);cursor:pointer;font-size:11.5px;box-shadow:0 6px 18px rgba(0,0,0,0.22);opacity:0.72;transition:opacity .15s;';
    trigger.onmouseenter = () => { trigger.style.opacity = '1'; };
    trigger.onmouseleave = () => { if (panel.hidden) trigger.style.opacity = '0.72'; };

    const panel = document.createElement('div');
    panel.hidden = true;
    panel.style.cssText = 'position:absolute;right:0;bottom:36px;width:248px;padding:12px;border-radius:14px;border:1px solid rgba(148,163,184,0.32);background:rgba(18,24,38,0.94);color:#f1f5f9;backdrop-filter:blur(24px);box-shadow:0 16px 40px rgba(0,0,0,0.38);display:flex;flex-direction:column;gap:9px;';

    const labels = { native: 'DSH 原生', ocean: '海盐极光', sakura: '樱月星光', light: '晴空晶白', dusk: '暮霭柔暗', dark: '曜石暗夜' };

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
      } catch { /* keep immediate local preview */ }
    }

    function renderPanel() {
      const dark = activeSpec.palette === 'dark' || activeSpec.palette === 'dusk' || activeSpec.palette === 'native';
      panel.style.background = activeSpec.palette === 'dusk' ? 'rgba(38,47,68,0.95)' : (dark ? 'rgba(18,24,38,0.94)' : 'rgba(255,255,255,0.94)');
      panel.style.color = dark ? '#f1f5f9' : '#0f172a';
      panel.innerHTML = '';

      const head = document.createElement('div');
      head.style.cssText = 'display:flex;justify-content:space-between;align-items:center;font-weight:600;font-size:12px;';
      head.innerHTML = '<span>DSH 独立窗口风格</span><span style="opacity:.65;font-size:10.5px;font-weight:400;">实时生效</span>';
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
