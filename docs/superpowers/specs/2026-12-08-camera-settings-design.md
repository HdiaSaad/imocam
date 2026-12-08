# Camera settings panel — design (short)

Date: 2026-12-08. Status: approved by the owner in conversation.

## Intent
Switch, from imocam, camera features that the local account may write (verified on the
real IPC-S41F with write + read-back + restore): human/vehicle detection
(`SmartMotionDetect`), the status LED (`LightGlobal`) and a faster live start (keyframe
interval `Encode.*Format[].Video.GOP`). The owner wants to turn human/vehicle detection
on and off themselves.

## Goals / non-goals / anti-goals
- Goals: a "Caméra" panel in Paramètres with four checkboxes showing the camera's real state.
- Non-goals: sensitivity, what triggers SD recording, presets (refused by the camera),
  sound detection (unsupported), motion tracking (read-only, see its own design).
- Anti-goal: imocam changing any of these by itself.

## Approaches
1. **CameraControl getters/setters + one GET/POST route pair (chosen)** — same pattern as
   the detection light; state always read from the camera.
2. Store them in imocam's settings.json and push to the camera — rejected: the IMOU app can
   change them too, imocam must show what the camera has.

## Design
- `CameraControl.camera_settings() -> {"human", "vehicle", "led", "fast_live": bool}`.
  `fast_live` = every main/extra stream's GOP <= its FPS.
- `CameraControl.set_camera_setting(key, value)`:
  - human/vehicle → `ObjectTypes.Human/Vehicle = value`, `Enable = Human or Vehicle`.
  - led → `LightGlobal.Enable`.
  - fast_live → every Video with FPS: `GOP = FPS` (1 s) if on, else `4 * FPS` (the
    camera's original 4 s: 48 @ 12 fps, 60 @ 15 fps).
  - unknown key → ValueError.
- `GET /api/camera-settings`, `POST /api/camera-settings {"<key>": bool}` (exactly one known
  key, bool value, else 400).
- Page: panel "Caméra" in the Paramètres side column, loaded with the tab; each change
  posts, then re-reads the state; errors shown like the other controls.
