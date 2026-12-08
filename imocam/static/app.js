"use strict";
const $ = (id) => document.getElementById(id);
let liveSrc = "sub";
let liveWanted = true; // the owner's choice (Arrêter / Léger / HD)
let current = null;    // clip shown in the player

const pad = (n) => String(n).padStart(2, "0");
const isoDay = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const hhmmss = (iso) => iso.slice(11, 19);
const dur = (s) => `${Math.floor(s / 60)}:${pad(s % 60)}`;
const mb = (b) => (b / 1048576).toFixed(0) + " Mo";
const size = (b) => b < 1073741824 ? mb(b) : (b / 1073741824).toFixed(1) + " Go";

function ago(iso) {
  if (!iso) return "jamais";
  const m = Math.round((Date.now() - new Date(iso)) / 60000);
  return m < 1 ? "à l'instant" : `il y a ${m} min`;
}

// Session expired (viewer on the home network): back to the login page.
async function api(url, opts) {
  const r = await fetch(url, opts);
  if (r.status === 401) { location.href = "/login"; throw new Error("login required"); }
  return r;
}
const postJson = (url, body) => api(url, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});
const remote = !["127.0.0.1", "localhost"].includes(location.hostname);
$("logout").hidden = !remote;

async function refreshStatus() {
  try {
    const s = await (await api("/api/status")).json();
    $("cam").innerHTML = `<i class="dot ${s.camera_online ? "ok" : "bad"}"></i>caméra ${s.camera_online ? "en ligne" : "hors ligne"}`;
    $("sync").textContent = `synchro ${ago(s.last_sync)}` + (s.backlog ? ` · ${s.backlog} clips en attente` : "");
    $("disk").textContent = `${s.clip_count} clips · ${size(s.disk_used)} / ${size(s.disk_cap)}`;
    $("err").hidden = !s.last_error;
    $("err").textContent = s.last_error || "";
  } catch {
    $("cam").innerHTML = `<i class="dot bad"></i>imocam injoignable`;
  }
}

// ---- tabs -----------------------------------------------------------------------
const TABS = ["direct", "enregistrements", "parametres"];
const tab = () => (TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "direct");
function showTab() {
  const t = tab();
  for (const name of TABS) $(`tab-${name}`).hidden = name !== t;
  document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("on", a.dataset.tab === t));
  if (t !== "direct") stopMove();
  showLive();
  if (t === "direct") { refreshLight(); refreshNotify(); }
  else if (t === "enregistrements") loadDay();
  else { loadSettings(); loadCameraSettings(); }
}
window.addEventListener("hashchange", showTab);

// ---- live -----------------------------------------------------------------------
// Streams only while wanted, on the Direct tab, and the browser tab is visible.
const liveActive = () => liveWanted && tab() === "direct" && !document.hidden;
let liveShown = null; // what is currently playing, to avoid restarting the stream for nothing
let liveAbort = null; // stops the current stream download
function showLive() {
  const want = liveActive() ? liveSrc : null;
  $("live-off").hidden = liveWanted;
  if (want === liveShown) return;
  liveShown = want;
  stopStream();
  $("live-msg").hidden = true;
  if (want) startStream(want);
}
function stopStream() {
  if (liveAbort) { liveAbort.abort(); liveAbort = null; }
  const v = $("live"), old = v.src;
  v.pause();
  v.removeAttribute("src");
  v.load(); // closes the previous stream, so the server stops its ffmpeg
  if (old.startsWith("blob:")) URL.revokeObjectURL(old);
}
function liveFailed() {
  $("live-msg").textContent = liveSrc === "main"
    ? "HD indisponible (navigateur sans HEVC ou caméra occupée) — essaie Léger."
    : "Direct indisponible (caméra injoignable ou occupée).";
  $("live-msg").hidden = false;
}
async function startStream(quality) {
  const ctl = new AbortController();
  liveAbort = ctl;
  const url = `/live/${quality}.mp4?t=${Date.now()}`;
  try {
    const played = await playMse(url, $("live"), ctl.signal);
    if (ctl.signal.aborted) return;
    if (!played) { liveFailed(); return; } // the camera sent nothing
    // The stream ended after playing (server restarted it, or this viewer fell too far
    // behind): reconnect once; a reconnect that brings no video shows the error instead.
    setTimeout(() => {
      if (liveAbort !== ctl || liveShown !== quality) return; // the owner changed something
      stopStream();
      startStream(quality);
    }, 1000);
  } catch (e) {
    if (ctl.signal.aborted) return;
    if (e.message === "no-mse") { // old browsers / iPhone: plain progressive playback
      $("live").src = url;
      $("live").play().catch(() => {});
    } else liveFailed();
  }
}

