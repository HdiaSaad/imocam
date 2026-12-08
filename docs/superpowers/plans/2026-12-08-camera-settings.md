# Camera Settings Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** Paramètres panel "Caméra" with human / vehicle detection, LED and fast live start, read from and written to the camera.
**Architecture:** CameraControl methods + one route pair + one panel. **Spec:** `docs/superpowers/specs/2026-12-08-camera-settings-design.md`

## Global Constraints
- Keys exactly `human`, `vehicle`, `led`, `fast_live`. GOP on = FPS, off = 4 × FPS.
- Keep each file's line endings.

## Review Focus
1. Turning off human while vehicle stays on keeps `SmartMotionDetect.Enable` true. Test in Task 1.
2. Other keys of each config preserved on write. Test in Task 1.
3. A POST with two keys or a non-bool → 400 without touching the camera. Test in Task 2.

### Task 1: CameraControl
**Files:** `imocam/control.py`, `tests/test_control.py`
- [ ] Tests: `test_camera_settings_read`, `test_human_vehicle_enable_follows_either`, `test_led_toggle_keeps_other_keys`, `test_fast_live_sets_gop_to_fps_and_back`, `test_unknown_camera_setting_rejected`. RED → implement → GREEN → commit.

### Task 2: Routes and panel
**Files:** `imocam/web.py`, `imocam/static/index.html`, `imocam/static/app.js`, `tests/test_web_control.py`
- [ ] Tests: `test_camera_settings_get`, `test_camera_setting_post`, `test_camera_setting_post_rejects_bad_body` (two keys, unknown key, non-bool → 400, no control call). RED → implement → GREEN; `node --check`; full suite → commit.

### Task 3: Real camera
- [ ] Restart imocam from the branch (owner OK'd restarts for this testing). Through the API: flip each key, read back, flip back to the original. Check /api/status still online.
