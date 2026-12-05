# imocam — Live tab with camera controls (design)

Date: 2026-12-05 · Status: approved by owner (option A, camera test allowed)

## 1. Intent

The owner wants imocam to replace the IMOU app day to day. The page becomes two tabs,
**Direct** (live) and **Enregistrements** (recordings), and the live tab gets the camera
controls the IMOU app has: move the camera, switch the floodlight, zoom, and the
"light on detection" option. Same goals as imocam overall: local only, light on
resources, nothing through the IMOU cloud.

## 2. Goals / non-goals / anti-goals

Goals
- Two tabs. The live stream only runs while the Direct tab is shown.
- Move: up / down / left / right, hold to move, release to stop.
- Floodlight: one button. On stays on until clicked off; off restores exactly the
  lighting the camera had before (owner's rule).
- "Allumer la lumière à la détection" checkbox: checking it turns the camera's option
  on, unchecking turns it off (owner: it must be possible to enable *and* disable it).
  The camera itself lights up on motion detection, so it works with the PC off (owner
  chose option A). The checkbox always shows the camera's real setting.
- Zoom in the browser (wheel, pinch, + / − / reset, drag to pan when zoomed); also in
  the clip player.
- The UI shows the real state read from the camera (light on/off, detection option),
  including changes made from the IMOU app.

Non-goals (owner may add later): saved positions (camera has 25 presets), siren,
auto-tracking, camera-side zoom, image settings.

Anti-goals
- The camera left moving because a "stop" was lost (closed tab, Wi-Fi drop).
- The floodlight or lighting mode left in a state the owner didn't choose; a restart of
  imocam must not lose how to restore it.
- Any camera setting changed other than the ones the owner clicked.

## 3. What the camera test showed (2026-12-05, IPC-S41F, restored after each step)

- PTZ: `CLIENT_DHPTZControlEx2` with UP=0, DOWN=1, LEFT=2, RIGHT=3, start then stop
  (`dwStop`), speed in param2. The camera keeps moving ~0.2–0.4 s after stop: at speed 4
  one press moved ~23°. Position readable with `ptz.getStatus` ("pan,tilt,zoom" in
  0.1°). Pan 0–360°, tilt 0–90°, no diagonals. EXACTGOTO (0x43) is accepted but does
  nothing: not used.
- Floodlight: in the current lighting scheme `LightingScheme=AIMode`, `Lighting_V2`
  modes have no visible effect. **On** = `LightingScheme` → `WhiteMode` and
  `Lighting_V2` WhiteLight `Mode` → `Manual` (all profiles); verified on snapshots.
  **Off** = write back the saved `LightingScheme` and `Lighting_V2`. Note: the camera
  rewrites `PercentOfMaxBrightness` to 100 on InfraredLight/AIMixLight (lights without
  brightness control): ignored when comparing.
- Detection light: `MotionDetect.EventHandler.LightingLink.Enable` is accepted and
  restorable byte-for-byte. `LightLinkType`/`LightDuration` are dropped by the camera,
  although caps list `KeepLighting` and `FilckerLighting`. Steady vs flashing and how
  long it stays on are **not yet verified** (needs a real detection).

## 4. Approaches

- **A — the camera does it (chosen).** imocam only writes the camera's own settings
  and sends PTZ commands. Detection lighting works with the PC off. Duration is the
  camera's.
- **B — imocam drives the light from detection events.** Exact on/off timing, but only
  while the PC and imocam run; more code. Kept as fallback if A turns out to flash only.

## 5. Design

### 5.1 Camera control (`imocam/control.py`)

- `CameraControl(cfg, state, client_factory, verify_ip)`: one SDK login kept open for
  controls (separate from the sync login), opened lazily, re-opened once on failure.
  MAC check (`verify_ip`) before every login, like sync. One lock: one command at a
  time.
- `move(direction)` / `stop()`: direction ∈ up/down/left/right, fixed speed 3.
  **Dead-man rule:** a move only lasts while the page keeps confirming it (every
  500 ms); with no confirmation for 1.5 s, imocam sends stop itself. Starting a new
  direction stops the previous one.
- `light_state()` → `{on, detection}` read from the camera.
- `light_on()`: saves the current `LightingScheme` + `Lighting_V2` to
  `data/run/light_restore.json` (only if not already on), then sets WhiteMode + Manual.
- `light_off()`: writes the saved settings back and deletes the file. If the file is
  missing (light switched on from the IMOU app), falls back to the camera defaults seen
  today: `AIMode` + WhiteLight `Auto`.
- `set_detection_light(enabled)`: read `MotionDetect`, change only
  `EventHandler.LightingLink.Enable`, write back.
- New SDK calls: `CLIENT_DHPTZControlEx2`, `CLIENT_GetNewDevConfig`,
  `CLIENT_SetNewDevConfig`, `CLIENT_QueryNewSystemInfo`. The module docstring of
  `dahua.py` ("nothing is written") is updated: writes are limited to the settings
  above.

### 5.2 API (same Host/Origin/login rules as today; non-GET requires the JSON body)

- `POST /api/ptz` `{"direction": "left"}` start or confirm · `{"direction": null}` stop
- `GET /api/light` → `{"on": bool, "detection": bool}`
- `POST /api/light` `{"on": bool}` · `POST /api/light/detection` `{"enabled": bool}`
- Camera unreachable → 502 with a French message the page shows.
- LAN viewers who are logged in can use the controls (owner accepted).

### 5.3 Page

```
imocam   [ Direct ] [ Enregistrements ]          ● caméra en ligne · synchro …
┌───────────────────────────────────────┐   Mouvement
│                                       │        ▲
│              live video               │     ◀  ■  ▶
│     (wheel/pinch zoom, drag to pan)   │        ▼
│                                       │   Zoom   −  1.0×  +  ⟲
└───────────────────────────────────────┘   Lumière  [ 💡 Allumer ]
 [Léger] [HD] [Arrêter]                       ☐ Allumer la lumière à la détection
```

- Tabs switch by URL hash (`#direct`, `#enregistrements`); leaving Direct stops the
  stream. Recordings tab = today's day view and player, unchanged.
- Arrow buttons: pointer down → move (+ confirmations), pointer up/leave/cancel and tab
  hide → stop. Keyboard arrows do the same while Direct is shown.
- Light button shows the real state and is disabled while a command is in flight.
- On narrow screens (phone) the controls go under the video.

## 6. Verification

- Unit tests with a fake SDK client: dead-man stop, light on/off save-and-restore
  (also across a restart), detection toggle touching only `LightingLink.Enable`, API
  validation and auth.
- Real camera, at the end: move each direction and return; light on/off with
  snapshots; detection option on, **owner walks in front of the camera** at night to see
  steady vs flashing and duration; then settings left as the owner wants.
- If detection light only flashes: tell the owner; option B is the fallback (new
  decision, not built now).

## 7. Left to the builder

Speeds and timings within the rules above, JSON validation details, CSS.