// Codec string for MediaSource, read from the stream's init segment (avcC / hvcC box).
function codecFromInit(d) {
  const find = (s) => {
    outer: for (let i = 0; i + 4 <= d.length; i++) {
      for (let k = 0; k < 4; k++) if (d[i + k] !== s.charCodeAt(k)) continue outer;
      return i;
    }
    return -1;
  };
  const hex = (n) => n.toString(16).padStart(2, "0");
  let i = find("avcC");
  if (i >= 0) return `avc1.${hex(d[i + 5])}${hex(d[i + 6])}${hex(d[i + 7])}`;
  i = find("hvcC");
  if (i < 0) return null;
  const b = d[i + 5], space = b >> 6, tier = (b >> 5) & 1, idc = b & 31;
  let compat = ((d[i + 6] << 24) | (d[i + 7] << 16) | (d[i + 8] << 8) | d[i + 9]) >>> 0, rev = 0;
  for (let k = 0; k < 32; k++) { rev = ((rev << 1) | (compat & 1)) >>> 0; compat >>>= 1; }
  const cons = [...d.subarray(i + 10, i + 16)];
  while (cons.length && cons[cons.length - 1] === 0) cons.pop();
  const entry = find("hev1") >= 0 ? "hev1" : "hvc1";
  return `${entry}.${["", "A", "B", "C"][space]}${idc}.${rev.toString(16)}.${tier ? "H" : "L"}${d[i + 16]}`
    + cons.map((c) => "." + c.toString(16)).join("");
}

// Low-latency live: read the stream as fast as it arrives (a plain <video src> lets
// the browser fall behind by a minute or more), feed it to MediaSource and always
// play the newest frame. Resolves when the stream ends, with true if video arrived after
// the init segment; throws "no-mse" if unsupported.
async function playMse(url, video, signal) {
  if (!window.MediaSource) throw new Error("no-mse");
  const resp = await api(url, { signal });
  if (!resp.ok) throw new Error(`http ${resp.status}`);
  const reader = resp.body.getReader();
  // Collect bytes until the init segment (ftyp + moov) is complete.
  let head = new Uint8Array(0), initEnd = -1;
  while (initEnd < 0) {
    const { done, value } = await reader.read();
    if (done) return false;
    const merged = new Uint8Array(head.length + value.length);
    merged.set(head); merged.set(value, head.length); head = merged;
    for (let off = 0; off + 8 <= head.length;) {
      const size = new DataView(head.buffer).getUint32(off);
      const type = String.fromCharCode(...head.subarray(off + 4, off + 8));
      if (size < 8 || off + size > head.length) break;
      off += size;
      if (type === "moov") { initEnd = off; break; }
    }
  }
  const codec = codecFromInit(head.subarray(0, initEnd));
  const mime = `video/mp4; codecs="${codec}"`;
  if (!codec || !MediaSource.isTypeSupported(mime)) {
    reader.cancel();
    throw new Error("no-mse");
  }
  const ms = new MediaSource();
  video.src = URL.createObjectURL(ms);
  await new Promise((r) => ms.addEventListener("sourceopen", r, { once: true }));
  const sb = ms.addSourceBuffer(mime);
  let played = head.length > initEnd;
  const queue = [head];
  const pump = () => {
    if (sb.updating || !queue.length || ms.readyState !== "open") return;
    try {
      sb.appendBuffer(queue.shift());
    } catch (e) { // buffer full: drop old video and retry
      if (e.name === "QuotaExceededError" && video.buffered.length) {
        sb.remove(video.buffered.start(0), Math.max(video.buffered.start(0) + 1, video.currentTime - 2));
      } else throw e;
    }
  };
  sb.addEventListener("updateend", () => {
    const b = video.buffered;
    if (b.length) {
      const end = b.end(b.length - 1);
      if (end - video.currentTime > 1.0) video.currentTime = end - 0.15; // stay at the live edge
      if (!sb.updating && video.currentTime - b.start(0) > 20) { // keep memory small
        sb.remove(b.start(0), video.currentTime - 5);
        return;
      }
    }
    if (video.paused) video.play().catch(() => {});
    pump();
  });
  pump();
  for (;;) {
    const { done, value } = await reader.read();
    if (done || signal.aborted) return played;
    played = true;
    queue.push(value);
    pump();
  }
}
$("live").addEventListener("error", () => {
  if (liveShown && $("live").getAttribute("src") && !$("live").src.startsWith("blob:")) liveFailed();
});
// Safety net: jump to the live edge if playback still falls behind.
setInterval(() => {
  const v = $("live");
  if (liveShown && v.buffered.length) {
    const edge = v.buffered.end(v.buffered.length - 1);
    if (edge - v.currentTime > 2) v.currentTime = edge - 0.2;
  }
}, 1000);

