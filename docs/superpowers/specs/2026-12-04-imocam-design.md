# imocam — Design

Date: 2026-12-04
Status: draft v2, awaiting owner approval

## 1. Intent and why

imocam is a personal, home-only replacement for the IMOU desktop app (v6.2.0) for one
IMOU (Dahua-made) camera. The owner wants:

1. **Privacy** — video must not travel through IMOU's cloud.
2. **Local copies** of the camera's motion clips, on this PC, under the owner's control.
3. **Low resource use** — the IMOU app runs 6 processes (embedded Chromium `libcef.dll`
   144 MB, a GPU process, a permanent cloud MQTT link). imocam must be far lighter.

Single user, single PC (Windows 11, 192.168.1.9), single camera, home LAN only.

**Key decision (owner):** the camera itself is the recorder. It already detects motion and
records clips to its own SD card, even when the PC is off. imocam does not record; it
**views live** and **copies the camera's clips to the PC** whenever the PC is on.

## 2. Verified facts (2026-12-04)

| Fact | Evidence |
|---|---|
| Camera at **192.168.1.12** (also .18, same MAC), serial **9F0000000000000** | ARP; IMOU logs; SDK login returns the serial |
| Open ports: 80 (no HTTP served), 554 RTSP, 8086 (`AEDA HTTP Server`, IMOU private streaming, rejects Dahua CGI with 500), 37777 (Dahua private protocol) | `nmap -sT -p-` |
| Credentials `admin` / device password work on RTSP and 37777 | ffprobe; SDK login |
| Live main stream: **H.265 1920×1080 25 fps**, no audio | `ffprobe .../cam/realmonitor?channel=1&subtype=0` |
| Live sub stream: **H.264 640×480** | same, `subtype=1` |
| RTSP playback URL (`/cam/playback`) → 404; Dahua HTTP CGI API unavailable | tests |
| **SD card listing works** via `dhnetsdk.dll` `CLIENT_LoginEx2` + `CLIENT_QueryRecordFile` on 37777: 472 motion clips in 7 days, ~45 s and ~1.7 MB each, files like `/mnt/sd/2026-12-04/001/dav/17/17.15.31-17.16.26[M][0@0][0].dav` | spike |
| **Download works** via `CLIENT_DownloadByRecordFile` → `.dav`; `ffmpeg -c copy` → valid `.mp4` (H.265 1080p, 55 s) in <1 s; thumbnail OK | spike |
| IMOU app streams via cloud even on LAN (`DHHTTP` via `nginxdeviceproxy-online-fk.imoulife.com:443`) and holds MQTT to `iotmqtt-app-ipv6-fk.easy4ipcloud.com:8883` | IMOU logs, `Get-NetTCPConnection` |

Spike script (throwaway, reference only):
`C:\Users\Ultrapc\AppData\Local\Temp\claude\s\460976100018\scratchpad\spike\sdk_test.py`
— contains working ctypes signatures for `NET_TIME`, `NET_RECORDFILE_INFO` (196 bytes),
login, query, download. The builder should copy what's useful into the real code.

Volume: ~70 clips/day ≈ 120 MB/day ≈ 3.5 GB/month.

## 3. Goals

- **Live view** in the browser on this PC, directly from the camera, no transcoding.
- **Clip sync:** while the PC is on, copy every new motion clip from the SD card to the
  PC as `.mp4` (remux only), with a thumbnail. Catch up on everything missed while the PC
  was off (as far back as the card still holds).
- **Clip browser:** a local page listing clips by day (time, duration, thumbnail), play
  in browser, delete.
- Disk use on the PC bounded by a configurable cap; oldest copies deleted first.
- Starts with Windows; near-zero CPU when idle (a check every 1–2 min, no video decoding
  except when the owner is watching).

## 4. Non-goals (for now)

- Remote access / phone. PC-side recording or motion/AI detection.
- Changing camera settings (motion sensitivity, codec, audio). imocam only reads.
  If a setting needs changing, imocam/the builder reports it and the owner approves first.
