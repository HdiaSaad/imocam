# Live tab with camera controls — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split the page into Direct / Enregistrements tabs and add camera controls to Direct: hold-to-move PTZ, floodlight on/off, detection-light on/off, browser zoom.

**Architecture:** `DahuaClient` gains four SDK calls (PTZ, config get/set, system query). A new `imocam/control.py` owns one persistent control login, the lighting rules (save → WhiteMode+Manual → restore) and a dead-man stop for moves. `web.py` exposes it as JSON endpoints behind the existing Host/Origin/login checks. The page is plain HTML/JS like today.

**Tech Stack:** Python 3.12, ctypes on dhnetsdk.dll, bottle + waitress, pytest + webtest, vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-05-live-controls-design.md`

## Global Constraints

- Only these camera writes: PTZ moves, `LightingScheme`, `Lighting_V2`, `MotionDetect.EventHandler.LightingLink.Enable`. Everything else is written back exactly as read.
- Light on: `LightingScheme` every entry `{"LightingMode": "WhiteMode"}`; `Lighting_V2` every WhiteLight entry `Mode: "Manual"`. Light off: write the saved tables back; saved in `data/run/light_restore.json`; fallback when missing: scheme `AIMode`, WhiteLight `Auto`.
- Light "on" = every scheme entry is `WhiteMode` and every WhiteLight `Mode` is `Manual`.
- PTZ codes: up 0, down 1, left 2, right 3; speed 3 (param2); dead-man stop after 1.5 s without confirmation; page confirms every 500 ms.
- MAC check (`ip_matches_mac`) before every control login.
- Non-GET endpoints: existing Origin check + JSON body; LAN viewers need the login (existing).
- French UI text. Password never logged.

## Review Focus

1. Browser tab closed or Wi-Fi lost mid-move → camera stops within ~2 s (dead-man), never keeps turning.
2. imocam restarted while the floodlight is on → "off" still restores the original lighting (file on disk).
3. Light switched on from the IMOU app (no restore file) → imocam shows "on" and "off" uses the fallback.
4. Control login dropped (camera reboot, IP change) → next command logs in again once, else 502 with a message; no crash of the web server.
5. Two viewers pressing different arrows → latest wins, previous direction stopped first; no interleaved SDK calls (one lock).

---

### Task 1: SDK calls on DahuaClient

**Files:** Modify `imocam/dahua.py`; Test `tests/test_dahua.py`

**Interfaces — Produces:**
- `parse_reply(text: str) -> dict` — returns `params` of a `{"result": true, "params": …}` reply; raises `CameraError` on invalid JSON or `result` false.
- `DahuaClient.ptz(command: int, speed: int, stop: bool) -> None` (`CLIENT_DHPTZControlEx2(login, 0, cmd, 0, speed, 0, stop, None)`; raises `CameraError` on FALSE)
- `DahuaClient.get_config(name: str) -> object` (the `table` of `CLIENT_GetNewDevConfig`, channel 0)
- `DahuaClient.set_config(name: str, table: object) -> None` (`CLIENT_SetNewDevConfig` with `json.dumps(table)`)
- `DahuaClient.query_info(method: str) -> dict` (`CLIENT_QueryNewSystemInfo` params)

- [ ] **Step 1: failing tests**
```python
def test_parse_reply_ok():
    assert parse_reply('{"result":true,"params":{"table":[1]}}') == {"table": [1]}

def test_parse_reply_errors():
    with pytest.raises(CameraError): parse_reply('{"result":false,"error":"x"}')
    with pytest.raises(CameraError): parse_reply("not json")