document.querySelectorAll(".live-controls [data-src]").forEach((b) =>
  b.addEventListener("click", () => {
    liveSrc = b.dataset.src; liveWanted = true; liveShown = null;
    document.querySelectorAll(".live-controls [data-src]").forEach((x) => x.classList.toggle("on", x === b));
    showLive();
  }));
$("stop").addEventListener("click", () => {
  liveWanted = false;
  document.querySelectorAll(".live-controls [data-src]").forEach((x) => x.classList.remove("on"));
  showLive();
});

// ---- screenshot: a fresh HD picture from the camera, downloaded to this device ----
$("snap").addEventListener("click", async () => {
  const btn = $("snap");
  btn.disabled = true;
  btn.textContent = "📷 Capture…";
  $("snap-msg").hidden = true;
  try {
    const r = await api("/api/snapshot");
    if (!r.ok) {
      let msg = "capture impossible";
      try { msg = (await r.json()).error || msg; } catch { /* not JSON */ }
      throw new Error(msg);
    }
    const name = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = name ? name[1] : "imocam.jpg";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (e) {
    $("snap-msg").textContent = `Capture : ${e.message}`;
    $("snap-msg").hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = "📷 Capture";
  }
});

// ---- full screen: the zoomable frame, so zoom and pan keep working ---------------
function toggleFullscreen(frame) {
  if (document.fullscreenElement || document.webkitFullscreenElement) {
    (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    return;
  }
  const req = frame.requestFullscreen || frame.webkitRequestFullscreen;
  if (req) req.call(frame).catch?.(() => {});
  else { // iPhone: only the video itself can go full screen
    const v = frame.querySelector("video");
    if (v && v.webkitEnterFullscreen) v.webkitEnterFullscreen();
  }
}
document.querySelectorAll("[data-fullscreen]").forEach((b) => {
  b.addEventListener("click", () => toggleFullscreen($(b.dataset.fullscreen)));
});
$("live-zoom").addEventListener("dblclick", () => toggleFullscreen($("live-zoom")));

// ---- camera controls ------------------------------------------------------------
function ctlError(msg) {
  $("ctl-msg").textContent = msg;
  $("ctl-msg").hidden = !msg;
}
async function ctlReply(r) {
  if (r.ok) { ctlError(""); return r; }
  let msg = "commande refusée";
  try { msg = (await r.json()).error || msg; } catch { /* not JSON */ }
  ctlError(msg);
  throw new Error(msg);
}

// Moves: the page confirms every 500 ms while the button is held; if it stops
// confirming (tab closed, Wi-Fi lost) imocam stops the camera by itself. A
// confirmation can never start a move, and is skipped while a request is pending.
let moving = null, moveTimer = null, confirmPending = false;
function sendMove(dir) {
  return postJson("/api/ptz", { direction: dir }).then(ctlReply).catch(() => {});
}
function confirmMove(dir) {
  if (confirmPending) return;
  confirmPending = true;
  postJson("/api/ptz", { direction: dir, confirm: true }).then(ctlReply).catch(() => {})
    .finally(() => { confirmPending = false; });
}
function startMove(dir) {
  if (moving === dir) return;
  moving = dir;
  clearInterval(moveTimer);
  document.querySelectorAll(".pad [data-dir]").forEach((b) => b.classList.toggle("on", b.dataset.dir === dir));
  sendMove(dir);
  moveTimer = setInterval(() => confirmMove(dir), 500);
}
function stopMove() {
  if (!moving) return;
  moving = null;
  clearInterval(moveTimer);
  document.querySelectorAll(".pad [data-dir]").forEach((b) => b.classList.remove("on"));
  sendMove(null);
}
document.querySelectorAll(".pad [data-dir]").forEach((b) => {
  b.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    b.setPointerCapture(e.pointerId);
    startMove(b.dataset.dir);
  });
  for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) b.addEventListener(ev, stopMove);
  b.addEventListener("contextmenu", (e) => e.preventDefault()); // long press on phones
});
const KEYS = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" };
document.addEventListener("keydown", (e) => {
  const dir = KEYS[e.key];
  if (!dir || tab() !== "direct" || $("player").open || e.target.matches("input, select, textarea")) return;
  e.preventDefault();
  startMove(dir);
});
document.addEventListener("keyup", (e) => { if (KEYS[e.key] === moving) stopMove(); });
window.addEventListener("blur", stopMove);

