# Shared Live Stream Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One camera stream per quality shared by every live viewer, with the latest keyframe group cached so a viewer (new or returning) sees an image at once, and the camera stream stopped 60 s after the last viewer leaves.

**Architecture:** A small fragmented-MP4 box splitter (`imocam/fmp4.py`) lets a `LiveRelay` (in `imocam/live.py`) cut ffmpeg's output into the init segment and per-frame fragments, remember the fragments since the last keyframe, and fan new fragments out to per-viewer bounded queues. A `RelayHub` keeps one relay per quality and replaces it when the camera URL changes. `web.py` serves `/live/<quality>.mp4` from the hub; the URL and response format do not change.

**Tech Stack:** Python 3.12, bottle + waitress, ffmpeg subprocess, pytest + webtest (existing).

**Spec:** `docs/superpowers/specs/2026-12-08-shared-live-design.md`

## Global Constraints

- No re-encoding: `live_command()` stays exactly as it is today.
- Grace period after the last viewer leaves: `LIVE_GRACE_S = 60.0`.
- At most one ffmpeg (one camera stream) per quality for live, whatever the number of viewers.
- A slow viewer never blocks the others: per-viewer queue bounded at `VIEWER_QUEUE_MAX = 300` fragments; when full, that viewer's stream ends.
- No new dependencies. Byte copying only (no decode, no GPU).
- User-facing text stays in French, code/comments in English (as today).

## Review Focus

1. Camera unreachable at start (ffmpeg exits with no output): the viewer gets HTTP 502 within `START_TIMEOUT_S = 10` s, not a hang, and the next viewer can start a fresh relay. → test in Task 2.
2. Camera IP changes while a relay is running (or warm): the next viewer gets a relay on the new IP, old viewers' streams end. → test in Task 3.
3. ffmpeg dies mid-stream: every viewer's stream ends (no viewer stuck waiting forever) and the relay can be started again. → test in Task 2.
4. A viewer leaves and comes back within 60 s: no second ffmpeg is started. → test in Task 2.
5. ffmpeg chunk boundaries fall anywhere (mid-header, mid-box): fragments are still reassembled byte-exact. → test in Task 1.

---

### Task 1: fMP4 box splitter and keyframe detection

**Files:**
- Create: `imocam/fmp4.py`
- Test: `tests/test_fmp4.py`

**Interfaces:**
- Produces:
  - `class BoxSplitter` with `feed(data: bytes) -> list[tuple[str, bytes]]`: returns each complete top-level box as `(type, whole_box_bytes)`; keeps partial data for the next call. Handles 64-bit `largesize` (size field == 1).
  - `class FragmentAssembler` with `feed(data: bytes) -> list[tuple[str, bytes]]` returning items of kind `"init"` (ftyp+moov concatenated, emitted once moov completes) or `"frag"` (moof+mdat concatenated, emitted when the mdat completes). Other top-level boxes are ignored.
  - `is_keyframe(moof: bytes) -> bool`

