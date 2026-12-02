// Saathi technician app: mic -> server -> Gemini Live, audio back, transcript, citations, actions.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const state = { ws: null, micCtx: null, playCtx: null, capture: null, playback: null, stream: null,
  speaking: false, lastSpeechEnd: null, speechStart: null, noiseFloor: 0.004, inSpeech: false,
  modelPlaying: false, measuredSinceSpeech: false, latencies: [], currentModelBubble: null,
  currentUserBubble: null, noiseDb: null };

// remember setup
for (const id of ["tech", "machine", "lang"]) {
  const v = localStorage.getItem("saathi." + id);
  if (v) $(id).value = v;
}

function setStatus(text, orbClass) {
  $("status").textContent = text;
  if (orbClass !== undefined) $("orb").className = "orb " + orbClass;
}

function bubble(role, text) {
  const b = document.createElement("div");
  b.className = "bub " + role;
  b.textContent = text;
  $("feed").appendChild(b);
  b.scrollIntoView({ behavior: "smooth", block: "end" });
  return b;
}

function addChips(el, cites) {
  if (!cites || !cites.length || !el) return;
  const wrap = document.createElement("div");
  wrap.className = "chips";
  for (const c of cites) {
    const s = document.createElement("span");
    s.className = "chip";
    s.textContent = c.cite;
    s.title = c.title || "";
    wrap.appendChild(s);
  }
  el.appendChild(wrap);
}

const TOOL_LABEL = {
  search_knowledge: "Searching manuals, SOPs & past tickets", check_spares: "Checking live store stock",
  propose_action: "Preparing work order", confirm_action: "Creating in maintenance system",
  cancel_action: "Cancelling", capture_fix: "Saving your fix for review", escalate: "Alerting supervisor",
};
const toolRows = {};

function onTool(msg) {
  if (msg.status === "running") {
    const t = document.createElement("div");
    t.className = "tool";
    t.innerHTML = `<span class="spin"></span>${TOOL_LABEL[msg.name] || msg.name}…`;
    $("feed").appendChild(t);
    toolRows[msg.name] = t;
    setStatus(TOOL_LABEL[msg.name] + "…", "thinking");
    return;
  }
  const row = toolRows[msg.name];
  if (row) row.remove();
  const r = msg.result || {};
  if (msg.name === "search_knowledge") {
    state.pendingCites = r.citations || [];
  } else if (msg.name === "check_spares" && r.items) {
    const card = document.createElement("div");
    card.className = "action";
    card.innerHTML = `<h4>📦 Stock · ${esc(r.system)}</h4>` + (r.items.length
      ? r.items.map((i) => `<p><b>${esc(i.code)}</b> ${esc(i.name)}: <b>${esc(i.qty)}</b> · ${esc(i.location)}</p>`).join("")
      : "<p>No matching part found.</p>");
    $("feed").appendChild(card);
  } else if (msg.name === "propose_action" && r.pending_id) {
    const card = document.createElement("div");
    card.className = "action";
    card.id = "pa-" + r.pending_id;
    card.innerHTML = `<h4>🛠 Confirm?</h4><p>${esc(r.read_back)}</p>
      <div class="row"><button class="btn green small">Haan / Yes</button><button class="btn ghost small">Cancel</button></div>`;
    const [yes, no] = card.querySelectorAll("button");
    yes.onclick = () => sendText("Haan, bana do");
    no.onclick = () => sendText("Nahi, cancel karo");
    $("feed").appendChild(card);
  } else if (msg.name === "confirm_action" && r.ok && r.result) {
    const card = document.createElement("div");
    card.className = "action done";
    const link = r.result.url ? ` · <a href="${esc(r.result.url)}" target="_blank" rel="noopener">open in ${esc(r.system)}</a>` : "";
    card.innerHTML = `<h4>✅ ${esc(r.result.ref)} created</h4><p>Saved in ${esc(r.system)}${link}</p>`;
    document.querySelectorAll('[id^="pa-"]').forEach((e) => e.remove());
    $("feed").appendChild(card);
  } else if (msg.name === "capture_fix" && r.ok) {
    const card = document.createElement("div");
    card.className = "action done";
    card.innerHTML = `<h4>🧠 Fix saved (${esc(r.id)})</h4><p>A supervisor will review it before it is used.</p>`;
    $("feed").appendChild(card);
  }
  $("feed").lastElementChild?.scrollIntoView({ behavior: "smooth", block: "end" });
}

