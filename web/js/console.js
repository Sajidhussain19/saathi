// Supervisor console: live event stream (SSE) -> activity feed, sources, work orders, KPIs.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const t = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const latencies = [];
let ordersEmpty = true, capsEmpty = true;

function feed(ts, html, flash = true) {
  document.getElementById("feed-empty")?.remove();
  const row = document.createElement("div");
  row.className = "ev" + (flash ? " flash" : "");
  row.innerHTML = `<div class="time">${t(ts)}</div><div>${html}</div>`;
  $("feed").prepend(row);
}

function drawChart() {
  const c = $("chart"), g = c.getContext("2d");
  const w = c.width, h = c.height, pad = 22;
  g.clearRect(0, 0, w, h);
  const data = latencies.slice(-30);
  if (!data.length) return;
  const max = Math.max(2000, ...data) * 1.1;
  g.strokeStyle = "#26315c"; g.fillStyle = "#6e79a8"; g.font = "11px Inter";
  for (const v of [500, 1000, 1500, 2000]) {
    if (v > max) continue;
    const y = h - pad - (v / max) * (h - 2 * pad);
    g.beginPath(); g.moveTo(pad + 18, y); g.lineTo(w, y); g.stroke();
    g.fillText((v / 1000).toFixed(1), 0, y + 4);
  }
  const bw = (w - pad - 24) / 30;
  data.forEach((v, i) => {
    const x = pad + 22 + i * bw, bh = (v / max) * (h - 2 * pad);
    const grad = g.createLinearGradient(0, h - pad - bh, 0, h - pad);
    grad.addColorStop(0, v > 1500 ? "#ff7a9a" : "#b388ff"); grad.addColorStop(1, "#6aa1ff");
    g.fillStyle = grad;
    g.fillRect(x, h - pad - bh, bw - 4, bh);
  });
}

async function refreshKpis() {
  try {
    const m = await (await fetch("/api/metrics")).json();
    $("k-sessions").textContent = m.sessions;
    $("k-turns").textContent = `${m.turns} turns`;
    $("k-p50").textContent = m.e2e_p50_ms != null ? (m.e2e_p50_ms / 1000).toFixed(2) + " s" : "–";
    $("k-p95").textContent = m.e2e_p95_ms != null ? (m.e2e_p95_ms / 1000).toFixed(2) + " s" : "–";
    $("k-res").textContent = m.resolved;
    $("k-esc").textContent = m.escalated;
    $("k-cost").textContent = m.cost_per_resolved_inr_est != null ? "₹" + m.cost_per_resolved_inr_est : "–";
  } catch {}
}

function onEvent(e) {
  switch (e.kind) {
    case "session_start":
      feed(e.ts, `<span class="k">🎙 ${esc(e.technician)}</span>started at <b>${esc(e.machine)}</b> · ${esc(e.language)}`);
      setCmms(e.cmms, e.cmms_real, e.cmms_ok !== false);
      break;
    case "turn":
      feed(e.ts, `<span class="k">🗣</span>${esc(e.user)}<br><span style="color:#9aa5d1">Saathi: ${esc(e.saathi)}</span>`, false);
      break;
    case "answer": {
      const cites = (e.citations || []).map((c) => `<span class="chip">${esc(c.cite)}</span>`).join(" ");
      const tag = e.supported === true ? '<span class="tag g">GROUNDED</span>' : e.supported === false
        ? '<span class="tag a">NOT IN SOURCES</span>' : '<span class="tag p">EXTRACTIVE</span>';
      feed(e.ts, `<span class="k">🔎 Answered</span>${tag}<br>${esc(e.question)}<div class="chips">${cites}</div>`);
      $("answer").innerHTML = `<p style="margin:0 0 8px"><b>${esc(e.question)}</b> ${tag}</p>` +
        (e.steps || []).map((s, i) => `<p style="margin:4px 0;color:#c9d1f5">${i + 1}. ${esc(s.text)} <span class="chip">${esc((e.citations || []).find((c) => c.n === s.source)?.cite || "src " + s.source)}</span></p>`).join("") +
        `<div class="chips" style="margin-top:8px">${cites}</div>`;
      break;
    }
    case "spares":
      feed(e.ts, `<span class="k">📦 Stock check</span>"${esc(e.query)}" in ${esc(e.system)}: ` +
        (e.items || []).map((i) => `${esc(i.code)} = <b>${esc(i.qty)}</b>`).join(", "));
      break;
    case "pending":
      feed(e.ts, `<span class="k">🛠 Proposed</span>${esc(e.action)} · ${esc(e.machine)} · ${esc(e.title)} <span class="tag a">AWAITING "YES"</span>`);
      break;
    case "action_done": {
      const link = e.result?.url ? ` · <a href="${esc(e.result.url)}" target="_blank" rel="noopener">open in ${esc(e.system)}</a>` : "";
      const real = e.real ? '<span class="tag g">REAL SYSTEM</span>' : '<span class="tag a">DEMO</span>';
      feed(e.ts, `<span class="k">✅ ${esc(e.result?.ref)}</span>${esc(e.title)} ${real}<br><span style="color:#9aa5d1">confirmed by voice: "${esc(e.confirmed_by)}"</span>${link}`);
      if (ordersEmpty) { $("orders").innerHTML = ""; ordersEmpty = false; }
      $("orders").insertAdjacentHTML("afterbegin",
        `<div class="cap"><div><b>${esc(e.result?.ref)}</b> · ${esc(e.machine)} · ${esc(e.title)}</div><div>${real}</div></div>`);
      refreshKpis();
      break;
    }
    case "safety":
      feed(e.ts, `<span class="k">⚠ Safety rule</span><span class="tag r">${esc((e.rules || []).join(", "))}</span> at ${esc(e.machine)}<br>${esc(e.question)}`);
      refreshKpis();
      break;
    case "escalation":
      feed(e.ts, `<span class="k">📣 Escalation</span>${esc(e.machine)}: ${esc(e.reason)}`);
      refreshKpis();
      break;
    case "knowledge_captured":
      feed(e.ts, `<span class="k">🧠 Fix captured</span>${esc(e.machine)}: ${esc(e.fix)}`);
      addCap(e);
      break;
    case "knowledge_approved":
      document.querySelector(`[data-cap="${CSS.escape(e.id)}"] button`)?.replaceWith(Object.assign(document.createElement("span"), { className: "tag g", textContent: "APPROVED" }));
      break;
    case "latency":
      latencies.push(e.ms);
      drawChart();
      refreshKpis();
      break;
    case "interrupted":
      feed(e.ts, `<span class="k">✋ Interrupted</span>technician barged in`, false);
      break;
    case "system_error":
      feed(e.ts, `<span class="k">⛔ System</span><span class="tag r">${esc(e.tool || "")}</span> ${esc(e.error)}`);
      break;
    case "session_end":
      feed(e.ts, `<span class="k">⏹ Session ended</span>${e.turns} turns · ≈ ₹${e.cost_inr_est} (est.)`, false);
      refreshKpis();
      break;
  }
}