// Floodlight, detection light and motion tracking: always show what the camera really has.
let light = null;
function renderLight() {
  const b = $("light");
  b.disabled = $("detection").disabled = light === null;
  $("tracking").textContent = "Suivi de mouvement : " + (light === null || light.tracking === null
    ? "état inconnu" : light.tracking ? "actif" : "inactif");
  if (light === null) { b.textContent = "💡 Projecteur indisponible"; return; }
  b.textContent = light.on ? "💡 Éteindre le projecteur" : "💡 Allumer le projecteur";
  b.classList.toggle("on", light.on);
  $("detection").checked = light.detection;
}
async function refreshLight() {
  try {
    light = await (await ctlReply(await api("/api/light"))).json();
  } catch { light = null; }
  renderLight();
}
$("light").addEventListener("click", async () => {
  const want = !light.on;
  $("light").disabled = true;
  try { await ctlReply(await postJson("/api/light", { on: want })); } catch { /* shown */ }
  refreshLight();
});
$("detection").addEventListener("change", async () => {
  const want = $("detection").checked;
  $("detection").disabled = true;
  try { await ctlReply(await postJson("/api/light/detection", { enabled: want })); } catch { /* shown */ }
  refreshLight();
});

// ---- zoom (in the browser only: recordings are untouched) ---------------------------
function zoomable(frame, bar) {
  const video = frame.querySelector("video");
  const z = { s: 1, x: 0, y: 0 };
  const level = bar.querySelector(".zoom-level");
  function apply() {
    const w = frame.clientWidth, h = frame.clientHeight;
    z.s = Math.min(4, Math.max(1, z.s));
    z.x = Math.min(0, Math.max(w - w * z.s, z.x));
    z.y = Math.min(0, Math.max(h - h * z.s, z.y));
    video.style.transform = `translate(${z.x}px, ${z.y}px) scale(${z.s})`;
    level.textContent = `${z.s.toFixed(1)}×`;
    frame.classList.toggle("zoomed", z.s > 1);
  }
  function zoomAt(factor, cx, cy) { // keep the point under (cx, cy) in place
    const s = Math.min(4, Math.max(1, z.s * factor));
    z.x = cx - (cx - z.x) * (s / z.s);
    z.y = cy - (cy - z.y) * (s / z.s);
    z.s = s;
    apply();
  }
  const center = () => [frame.clientWidth / 2, frame.clientHeight / 2];
  bar.querySelector("[data-z=in]").addEventListener("click", () => zoomAt(1.25, ...center()));
  bar.querySelector("[data-z=out]").addEventListener("click", () => zoomAt(0.8, ...center()));
  bar.querySelector("[data-z=reset]").addEventListener("click", () => { z.s = 1; apply(); });
  frame.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = frame.getBoundingClientRect();
    zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  // Drag to pan (zoomed only) and two-finger pinch.
  const pts = new Map();
  let pinch = null;
  frame.addEventListener("pointerdown", (e) => {
    if (e.target !== video && e.target !== frame) return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 2) {
      const [a, b] = [...pts.values()];
      pinch = Math.hypot(a.x - b.x, a.y - b.y);
    }
    if (z.s > 1 || pts.size === 2) frame.setPointerCapture(e.pointerId);
  });
  frame.addEventListener("pointermove", (e) => {
    const prev = pts.get(e.pointerId);
    if (!prev) return;
    const cur = { x: e.clientX, y: e.clientY };
    pts.set(e.pointerId, cur);
    if (pts.size === 2 && pinch) {
      const [a, b] = [...pts.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      const r = frame.getBoundingClientRect();
      zoomAt(d / pinch, (a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top);
      pinch = d;
    } else if (pts.size === 1 && z.s > 1) {
      z.x += cur.x - prev.x; z.y += cur.y - prev.y;
      apply();
    }
  });
  const up = (e) => { pts.delete(e.pointerId); if (pts.size < 2) pinch = null; };
  for (const ev of ["pointerup", "pointercancel"]) frame.addEventListener(ev, up);
  // Width change (rotation, window resize): start over. Height-only changes (a phone's
  // address bar showing/hiding while scrolling to the controls) keep the zoom.
  let lastWidth = frame.clientWidth;
  window.addEventListener("resize", () => {
    if (frame.clientWidth !== lastWidth) { lastWidth = frame.clientWidth; z.s = 1; }
    apply();
  });
  return { reset() { z.s = 1; apply(); } };
}
const zooms = {};
document.querySelectorAll(".zoom-bar").forEach((bar) => {
  zooms[bar.dataset.zoom] = zoomable($(bar.dataset.zoom), bar);
});

// ---- recordings -----------------------------------------------------------------
async function loadDay() {
  const day = $("day").value;
  let clips;
  try {
    const r = await api(`/api/clips?date=${day}`);
    if (!r.ok) throw new Error(r.status);
    clips = await r.json();
  } catch {
    $("day-info").textContent = "impossible de charger les clips";
    return;
  }
  const grid = $("grid");
  grid.replaceChildren(...clips.map((c) => {
    const card = document.createElement("button");
    card.className = "card";
    card.innerHTML = `<img loading="lazy" alt=""><div><span>${hhmmss(c.start)}</span><small>${dur(c.duration_s)}</small></div>`;
    card.querySelector("img").src = c.jpg;
    card.addEventListener("click", () => openClip(c));
    return card;
  }));
  $("empty").hidden = clips.length > 0;
  const total = clips.reduce((a, c) => a + c.size_bytes, 0);
  $("day-info").textContent = clips.length ? `${clips.length} clips · ${mb(total)}` : "";
}

function shiftDay(n) {
  const d = new Date($("day").value + "T12:00:00");
  d.setDate(d.getDate() + n);
  $("day").value = isoDay(d);
  loadDay();
}
$("prev").addEventListener("click", () => shiftDay(-1));
$("next").addEventListener("click", () => shiftDay(1));
$("day").addEventListener("change", loadDay);

function openClip(c) {
  current = c;
  $("player-title").textContent = `${c.start.slice(0, 10)} · ${hhmmss(c.start)} – ${hhmmss(c.end)}`;
  $("hevc").hidden = true;
  $("dl").href = $("dl2").href = c.mp4;
  $("del").classList.remove("armed");
  $("del").textContent = "Supprimer";
  $("video").src = c.mp4;
  $("player").showModal();
  zooms["player-zoom"].reset();
}
$("video").addEventListener("error", () => { if (current) $("hevc").hidden = false; });
function closePlayer() {
  $("video").pause();
  $("video").removeAttribute("src");
  $("video").load();
  current = null;
  $("player").close();
}
$("close").addEventListener("click", closePlayer);
$("player").addEventListener("cancel", (e) => { e.preventDefault(); closePlayer(); });

$("del").addEventListener("click", async () => {
  const b = $("del");
  if (!b.classList.contains("armed")) {
    b.classList.add("armed");
    b.textContent = "Confirmer la suppression";
    return;
  }
  const id = current.id;
  closePlayer();
  try {
    const r = await api(`/api/clips/${id}`, { method: "DELETE" });
    if (!r.ok && r.status !== 404) throw new Error(r.status);
  } catch {
    $("err").textContent = "suppression impossible";
    $("err").hidden = false;
  }
  loadDay();
  refreshStatus();
});

// No stream in a hidden browser tab (saves the camera, network and CPU).
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopMove();
  showLive();
});