function showLatency(ms) {
  state.latencies.push(ms);
  const sorted = [...state.latencies].sort((a, b) => a - b);
  const p50 = sorted[Math.floor((sorted.length - 1) / 2)];
  $("lat").querySelector("span").textContent = `${(ms / 1000).toFixed(2)} s · p50 ${(p50 / 1000).toFixed(2)} s`;
}

// --- on-device speech detector (only for measuring latency honestly) ---------------
function onMicLevel(rms) {
  const now = performance.now();
  if (!state.inSpeech) state.noiseFloor = state.noiseFloor * 0.995 + rms * 0.005;
  const thr = Math.max(0.012, state.noiseFloor * 3);
  const db = 20 * Math.log10(Math.max(state.noiseFloor, 1e-6));
  state.noiseDb = Math.round(db);
  $("noise").textContent = `mic noise ${state.noiseDb} dBFS`;
  const bars = $("orb").querySelectorAll("i");
  if (!state.modelPlaying) bars.forEach((b, i) => (b.style.height = `${12 + Math.min(40, rms * 900 * (0.6 + (i % 3) * 0.3))}px`));
  if (rms > thr && !state.modelPlaying) {
    if (!state.inSpeech) state.speechStart = now;
    state.inSpeech = true;
    state.lastSpeechEnd = now;
    state.measuredSinceSpeech = false;
  } else if (state.inSpeech && now - state.lastSpeechEnd > 250) {
    state.inSpeech = false;   // lastSpeechEnd stays = last loud frame
  }
}

function onPlayback(e) {
  if (e.data.playing !== undefined) {
    state.modelPlaying = e.data.playing;
    if (e.data.playing) {
      setStatus("Saathi is speaking… (interrupt any time)", "speaking");
      if (state.lastSpeechEnd && !state.measuredSinceSpeech && performance.now() - state.speechStart > 300) {
        const ms = performance.now() - state.lastSpeechEnd;
        state.measuredSinceSpeech = true;
        if (ms > 50 && ms < 20000) {
          showLatency(ms);
          state.ws?.readyState === 1 && state.ws.send(JSON.stringify({ type: "latency", ms, noise_db: state.noiseDb }));
        }
      }
    } else {
      setStatus("Listening… just speak", "");
    }
  }
  if (e.data.level !== undefined && state.modelPlaying) {
    $("orb").querySelectorAll("i").forEach((b, i) => (b.style.height = `${12 + Math.min(40, e.data.level * 260 * (0.5 + (i % 3) * 0.35))}px`));
  }
}

