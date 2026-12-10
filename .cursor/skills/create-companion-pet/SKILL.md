---
name: create-companion-pet
description: Process a character reference image or video into a transparent, loop-aligned animated MokuDesk desktop companion (APNG/WebM) and register it dynamically. Use when turning character art or video into a desktop pet, adjusting chroma matting, or inspecting companion edge quality.
---

# Creating an MokuDesk Desktop Companion

Turn a single character reference image (or reference video) into a transparent, zero-jitter MokuDesk desktop pet registered under `<data_root>/companions/custom-<id>/`.

## Pipeline Checklist

```text
- [ ] Step 1: Isolate character onto clean solid chroma-green (#00FF00) seed without cutting bottom skirt/feet
- [ ] Step 2: Generate seamless looping reference video (same first & last frame) or action sprite sheet
- [ ] Step 3: Extract frames with ffmpeg (10-12 FPS) and apply border-connected matte + global green de-spill
- [ ] Step 4: Compute ONE shared union bounding box across ALL actions + still frame (0 px shift)
- [ ] Step 5: Encode transparent APNG with `disposal=1, blend=0, loop=0`
- [ ] Step 6: Visually inspect on checkerboard, light (#F4F6FA), and dark (#141924) backgrounds
- [ ] Step 7: Write validated `manifest.json` (schemaVersion: 1) and register in `<data_root>/companions/custom-<id>/`
```

## Key Technical Rules

- **Half-body portraits**: Never seed background flood-fill from the bottom edge (`y = h - 1`) where clothing touches the bottom border; anchor resized canvas flush to the bottom edge (`margin_bottom = 0`).
- **APNG disposal flag**: Always pass `disposal=1` (`APNG_DISPOSE_OP_BACKGROUND`) and `blend=0` to Pillow `Image.save(..., save_all=True)`. Passing `disposal=2` uses `OP_PREVIOUS` in APNG and causes frame corruption/dedup bugs.
- **Zero-jump transitions**: Compute the union `getbbox()` across `still`, `idle`, and interactive actions (`wave`/`thinking`/`walk`) together so clicking the pet produces a seamless transition.
- **Dynamic registration**: Place `manifest.json`, `still.png`, `idle.png`, and optional action PNG/WebM files in `<data_root>/companions/custom-<slug>/` (or export via `companion-studio` + `host.companions.install`). MokuDesk `0.30.0+` serves them over a nonce-protected loopback server to all 3 windows automatically.
