# Motion Tracking Toggle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A Direct-tab checkbox that shows and switches the camera's motion tracking (`LeSmartTrack.Enable`).
**Architecture:** Extend `CameraControl` (state read + setter), one bottle route, one checkbox in the page — same pattern as the detection light.
**Tech Stack:** Python 3.12, bottle, vanilla JS. **Spec:** `docs/superpowers/specs/2026-12-08-motion-tracking-design.md`

## Global Constraints
- Config name `LeSmartTrack`, key `Enable` (bool). imocam never writes it except on the owner's request.
- Keep each file's existing line endings (repo mixes CRLF and LF).

## Review Focus
1. Camera without `LeSmartTrack` (older firmware): state read must not break the floodlight/detection state → `tracking: None`, checkbox disabled. Test in Task 1.
2. Other keys in `LeSmartTrack` preserved on write. Test in Task 1.

---

### Task 1: CameraControl tracking state and setter
**Files:** Modify `imocam/control.py` (`light_state`, add `set_tracking`); Test `tests/test_control.py`
**Produces:** `light_state() -> {"on": bool, "detection": bool, "tracking": bool | None}`; `set_tracking(enabled: bool) -> None`.
- [ ] Tests: `test_light_state_reports_tracking` (fake camera with `LeSmartTrack={"Enable": True}` → `tracking is True`); `test_tracking_unknown_when_camera_lacks_it` (get_config raises CameraError for `LeSmartTrack` only → `tracking is None`, `on`/`detection` still read); `test_set_tracking_keeps_other_keys` (`{"Enable": False, "X": 1}` → written `{"Enable": True, "X": 1}`); update the exact-dict assertion at `tests/test_control.py:76`.
- [ ] Run `pytest tests/test_control.py -q` → FAIL; implement; → PASS. Commit `feat: read and switch the camera's motion tracking`.

### Task 2: Route and page checkbox
**Files:** Modify `imocam/web.py` (route `POST /api/tracking`), `imocam/static/index.html` (section "Suivi" above "Lumière": `<input id="tracking" type="checkbox" disabled>` + hint), `imocam/static/app.js` (`renderLight` sets `tracking.checked/disabled`, change handler posts `/api/tracking`); Test `tests/test_web_control.py`
- [ ] Tests: `test_tracking_toggle` (posts True/False → fake control calls `[("tracking", True), ("tracking", False)]`; `{"enabled": 1}` → 400); fake `light_state` gains `"tracking": False` and the GET assertion is updated.
- [ ] Run `pytest tests/test_web_control.py -q` → FAIL; implement; → PASS; `node --check imocam/static/app.js`; full suite green. Commit `feat: motion tracking checkbox on the Direct tab`.

### Task 3: Real camera check
- [ ] Restart imocam from the branch (owner already OK'd restarts for this work? — ask if not).
- [ ] Via the API: enable → read back `tracking: true` → disable → `false`. Leave it **off**.
- [ ] Note what the camera does after tracking (owner checks by walking in front of it if they want).
