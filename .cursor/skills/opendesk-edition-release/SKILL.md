---
name: opendesk-edition-release
description: Build and stage MokuDesk edition bundles (minimal, minimal-dsh, full), prepare host versions, and verify clean release artifacts. Use when preparing MokuDesk releases, building minimal or DSH editions, bumping versions, or staging SHA-256 verified packages.
disable-model-invocation: true
---

# MokuDesk Edition & Release Workflow

Follow this workflow to prepare clean MokuDesk host versions and edition packages (`minimal`, `minimal-dsh`, `full`).

## Edition Profiles (`config/profiles.json`)

| Profile | Included Modules | Build Command |
|---|---|---|
| `minimal` | `virtual-partner`, `companion-studio` | `npm run build:edition:minimal` |
| `minimal-dsh` | `virtual-partner`, `companion-studio`, `deepseek-harness` | `npm run build:edition:minimal-dsh` |
| `full` | All allowlisted `publicModules` | `npm run build:edition:full` |

## Clean Release Checklist

```text
- [ ] Step 1: Bump versions (`npm run version:prepare` for host; `manifest.json` for updated modules)
- [ ] Step 2: Run checks (`npm run check`, `npm run desktop:test`, module tests)
- [ ] Step 3: Audit `git status` and commit ONLY after explicit user authorization
- [ ] Step 4: Build clean artifacts (`dirty: false`) from clean commit
- [ ] Step 5: Stage verified release directories (`npm run release:stage`) or edition bundles (`npm run build:edition`)
- [ ] Step 6: Verify `SHA256SUMS.txt` and apply `icacls <setup.exe> /setintegritylevel Medium`
```

## Critical Constraints

- Never hand-edit host versions in `package.json` / `Cargo.toml` / `tauri.conf.json`; always use `npm run version:prepare -- --file <draft.json>`.
- Never overwrite an already used or published `(id, version)` `.ndpkg` with different bytes — bump patch version first.
- Always set `$env:TEMP` / `$env:TMP` to `.cache/tmp` and unset `CARGO_TARGET_DIR` before running builds on Windows.
- Never commit, push, tag, or publish GitHub Releases without explicit per-operation user authorization.