- Multiple cameras (don't preclude, don't build).
- Blocking the camera's internet at the router — a planned **later step**, after imocam
  works. SD recording keeps working without internet.
- Deleting clips from the SD card (the camera overwrites oldest itself).

## 5. Anti-goals

- Any imocam traffic to IMOU / easy4ip / imoulife servers (verify during testing).
- Re-encoding video.
- Web UI reachable from other machines (bind `127.0.0.1` only).
- Password in git, in logs, or hard-coded in source.
- Heavy stacks (Docker, Electron, database server, Node build chain).
- Writing anything to the camera.

## 6. Approaches considered

1. **Viewer only** — live + browse clips straight from the SD card. Lightest, but no backup
   if the camera is stolen/the card fails. Not chosen.
2. **Viewer + automatic copy to PC — CHOSEN by owner.**
3. *(Earlier, dropped)* PC records itself on motion events (ffmpeg + rolling buffer):
   heavier, needs PC on 24/7, duplicates what the camera already does.
4. *(Dropped)* Off-the-shelf NVR (Agent DVR, Frigate): heavy, not the owner's own project.

## 7. Design

### 7.1 Components

```
 Camera 192.168.1.12
   ├─ RTSP :554 ──────────► ffmpeg (copy → fMP4) ──► browser live view
   └─ Dahua :37777 ◄─────── imocam service (Python, ctypes → dhnetsdk.dll)
                               • every 1–2 min: login, QueryRecordFile, download new clips
                               • .dav → .mp4 (ffmpeg -c copy) + thumbnail, index in SQLite
                               • enforces disk cap
                               • serves web UI, JSON API and live MP4 on 127.0.0.1
```

Items tagged **[my call]** were decided by the designer, not the owner; owner may override.

### 7.2 Dahua SDK  **[my call]**

- Use `dhnetsdk.dll` via `ctypes` (proven in the spike). Do **not** depend on the IMOU
  install folder at runtime (owner may uninstall IMOU): copy `dhnetsdk.dll` and the DLLs
  it needs into `imocam/sdk/` (not committed), or use Dahua's official NetSDK package if
  simpler. Builder determines the minimal DLL set.
- Keep one login session while syncing; log out between polls or keep alive — builder's
  choice, but handle disconnects and re-login.
- Only read calls: login, QueryRecordFile (or FindFile/FindNextFile), DownloadByRecordFile,
  GetDownloadPos, Logout.

### 7.3 Sync logic  **[my call, revised during build]**

- Measured: the camera sends SD clips at **real-time speed** (60 s clip = 60 s download,
  ~68 KB/s); the SDK's real-time-mode switch doesn't change it. The card held 26 days /
  1,424 clips on 2026-12-04 (~20 h to copy everything).
- So each cycle (every 90 s) downloads **newest first, at most 20 clips**. Quick scan =
  today + yesterday each cycle; full scan = `backfill_days` (default 30) at start and
  hourly. Old clips are caught up gradually while the PC is on.
- Identity = SD path. Last listed clip held back if it ended < 30 s ago (being written).
- Download to temp `.dav`, remux to `.mp4`, thumbnail, index, delete temp. A failed clip
  is retried on later cycles and marked `failed` after 3 attempts; it never blocks others.
- At the disk cap, clips older than the oldest kept clip are not downloaded.

### 7.4 Storage and retention  **[my call]**

- Data folder default `C:\Users\Ultrapc\Desktop\IMOCAM\data\clips\YYYY-MM-DD\HH.MM.SS.mp4`
  (+ `.jpg`). Configurable.
- Index: SQLite (`sqlite3` stdlib): sd_path, start, end, duration, size, type, local path.
- Disk cap default **10 GB** (~3 months at current volume). Delete oldest local clips when
  over cap. Stop syncing (show error) if free disk < 2 GB.