function addCap(e) {
  if (capsEmpty) { $("caps").innerHTML = ""; capsEmpty = false; }
  const approved = e.status === "approved";
  $("caps").insertAdjacentHTML("afterbegin", `<div class="cap" data-cap="${esc(e.id)}"><div><b>${esc(e.machine)}</b> · ${esc(e.symptom)} → ${esc(e.fix)}<br><span style="color:#6e79a8">${esc(e.technician)} · ${esc(e.date)}</span></div>${approved ? '<span class="tag g">APPROVED</span>' : `<button class="btn green small">Approve</button>`}</div>`);
  const btn = document.querySelector(`[data-cap="${CSS.escape(e.id)}"] button`);
  if (btn) btn.onclick = async () => {
    const store = { get: () => { try { return localStorage.getItem("saathi.consoleToken") || ""; } catch { return ""; } },
                    set: (v) => { try { v ? localStorage.setItem("saathi.consoleToken", v) : localStorage.removeItem("saathi.consoleToken"); } catch {} } };
    const send = (token) => fetch(`/api/knowledge/${encodeURIComponent(e.id)}/approve`,
      { method: "POST", headers: token ? { "X-Console-Token": token } : {} });
    let token = store.get();
    let r = await send(token);
    if (r.status === 401) {                       // ask once, then retry with what the supervisor typed
      token = (prompt(token ? "Wrong console token. Enter the console token:" : "Supervisor console token:") || "").trim();
      if (!token) return;
      r = await send(token);
      if (r.status === 401) { store.set(""); alert("Wrong console token — not approved."); return; }
    }
    if (r.ok) store.set(token);
    else if (r.status !== 401) alert(`Approve failed (${r.status}).`);
  };
}

function setCmms(name, real, ok = true) {
  const p = $("cmms");
  p.className = "pill " + (!ok ? "bad" : real ? "live" : "demo");
  p.querySelector("span:last-child").textContent = !ok ? `${name} offline` : real ? `${name} live` : "DEMO DATA";
}

const es = new EventSource("/api/events");
es.onopen = () => { $("conn").className = "pill live"; $("conn").querySelector("span:last-child").textContent = "live"; };
es.onerror = () => { $("conn").className = "pill bad"; $("conn").querySelector("span:last-child").textContent = "reconnecting"; };
es.onmessage = (m) => onEvent(JSON.parse(m.data));

fetch("/api/health").then((r) => r.json()).then((h) => setCmms(h.cmms.system, h.cmms.real, h.cmms.ok)).catch(() => {});
fetch("/api/knowledge").then((r) => r.json()).then((list) => list.forEach(addCap)).catch(() => {});
refreshKpis();
setInterval(refreshKpis, 10000);