// ---- settings tab: the form is built from what the server offers ------------------
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
let settingsShown = [];
async function loadSettings() {
  try {
    const r = await api("/api/settings");
    if (!r.ok) throw new Error();
    settingsShown = (await r.json()).settings;
    $("settings-fields").innerHTML = settingsShown.map((s) => s.kind === "bool" ? `
      <label class="field">
        <span class="check"><input type="checkbox" name="${esc(s.key)}" ${s.value ? "checked" : ""}> ${esc(s.label)}</span>
        <small>${esc(s.help)}</small>
      </label>` : `
      <label class="field">
        <span>${esc(s.label)}</span>
        <span class="field-input">
          <input type="number" name="${esc(s.key)}" value="${s.value}" min="${s.min}" max="${s.max}"
                 step="${s.integer ? 1 : "any"}" required>
          <span class="unit">${esc(s.unit)}</span>
        </span>
        <small>${esc(s.help)} Par défaut : ${s.default} ${esc(s.unit)}.</small>
      </label>`).join("");
    $("settings-msg").textContent = "";
  } catch {
    $("settings-fields").innerHTML = "";
    $("settings-msg").textContent = "Réglages indisponibles.";
  }
  loadInfo();
}
$("settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const changes = {};
  for (const s of settingsShown) {
    const el = $("settings-form").elements[s.key];
    const v = s.kind === "bool" ? el.checked : Number(el.value);
    if (v !== s.value) changes[s.key] = v;
  }
  if (!Object.keys(changes).length) { $("settings-msg").textContent = "Rien à changer."; return; }
  $("settings-save").disabled = true;
  try {
    const r = await postJson("/api/settings", changes);
    if (!r.ok) {
      let msg = "refusé";
      try { msg = (await r.json()).error || msg; } catch { /* not JSON */ }
      $("settings-msg").textContent = msg;
      return;
    }
    await loadSettings();
    $("settings-msg").textContent = "Enregistré ✓";
    refreshStatus();
  } finally {
    $("settings-save").disabled = false;
  }
});