- Deleting a clip in the UI deletes the local copy and marks it so it is not re-downloaded.

### 7.5 Live view  **[my call, revised during build]**

- imocam serves the live view itself at `/live/sub.mp4` and `/live/main.mp4`: one ffmpeg
  per viewer copies the RTSP stream (`-c:v copy`, no audio) into fragmented MP4 that the
  browser plays in a `<video>` element. ffmpeg is killed when the viewer leaves.
- Max 2 simultaneous viewers (camera stream limit).
- Default to the **sub stream (H.264)**; "HD" button for main (H.265, needs HEVC support).
- *Why not go2rtc (original plan):* its local API was reachable by any web page via DNS
  rebinding — a malicious site could have watched the camera live. Serving the stream
  through imocam keeps everything behind its Host/Origin check, removes a process and a
  binary. Cost: ~1–3 s latency instead of near-instant WebRTC.

### 7.6 Web UI  **[my call on layout]**

`http://127.0.0.1:8765`, plain HTML/CSS/JS, no build step.

```
┌ imocam ─────────────────────── camera ● online  sync ● 2 min ago ┐
│ [ live video ]                              Sub (light) | Main HD │
│                                                                   │
│ Clips — ◀ 04/12/2026 ▶            72 clips · 118 MB · disk 3/10 GB│
│ [thumb] 17:15:31  0:55     [thumb] 17:09:46  0:45   ...           │
│ click → plays in a player; delete button                          │
└───────────────────────────────────────────────────────────────────┘
```

Clip playback: `.mp4` H.265 served from disk. If the browser can't play HEVC, show a
"open in default player" link to the file.

### 7.7 Configuration and secrets

- `config.toml` (gitignored): camera IP, user, password, ports, poll interval, data
  folder, disk cap. `config.example.toml` committed.
- Never log the password or credentialed URLs (log lines are redacted). The RTSP URL,
  with the password, is on ffmpeg's command line: visible to processes of the same
  Windows user only (ffmpeg has no other way to receive it).
- Note: the password is also in plaintext in the old project
  `C:\Users\Ultrapc\Desktop\CameraAi\info` and `DownloadIMOU.py`.

### 7.8 Running

- Python 3.12 (installed), minimal deps. `ffmpeg.exe` (already at
  `C:\ffmpeg-2026-04-16\bin`, configurable) and `dhnetsdk.dll` in `sdk/`.
- Autostart: Windows Task Scheduler "at logon", hidden. (The PC doesn't need to be on
  24/7 — the camera records regardless; imocam catches up when the PC starts.)
- Log file with rotation. One ffmpeg per live viewer, started and killed by imocam.

### 7.9 Camera IP changes (owner request, 2026-12-04)

The camera gets its IP by DHCP and may change it when it reboots. imocam must find it
again by itself:
- Config holds the last known IP and the camera **serial** (`9F0000000000000`).
- When login fails, scan the camera's /24 subnet for hosts with TCP 37777 open, log in to
  each, and accept only the one whose serial matches. Save the found IP to
  `data/run/camera_ip.txt` (used before the config IP on next start); the live view
  follows the new IP.
- The owner may also set a DHCP reservation on the router (optional, recommended).

## 8. Constraints and risks

- Camera IP is DHCP and may change on reboot → auto-discovery by serial (§7.9).
- The camera may limit concurrent sessions; IMOU app running at the same time could
  interfere. Test with IMOU closed and open.
- `dhnetsdk.dll` from the IMOU install is a vendor binary; it might attempt outbound
  connections — verify none during sync (`Get-NetTCPConnection` while running).
- H.265 playback in browser depends on the PC's hardware decoder.

## 9. Left to the builder

- Python libraries (web server, TOML), project layout, ctypes wrapper structure.
- Exact ffmpeg flags, polling/backoff details, logging format.
- Tests: unit tests for clip-identity/sync-window logic, retention, filename parsing;
  manual end-to-end against the real camera.
