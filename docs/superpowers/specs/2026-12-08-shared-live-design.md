# Shared live stream — design (short)

Date: 2026-12-08. Status: approved by the owner in conversation.

## Intent
Two daily annoyances, one cause:
- Coming back to the live tab after another window covered it shows black for a few
  seconds: the page stops the stream when hidden (Chrome on Windows also reports a
  fully covered window as hidden), and coming back starts a new ffmpeg, a new RTSP
  session and waits for the next keyframe.
- A second/third machine gets "live pris": each viewer runs its own ffmpeg and RTSP
  session, capped at 2 by `LiveLimiter`.

## Goals
- Returning to the live view, or a new viewer joining, shows an image at once.
- Any number of viewers (3+ machines) on the same quality share one camera stream.
- The camera never sees more than one stream per quality (2 total for live).

## Non-goals
- No re-encoding, no change to video quality or latency.
- No change to the page's "no stream in a hidden tab" rule (the page still disconnects
  when hidden; the server keeps the camera stream warm instead).

## Anti-goals
- More CPU/RAM/GPU than today in normal use. The relay copies bytes only (no decode,
  no GPU); the GOP cache is ~1–2 MB per quality.
- A camera stream left running forever after everyone left.

## Approaches considered
1. **Server relay with keyframe cache, 1 min grace (chosen).** One ffmpeg per quality,
   fanned out to all viewers; each new viewer gets the init segment + fragments since the
   last keyframe; ffmpeg stops 60 s after the last viewer leaves. Fixes both issues.
2. Keep the page playing while hidden. Fixes only the black screen, not multi-viewer,
   and keeps streaming to hidden tabs.
3. Relay always on. Instant always, but the camera streams to the PC 24/7. Owner
   preferred the 1 min grace.

## Design
- `live.py`: a `LiveRelay` per quality, owned by the web app. Started on the first
  viewer; reads ffmpeg's fragmented MP4 (same command as today), splits it into boxes,
  keeps the init segment (`ftyp`+`moov`) and the fragments (`moof`+`mdat`) since the
  latest keyframe (keyframe = first sample of the fragment not flagged non-sync in
  `trun`/`tfhd` flags).
- A viewer subscribes: gets init + cached GOP, then live fragments through its own
  bounded queue. A viewer too slow to keep up is dropped (it reconnects), never blocks
  the others.
- Last viewer leaves → 60 s timer → ffmpeg killed. A viewer arriving within 60 s reuses it.
- ffmpeg exits (camera gone, IP changed) → all viewers' streams end (page shows its
  existing error/retry), the relay resets; the next viewer starts a new ffmpeg.
- Camera IP: the relay uses the IP at start; if `state.camera_ip` changes, the relay
  restarts on next subscribe.
- `/live/<quality>.mp4` keeps its URL and response format; the page needs no change
  beyond what testing shows (the existing live-edge jump handles a GOP that starts at a
  non-zero timestamp).
- No viewer cap any more for live. `LiveLimiter` still counts camera connections for
  the HD snapshot (builder's call: snapshot may instead read a frame from a running
  main relay).

## Left to the builder
- Box parsing details, queue sizes, the snapshot/limiter interplay, test fakes.