Keyframe rule (ISO 14496-12): sample flag bit `0x00010000` = non-sync. Walk `moof → traf → tfhd, trun`. First sample's flags are, in order of precedence: `trun.first_sample_flags` (trun flag `0x004`), else the first sample's own flags (trun flag `0x400`), else `tfhd.default_sample_flags` (tfhd flag `0x020`). If none is present, return `True` (worst case: the cache holds only the last fragment, same as today's behaviour).

- [ ] **Step 1: Write the failing tests** in `tests/test_fmp4.py`, with a helper `box(type, payload)` and helpers building a minimal `moof` with `traf`/`tfhd`/`trun` full-boxes:
  - `test_splitter_reassembles_across_any_chunking`: stream = ftyp+moov+moof+mdat; for every split size 1..len, feeding the chunks yields the same 4 boxes byte-exact.
  - `test_assembler_emits_init_then_frags`: yields `[("init", ftyp+moov), ("frag", moof+mdat), ("frag", moof2+mdat2)]`.
  - `test_keyframe_from_trun_first_sample_flags`: trun flag 0x004 with first_sample_flags 0x02000000 → True; with 0x01010000 → False.
  - `test_keyframe_from_tfhd_default_flags`: no trun flags, tfhd flag 0x020 default 0x01010000 → False.
  - `test_keyframe_without_flags_is_true`.
  - `test_largesize_box`: a box with size=1 and 64-bit size is returned whole.
- [ ] **Step 2: Run** `.venv\Scripts\python -m pytest tests/test_fmp4.py -v` — expected FAIL (module missing).
- [ ] **Step 3: Implement** `imocam/fmp4.py` as specified (stdlib `struct` only).
- [ ] **Step 4: Run** the same command — expected PASS.
- [ ] **Step 5: Check against the real camera stream** (read-only): run ffmpeg with `live_command()` for `sub` and `main` for ~5 s into a file in the scratchpad, feed the file to `FragmentAssembler`, print how many frags are keyframes. Expected: one init, keyframes roughly every 1–2 s (not every frame, not none). If none or all, fix the flag walk before going on.
- [ ] **Step 6: Commit** `feat: fragmented MP4 splitter with keyframe detection`.

### Task 2: LiveRelay — one ffmpeg, many viewers, GOP cache, 60 s grace

**Files:**
- Modify: `imocam/live.py` (add `LiveRelay`, constants; remove `stream_live`)
- Test: `tests/test_live.py` (replace `test_stream_live_kills_ffmpeg_when_viewer_leaves`; keep the `live_command` and limiter tests)

**Interfaces:**
- Consumes: `FragmentAssembler`, `is_keyframe` (Task 1).
- Produces:
  - Constants `LIVE_GRACE_S = 60.0`, `VIEWER_QUEUE_MAX = 300`, `START_TIMEOUT_S = 10.0`.
  - `class LiveRelay(command: list[str], grace_s: float = LIVE_GRACE_S, popen=subprocess.Popen, start_timeout: float = START_TIMEOUT_S)`
  - `LiveRelay.subscribe() -> Iterator[bytes]`: generator. Starts ffmpeg if not running (cancels a pending grace stop otherwise). Waits up to `start_timeout` for the init segment and a first keyframe; if none, ends without yielding. Then yields init, then the cached fragments since the last keyframe, then each new fragment. Ends when the relay stops or the viewer's queue overflowed. `close()` on the generator unsubscribes.
  - `LiveRelay.command: list[str]` (read-only, used by the hub), `LiveRelay.running -> bool`, `LiveRelay.stop() -> None` (kills ffmpeg, ends every viewer).

Behaviour: one reader thread per ffmpeg run reads `proc.stdout.read1(CHUNK)`, feeds the assembler; on a keyframe fragment the cache restarts at it, other fragments are appended; each fragment is put (non-blocking) in every viewer queue; a full queue → that viewer gets the end sentinel and is removed. When ffmpeg's output ends, the relay resets (no init, empty cache) and ends all viewers. When the viewer count drops to 0, a `threading.Timer(grace_s)` stops the relay unless a viewer arrived meanwhile. Fragments that arrive before the first keyframe are dropped (a viewer must start on a keyframe).

- [ ] **Step 1: Write the failing tests** with a `FakeProc` whose `stdout.read1` serves pre-built ftyp+moov and frags (key, delta, delta, key, delta) from Task 1's test helpers, then blocks on an `Event` until killed (returns `b""` after kill); `popen` counts calls:
  - `test_second_viewer_shares_one_ffmpeg`: two `subscribe()` generators → `popen` called once.
  - `test_late_viewer_starts_at_last_keyframe`: after all 5 frags are read, a new viewer receives `init + key2 + delta` (not key1).
  - `test_viewer_back_within_grace_reuses_ffmpeg`: `grace_s=0.2`; close the only viewer, subscribe again after 0.05 s → `popen` still 1, proc not killed.
  - `test_ffmpeg_stops_after_grace`: `grace_s=0.05`; close the only viewer, wait 0.2 s → proc killed, `running` False; a new subscribe calls `popen` again.
  - `test_camera_unreachable_ends_quickly`: proc whose `read1` returns `b""` immediately → `list(subscribe())` is `[]` within 1 s with `start_timeout=0.5`; next subscribe calls `popen` again.
  - `test_ffmpeg_death_ends_all_viewers`: two viewers mid-stream, proc output ends → both generators finish.
  - `test_slow_viewer_dropped_others_continue`: `VIEWER_QUEUE_MAX` patched to 2; viewer A never reads, viewer B reads → A's generator ends after it is drained, B keeps receiving.
- [ ] **Step 2: Run** `.venv\Scripts\python -m pytest tests/test_live.py -v` — expected FAIL.
- [ ] **Step 3: Implement** `LiveRelay` in `imocam/live.py`; delete `stream_live` (its only caller changes in Task 3). Log `live relay started/stopped (<quality-free command summary>)` without the RTSP URL (it carries the password).
- [ ] **Step 4: Run** the same command — expected PASS, and no test takes more than ~1 s.
- [ ] **Step 5: Commit** `feat: shared live relay with keyframe cache and 60 s grace`.

### Task 3: RelayHub and the web route

**Files:**
- Modify: `imocam/live.py` (add `RelayHub`)
- Modify: `imocam/web.py:18,54,129-145` (route uses the hub; `make_app` gains `live_hub=None`)
- Modify: `imocam/snapshot.py` docstring only (its limiter is now snapshot-only)
- Test: `tests/test_live.py`, `tests/test_web.py` (rewrite the 4 tests that patch `imocam.web.stream_live`; delete `test_live_busy_503`)

**Interfaces:**
- Consumes: `LiveRelay`, `live_command` (Task 2).
- Produces:
  - `class RelayHub(make_relay: Callable[[list[str]], LiveRelay] = LiveRelay)` with `stream(cfg: Config, quality: str) -> Iterator[bytes]`: builds `live_command(cfg, quality)`; if the relay for that quality exists with a different command (IP or password changed), calls its `stop()` and makes a new one; returns `relay.subscribe()`. Thread-safe (one lock).
  - `make_app(..., live_hub: RelayHub | None = None)`: defaults to `RelayHub()`. The route calls `hub.stream(live_cfg, quality)`; `StopIteration` on the first `next()` → 502 as today. The snapshot keeps its own `LiveLimiter(max_viewers=1)`.

- [ ] **Step 1: Write the failing tests:**
  - `tests/test_live.py::test_hub_one_relay_per_quality`: fake `make_relay` records commands; `stream(cfg,"sub")` twice and `stream(cfg,"main")` once → 2 relays made.
  - `tests/test_live.py::test_hub_replaces_relay_when_ip_changes`: `stream` with ip .18 then .20 → first fake relay's `stop()` called, second relay's command contains `192.168.1.20`.
  - `tests/test_web.py`: replace `monkeypatch.setattr("imocam.web.stream_live", …)` with a `FakeHub` passed via `make_app(..., live_hub=FakeHub())` (the `ctx` fixture gains it); `test_live_route_streams_mp4`, `test_live_uses_current_camera_ip` keep their assertions; add `test_live_empty_stream_502` (hub yields nothing → 502); add `test_three_viewers_allowed` (three successive GETs on `/live/sub.mp4` all 200).
- [ ] **Step 2: Run** `.venv\Scripts\python -m pytest tests/test_live.py tests/test_web.py -v` — expected FAIL.
- [ ] **Step 3: Implement** `RelayHub` and wire it in `web.py`; remove the `LiveBusy` branch from the live route (keep it for the snapshot route).
- [ ] **Step 4: Run** the full suite `.venv\Scripts\python -m pytest -q` — expected all PASS.
- [ ] **Step 5: Commit** `feat: live route serves every viewer from one shared relay per quality`.

### Task 4: Page reconnects by itself after a dropped stream

**Files:**
- Modify: `imocam/static/app.js:88-102` (`startStream`), `:131-192` (`playMse` returns whether video data was received)

**Interfaces:**
- Consumes: the server ends a viewer's stream when its queue overflows or the relay restarts (Tasks 2–3).
- Produces: `playMse(url, video, signal) -> Promise<boolean>` — `true` if at least one fragment after the init segment was appended.

Behaviour: when the stream ends by itself after having played (`true`), and the live is still wanted for the same quality, restart it after 1 s without showing an error. If it ends without having played, show `liveFailed()` as today. Never more than one automatic restart in a row without video in between (no loop against a dead camera).

- [ ] **Step 1: Implement** the change.
- [ ] **Step 2: Manual check on this PC** (after Task 5's restart): in DevTools, Network tab, block `/live/` briefly or restart imocam while watching → the image comes back by itself within ~2 s; with the camera unplugged → the existing error message appears, no endless retries in the Network tab.
- [ ] **Step 3: Commit** `feat: live view reconnects by itself after a dropped stream`.

### Task 5: Check on the real setup

**Files:** none (verification only).

- [ ] **Step 1:** Stop the running imocam (the autostart instance: `Stop-Process` on the `pythonw -m imocam` processes after confirming with the owner), start it from the branch with `.venv\Scripts\pythonw -m imocam --config config.toml`.
- [ ] **Step 2:** Open the live view (HD). Cover the window with another one for 10 s, come back → image within ~0.5 s, no long black. Check `Get-CimInstance Win32_Process` shows one ffmpeg for `subtype=0`.
- [ ] **Step 3:** Open the live view in 3 browser windows (or this PC + phone + another PC) on the same quality → all three play; still one ffmpeg per quality.
- [ ] **Step 4:** Close every viewer, wait 70 s → no ffmpeg left.
- [ ] **Step 5:** HD screenshot button still works while live is open.
- [ ] **Step 6:** Measure the imocam process CPU over 10 s with one HD viewer (same method as before: `(Get-Process -Id <pid>).CPU` delta) — expected well under 5 % of a core.
