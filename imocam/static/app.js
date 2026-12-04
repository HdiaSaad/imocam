"use strict";
const $ = (id) => document.getElementById(id);
let liveSrc = "sub";
let liveOn = true;
let current = null; // clip shown in the player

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

function showLive() {
  const v = $("live");
  $("live-off").hidden = liveOn;
  $("live-msg").hidden = true;
  v.pause();
  v.removeAttribute("src");
  v.load(); // closes the previous stream, so the server stops its ffmpeg
  if (!liveOn) return;
  v.src = `/live/${liveSrc}.mp4?t=${Date.now()}`;
  v.play().catch(() => {});
}
$("live").addEventListener("error", () => {
  if (!liveOn || !$("live").getAttribute("src")) return;
  $("live-msg").textContent = liveSrc === "main"
    ? "HD indisponible (navigateur sans HEVC ou caméra occupée) — essaie Léger."
    : "Direct indisponible (caméra injoignable ou occupée).";
  $("live-msg").hidden = false;
});
// Jump to the live edge if the browser falls behind.
setInterval(() => {
  const v = $("live");
  if (liveOn && v.buffered.length) {
    const edge = v.buffered.end(v.buffered.length - 1);
    if (edge - v.currentTime > 4) v.currentTime = edge - 0.5;
  }
}, 2000);

document.querySelectorAll(".live-controls [data-src]").forEach((b) =>
  b.addEventListener("click", () => {
    liveSrc = b.dataset.src; liveOn = true;
    document.querySelectorAll(".live-controls [data-src]").forEach((x) => x.classList.toggle("on", x === b));
    showLive();
  }));
$("stop").addEventListener("click", () => {
  liveOn = false;
  document.querySelectorAll(".live-controls [data-src]").forEach((x) => x.classList.remove("on"));
  showLive();
});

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

// No stream in a hidden tab (saves the camera, network and CPU); resume when shown.
let pausedHidden = false;
document.addEventListener("visibilitychange", () => {
  if (document.hidden && liveOn) { pausedHidden = true; liveOn = false; showLive(); }
  else if (!document.hidden && pausedHidden) { pausedHidden = false; liveOn = true; showLive(); }
});

$("day").value = isoDay(new Date());
refreshStatus();
showLive();
loadDay();
setInterval(refreshStatus, 15000);
setInterval(() => { if (!current && $("day").value === isoDay(new Date())) loadDay(); }, 60000);