// --- session -------------------------------------------------------------------
async function start() {
  for (const id of ["tech", "machine", "lang"]) localStorage.setItem("saathi." + id, $(id).value);
  $("setup").classList.add("hidden");
  $("live").classList.remove("hidden");
  setStatus("Starting microphone…", "connecting");
  try {
    state.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  } catch (e) {
    $("feed").innerHTML = `<div class="err">Microphone not available (${e.name}). You can still type below.</div>`;
  }
  state.playCtx = new AudioContext({ sampleRate: 24000 });
  await state.playCtx.audioWorklet.addModule("/static/js/playback-worklet.js");
  state.playback = new AudioWorkletNode(state.playCtx, "playback");
  state.playback.connect(state.playCtx.destination);
  state.playback.port.onmessage = onPlayback;

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/live`);
  ws.binaryType = "arraybuffer";
  state.ws = ws;
  ws.onopen = () => ws.send(JSON.stringify({ type: "start", technician: $("tech").value || "Technician",
    machine: $("machine").value, language: $("lang").value, label: $("mlabel").value }));
  ws.onmessage = (ev) => (typeof ev.data === "string" ? onServer(JSON.parse(ev.data)) : state.playback.port.postMessage(ev.data, [ev.data]));
  ws.onclose = () => { setStatus("Disconnected. Tap End and start again.", "connecting"); stopMic(); };

  if (state.stream) {
    state.micCtx = new AudioContext();
    await state.micCtx.audioWorklet.addModule("/static/js/capture-worklet.js");
    const src = state.micCtx.createMediaStreamSource(state.stream);
    state.capture = new AudioWorkletNode(state.micCtx, "capture");
    state.capture.port.onmessage = (e) => {
      if (e.data.rms !== undefined) onMicLevel(e.data.rms);
      else if (e.data.pcm && ws.readyState === 1) ws.send(e.data.pcm);
    };
    src.connect(state.capture);
  }
}

function onServer(msg) {
  switch (msg.type) {
    case "ready": {
      const p = $("cmms"), up = msg.cmms.ok !== false;
      p.className = "pill " + (!up ? "bad" : msg.cmms.real ? "live" : "demo");
      p.querySelector("span:last-child").textContent = !up ? `${msg.cmms.name} offline` : msg.cmms.real ? `${msg.cmms.name} live` : "DEMO DATA";
      setStatus("Listening… just speak", "");
      break;
    }
    case "transcript":
      if (msg.role === "user") {
        state.currentModelBubble = null;
        if (!state.currentUserBubble) state.currentUserBubble = bubble("user", "");
        state.currentUserBubble.textContent += msg.text;
      } else {
        state.currentUserBubble = null;
        if (!state.currentModelBubble) {
          state.currentModelBubble = bubble("model", "");
          state.currentModelBubble.appendChild(document.createElement("span"));
        }
        state.currentModelBubble.firstChild.textContent += msg.text;
      }
      break;
    case "interrupted":
      state.playback.port.postMessage("flush");
      if (state.currentModelBubble) state.currentModelBubble.firstChild.textContent += " …";
      break;
    case "turn_complete":
      if (state.currentModelBubble && state.pendingCites) addChips(state.currentModelBubble, state.pendingCites);
      state.pendingCites = null;
      state.currentModelBubble = null;
      state.currentUserBubble = null;
      $("turns").textContent = msg.metrics?.cost_inr_est != null ? `session ≈ ₹${msg.metrics.cost_inr_est} (est.)` : "";
      break;
    case "tool":
      onTool(msg);
      break;
    case "safety": {
      const s = document.createElement("div");
      s.className = "safety";
      s.textContent = "⚠ " + msg.message;
      $("feed").appendChild(s);
      break;
    }
    case "error": {
      const e = document.createElement("div");
      e.className = "err";
      e.textContent = msg.message;
      $("feed").appendChild(e);
      break;
    }
  }
}

function sendText(text) {
  if (!text || state.ws?.readyState !== 1) return;
  bubble("user", text);
  state.ws.send(JSON.stringify({ type: "text", text }));
}

function stopMic() {
  state.stream?.getTracks().forEach((t) => t.stop());
  state.micCtx?.close();
  state.micCtx = null;
}

$("start").onclick = start;
$("send").onclick = () => { sendText($("typed").value.trim()); $("typed").value = ""; };
$("typed").addEventListener("keydown", (e) => e.key === "Enter" && $("send").click());
$("end").onclick = () => {
  try { state.ws?.send(JSON.stringify({ type: "stop" })); } catch {}
  state.ws?.close();
  stopMic();
  state.playCtx?.close();
  location.reload();
};

fetch("/api/health").then((r) => r.json()).then((h) => {
  const p = $("cmms");
  p.className = "pill " + (h.cmms.ok ? (h.cmms.real ? "live" : "demo") : "bad");
  p.querySelector("span:last-child").textContent = h.cmms.ok ? (h.cmms.real ? `${h.cmms.system} live` : "DEMO DATA") : `${h.cmms.system} offline`;
}).catch(() => {});