async function loadInfo() {
  const rows = [];
  try {
    const s = await (await api("/api/status")).json();
    $("version").textContent = s.version ? `version ${s.version}` : "";
    rows.push(["Caméra", `${s.camera_online ? "en ligne" : "hors ligne"} · ${s.camera_ip || "—"}`]);
    rows.push(["Clips sur ce PC", `${s.clip_count} · ${size(s.disk_used)} sur ${size(s.disk_cap)}`]);
    rows.push(["Dernière synchro", ago(s.last_sync) + (s.backlog ? ` · ${s.backlog} anciens clips à copier` : "")]);
  } catch { rows.push(["imocam", "injoignable"]); }
  rows.push(["Carte SD de la caméra", "…"]);
  const show = () => {
    $("info").innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  };
  show();
  try {
    const r = await api("/api/sdcard");
    if (!r.ok) throw new Error();
    const sd = await r.json();
    rows[rows.length - 1][1] = !sd.present ? "absente"
      : `${size(sd.used)} utilisés sur ${size(sd.total)}${sd.ok ? "" : " · ERREUR"}`;
  } catch { rows[rows.length - 1][1] = "illisible (caméra injoignable)"; }
  show();
}

// Camera settings (Paramètres): always show what the camera really has.
const camBoxes = () => document.querySelectorAll("#camera-settings [data-cam]");
function camMsg(text) {
  $("cam-msg").textContent = text || "";
  $("cam-msg").hidden = !text;
}
async function loadCameraSettings(keepMsg = false) {
  camBoxes().forEach((b) => { b.disabled = true; });
  try {
    const r = await api("/api/camera-settings");
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "caméra injoignable");
    const s = await r.json();
    camBoxes().forEach((b) => { b.checked = !!s[b.dataset.cam]; b.disabled = false; });
    if (!keepMsg) camMsg("");
  } catch (e) { camMsg(`Réglages caméra indisponibles : ${e.message}`); }
}
camBoxes().forEach((b) => b.addEventListener("change", async () => {
  camBoxes().forEach((x) => { x.disabled = true; });
  let failed = false;
  try {
    const r = await postJson("/api/camera-settings", { [b.dataset.cam]: b.checked });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "refusé");
  } catch (e) { failed = true; camMsg(`Réglage non appliqué : ${e.message}`); }
  loadCameraSettings(failed);
}));

// Direct tab shortcut for the detection notification (same setting as in Paramètres).
async function refreshNotify() {
  try {
    const r = await api("/api/settings");
    if (!r.ok) throw new Error();
    const s = (await r.json()).settings.find((x) => x.key === "notify_on_detection");
    $("notify").checked = !!(s && s.value);
    $("notify").disabled = !s;
  } catch { $("notify").disabled = true; }
}
$("notify").addEventListener("change", async () => {
  const want = $("notify").checked;
  $("notify").disabled = true;
  try {
    const r = await postJson("/api/settings", { notify_on_detection: want });
    if (!r.ok) { $("notify").checked = !want; ctlError("réglage refusé"); }
  } catch { $("notify").checked = !want; }
  $("notify").disabled = false;
});

$("day").value = isoDay(new Date());
refreshStatus();
showTab();
setInterval(refreshStatus, 15000);
setInterval(() => { if (tab() === "direct" && !document.hidden) refreshLight(); }, 15000);
setInterval(() => {
  if (tab() === "enregistrements" && !current && $("day").value === isoDay(new Date())) loadDay();
}, 60000);
