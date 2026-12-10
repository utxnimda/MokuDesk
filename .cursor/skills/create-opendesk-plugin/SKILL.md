---
name: create-opendesk-plugin
description: Scaffold, implement, register, test, and package a new OpenDesk versioned module plugin (.ndpkg). Use when creating a new OpenDesk tab/plugin, adding a module under apps/features, or guiding contributors through OpenDesk plugin development.
---

# Creating an OpenDesk Plugin

Use this workflow to build an independent, versioned `.ndpkg` plugin tab for OpenDesk.

## Quick Start Workflow

Copy and track this checklist:

```text
- [ ] Step 1: Scaffold plugin directory (`npm run plugin:new`)
- [ ] Step 2: Implement backend methods & isolated storage
- [ ] Step 3: Build Vue frontend via `createModuleBridge()`
- [ ] Step 4: Register in `scripts/distribution.mjs` and `config/distribution.json`
- [ ] Step 5: Add unit tests and run architecture/type checks
- [ ] Step 6: Build `.ndpkg` and verify in OpenDesk
```

### Step 1: Scaffold the Plugin

Run the built-in scaffolder:

```powershell
npm run plugin:new -- <module-id> "<显示名称>"
```

This creates `apps/features/<snake_id>/` with `manifest.json`, `frontend/`, `backend/service.py`, and `tests/test_service.py`.

### Step 2: Implement Backend (`backend/service.py`)

- Expose `register(registry: MethodRegistry) -> None`.
- Resolve storage ONLY from `os.environ["OPENDESK_MODULE_DATA_DIR"]`.
- Keep every short RPC under **8 seconds** and every request under **64 KiB** (use background threads with `start/poll/cancel` for long tasks, and chunked base64 uploads for binary files).
- Store secrets ONLY via `opendesk_worker.secrets.WindowsSecretStore` with a unique namespace (`opendesk.<module-id>`).
- Reuse host Shared AI via `opendesk_worker.ai.SharedAI()` instead of duplicating LLM settings.

### Step 3: Build Frontend (`frontend/`)

- Boot through `createModuleBridge()` from `../../../framework/module-sdk/src/index` (optional capabilities: `{ petPortraits: true, companions: true }`).
- Import `../../../framework/frontend/src/styles.css` and `../../../framework/module-sdk/src/surface.css` so all 9 OpenDesk themes and UI styles apply automatically.
- Never import `@tauri-apps/*` or read parent DOM.

### Step 4: Register for Packaging

1. Add entry to `MODULE_DEFINITIONS` in `scripts/distribution.mjs`.
2. Add `<module-id>` to `publicModules` in `config/distribution.json` (and optionally to a profile in `config/profiles.json`).
3. Ensure every declared method in `manifest.json` matches `registry.register(...)` exactly.

### Step 5: Verify & Package

Always set project-local `TEMP`/`TMP` on Windows:

```powershell
$env:TEMP = "$PWD\.cache\tmp"; $env:TMP = "$PWD\.cache\tmp"
npm run typecheck
npm run test:architecture
npm run build:module -- <module-id>
```

Output `.ndpkg` appears at `dist/modules/<module-id>/<version>/<module-id>-<version>.ndpkg`. Drop it into `%AppData%\net.nimda.opendesk\module-packages\inbox\` (or any configured scan directory) and OpenDesk will prompt one-click install & switch.

## Additional Resources

- Detailed SDK capabilities, RPC limits, and storage rules: [reference.md](reference.md)
- Repository docs: `docs/adding-a-module.md`, `docs/data-and-resources.md`, `docs/module-packages.md`
