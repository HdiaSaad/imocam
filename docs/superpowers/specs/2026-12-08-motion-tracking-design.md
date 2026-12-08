# Motion tracking toggle — design (short)

Date: 2026-12-08. Status: approved by the owner in conversation.

## Intent
The IPC-S41F can follow a moving person by itself (`IntelliTracker.Support = true` in
`magicBox.getProductDefinition`; switch = config `LeSmartTrack` → `{"Enable": bool}`,
found by a read-only probe, currently `false`). The owner wants to turn it on and off
from imocam: it runs only when they enable it, off by default.

## Goals / non-goals / anti-goals
- Goal: one checkbox "Suivi de mouvement" on the Direct tab that shows the camera's real
  state and switches `LeSmartTrack.Enable`.
- Non-goal: schedules, tracking settings, return-to-home settings (the camera's own).
- Anti-goal: imocam ever enabling tracking by itself (at start, on reconnect, on error).

## Approaches
1. **Read/write `LeSmartTrack` through CameraControl, like the detection light (chosen).**
   Same login, lock, error handling and page pattern as existing controls.
2. Keep tracking state in imocam settings and push it to the camera: rejected, the
   camera (and the IMOU app) can change it, so imocam must show the camera's state.

## Design
- `CameraControl.light_state()` also returns `"tracking": bool` (read in the same camera
  session; the page already polls it every 15 s). `CameraControl.set_tracking(enabled)`
  writes `{"Enable": enabled}` merged into the current `LeSmartTrack` table (other keys
  kept), logs it.
- `POST /api/tracking {"enabled": bool}` → 400 on non-bool, same error path as others.
- Page: new section "Suivi" with the checkbox, disabled while the state is unknown, and a
  hint: "La caméra tourne seule pour suivre ce qui bouge. Les flèches restent utilisables."
- Arrow buttons stay usable while tracking (owner's call accepted: my proposal).
- Return to position after tracking: left to the camera; observed in the real test.

## Outcome (real camera, 2026-12-08)
Writing `LeSmartTrack` is refused by the camera for the local admin account, even a
same-value write, through both CLIENT_SetNewDevConfig (sdk 0x80000019, NET_NOT_AUTHORIZED)
and configManager.setConfig over RPC ("Authority:check failure"); MotionDetect writes
work. Owner chose: show the state read-only ("Suivi de mouvement : actif / inactif"),
switched in the IMOU app. The cloud API route was rejected (imocam works without the cloud).