```
- [ ] **Step 2:** `pytest tests/test_dahua.py -q` → Expected: ImportError on `parse_reply`.
- [ ] **Step 3:** implement; argtypes as in the spike (`LLONG, c_char_p, c_int, c_char_p, c_uint, POINTER(c_int), c_int`; Set adds `POINTER(c_int)` restart before wait; PTZ `LLONG, c_int, c_uint, c_long×3, c_int, c_void_p`). Update module docstring: the writes listed in Global Constraints.
- [ ] **Step 4:** `pytest -q` → all pass.
- [ ] **Step 5:** commit `feat: SDK calls for PTZ and camera settings`.

### Task 2: Lighting control

**Files:** Create `imocam/control.py`; Test `tests/test_control.py`

**Interfaces — Consumes:** Task 1 client methods. **Produces:**
- `light_is_on(scheme: list, lighting: list) -> bool`; `light_on_tables(scheme, lighting) -> (scheme, lighting)`
- `class CameraControl(open_client: Callable[[], object], data_dir: Path, clock=time.monotonic)` where `open_client()` returns a logged-in client (has `ptz/get_config/set_config/close()`).
- `CameraControl.light_state() -> {"on": bool, "detection": bool}`; `light_on()`; `light_off()`; `set_detection_light(enabled: bool)`
- `ControlError(Exception)` with a French message (camera unreachable).

- [ ] **Step 1: failing tests** with a `FakeCam` holding `configs: dict` and recording `set_config` calls:
  - `test_light_on_saves_then_switches` — after `light_on()`, scheme all `WhiteMode`, WhiteLight `Manual`, other lights untouched; `light_restore.json` holds the originals; `light_state()["on"] is True`.
  - `test_light_off_restores_exactly` — `light_on(); light_off()` → configs equal originals, file gone.
  - `test_light_off_after_restart_uses_saved_file` — new `CameraControl` on same `data_dir` restores originals.
  - `test_light_on_twice_keeps_first_saved_state`.
  - `test_light_off_without_file_uses_fallback` — scheme `AIMode`, WhiteLight `Auto`.
  - `test_detection_toggle_touches_only_enable` — `set_detection_light(True)`: MotionDetect equals original except `EventHandler.LightingLink.Enable`; `False` turns it back.
  - `test_reconnects_once_then_errors` — first client raises `CameraError` on use → reopened once; if again → `ControlError`.
- [ ] **Step 2:** run → fail (module missing).
- [ ] **Step 3:** implement; one `threading.Lock` around every camera call; client opened lazily, dropped on `CameraError` and reopened once.
- [ ] **Step 4:** `pytest -q` → pass. **Step 5:** commit `feat: floodlight and detection-light control`.

### Task 3: Moves with dead-man stop

**Files:** Modify `imocam/control.py`; Test `tests/test_control.py`

**Interfaces — Produces:** `CameraControl.move(direction: str | None)` (None = stop; unknown direction → `ValueError`); `CameraControl.watchdog_tick()` (stops a move unconfirmed for ≥ 1.5 s); `CameraControl.start_watchdog()` (daemon thread calling `watchdog_tick` every 0.25 s); `DIRECTIONS = {"up":0,"down":1,"left":2,"right":3}`.

- [ ] **Step 1: failing tests** (fake clock):
  - `test_move_starts_once_and_confirms` — `move("left")` twice → one start `(2, 3, False)`.
  - `test_new_direction_stops_previous` — left then up → calls `(2,3,False),(2,3,True),(0,3,False)`.
  - `test_stop` — `move(None)` → `(2,3,True)`; then `move(None)` again sends nothing.
  - `test_deadman_stops_after_1_5s` — `move("left")`, clock +1.4 → tick → no stop; +0.2 → tick → stop sent.
  - `test_unknown_direction` → `ValueError`.
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** pass. **Step 5:** commit `feat: hold-to-move with dead-man stop`.

### Task 4: API endpoints

**Files:** Modify `imocam/web.py`; Test `tests/test_web_control.py`

**Interfaces — Consumes:** Task 2–3. **Produces:** `make_app(cfg, index, state, verify_ip=None, control=None)`; routes `POST /api/ptz`, `GET /api/light`, `POST /api/light`, `POST /api/light/detection`.

- [ ] **Step 1: failing tests** (fake control recording calls; local client):
  - `post_json("/api/ptz", {"direction": "left"})` → 204, control saw `"left"`; `{"direction": null}` → stop; `{"direction": "diag"}` → 400.
  - `GET /api/light` → `{"on": false, "detection": false}`.
  - `POST /api/light {"on": true}` → 204 → `light_on` called; `{"on": "yes"}` → 400.
  - `POST /api/light/detection {"enabled": true}` → 204.
  - `ControlError` → 502 JSON `{"error": "<message>"}`.
  - non-JSON body → 400; foreign Origin → 403; LAN without login → 401 (reuse `tests/test_lan.py` helpers).
  - `control=None` → 503 on all four.
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** pass. **Step 5:** commit `feat: camera control API`.

### Task 5: Wire it up

**Files:** Modify `imocam/__main__.py`; Test `tests/test_main.py`

**Interfaces — Produces:** `make_control(cfg, state) -> CameraControl` — `open_client` checks `ip_matches_mac(state.camera_ip or cfg.camera_ip, …)` (raises `CameraError` if false), then returns an entered `DahuaClient`; watchdog started.

- [ ] **Step 1: failing test** `test_make_control_refuses_wrong_mac` (monkeypatch `ip_matches_mac` → False; `CameraControl.light_state()` raises `ControlError`, no `DahuaClient` constructed).
- [ ] **Step 2–4:** fail → implement → pass. **Step 5:** commit `feat: run camera control in the service`.

### Task 6: Page — tabs, controls, zoom

**Files:** Modify `imocam/static/index.html`, `app.js`, `style.css`

- [ ] **Step 1:** tabs `#direct` / `#enregistrements` (hash; default `#direct`); leaving Direct stops the stream (reuse `showLive`).
- [ ] **Step 2:** control panel per spec §5.3: arrow pad (pointerdown → `move` + confirm every 500 ms; pointerup/leave/cancel/visibilitychange → stop); keyboard arrows on Direct; light button with real state (`GET /api/light` on load and every 15 s), disabled while pending; detection checkbox; errors in `#err`.
- [ ] **Step 3:** zoom: wheel/pinch/+/−/⟲ on the live frame and the clip player (CSS transform on the `<video>`, 1×–4×, drag to pan when > 1×).
- [ ] **Step 4:** verify in a browser (Playwright) against the running service: tabs switch, arrows send requests, zoom works, phone width layout. Expected: no console errors.
- [ ] **Step 5:** `pytest -q` → all pass. Commit `feat: live tab with camera controls and zoom`.

### Task 7: Real camera check

- [ ] **Step 1:** restart the service; from the page: each arrow moves; release stops; position read back afterwards.
- [ ] **Step 2:** light on → snapshot brighter/whiter; off → `Lighting_V2`/`LightingScheme` equal the pre-test values (ignoring `PercentOfMaxBrightness` on InfraredLight/AIMixLight).
- [ ] **Step 3:** detection checkbox on → `MotionDetect` LightingLink.Enable true; off → false.
- [ ] **Step 4:** ask the owner to walk in front at night with the option on; record steady vs flashing and duration in the spec §3.
