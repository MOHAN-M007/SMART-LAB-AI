const API = "";  // same-origin
const POLL_MS = 2500;

let selectedMachine = null;
let knownMachineIds = [];
const eventLog = [];
const MAX_LOG = 60;

function fmtTime(ts) {
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour12: false });
}

function logEvent(tag, text, ts) {
  eventLog.push({ tag, text, ts: ts || Date.now() / 1000 });
  if (eventLog.length > MAX_LOG) eventLog.shift();
  renderEventLog();
}

function renderEventLog() {
  const el = document.getElementById("event-log");
  el.innerHTML = eventLog
    .slice()
    .reverse()
    .map(
      (e) => `
      <div class="event-row">
        <span class="event-ts">${fmtTime(e.ts)}</span>
        <span class="event-tag ${e.tag}">${e.tag}</span>
        <span class="event-text">${e.text}</span>
      </div>`
    )
    .join("");
}

async function getJSON(path, opts) {
  const res = await fetch(API + path, opts);
  if (!res.ok) throw new Error(path + " -> " + res.status);
  return res.json();
}

function setPulse(ok) {
  const label = document.getElementById("pulse-label");
  label.textContent = ok ? "live" : "reconnecting…";
}

// ---------- fleet panel ----------
function statusForMachine(decisions, machineId) {
  const d = decisions.find((x) => x.machine_id === machineId);
  if (!d) return "ok";
  if (d.level === "alert") return "alert";
  if (d.level === "warning") return "warn";
  return "ok";
}

function renderFleet(latestTelemetry, decisions) {
  const list = document.getElementById("fleet-list");
  const byMachine = {};
  latestTelemetry.forEach((s) => (byMachine[s.machine_id] = s));

  knownMachineIds = Object.keys(byMachine);
  if (!selectedMachine && knownMachineIds.length) {
    selectedMachine = knownMachineIds.includes("LAB-PC-00 (host)")
      ? "LAB-PC-00 (host)"
      : knownMachineIds[0];
  }

  document.getElementById("fleet-count").textContent = `${knownMachineIds.length} machines`;

  list.innerHTML = knownMachineIds
    .map((mid) => {
      const s = byMachine[mid];
      const status = statusForMachine(decisions, mid);
      const active = mid === selectedMachine ? "active" : "";
      return `
      <div class="fleet-item ${active}" data-machine="${mid}">
        <span class="fleet-status-dot ${status}"></span>
        <span class="fleet-name">${mid}</span>
        <span class="fleet-cpu">${s ? s.cpu_pct.toFixed(0) + "% cpu" : "—"}</span>
      </div>`;
    })
    .join("");

  list.querySelectorAll(".fleet-item").forEach((el) => {
    el.addEventListener("click", () => {
      selectedMachine = el.getAttribute("data-machine");
      document.getElementById("chart-machine-label").textContent = selectedMachine;
      loadTelemetryHistory();
      renderFleet(latestTelemetry, decisions);
    });
  });
}

// ---------- telemetry chart (hand-rolled SVG line chart) ----------
function renderChart(rows) {
  const svg = document.getElementById("telemetry-chart");
  const W = 560, H = 200, PAD = 8;
  if (!rows.length) {
    svg.innerHTML = "";
    return;
  }
  const n = rows.length;
  const xStep = (W - PAD * 2) / Math.max(1, n - 1);

  function pathFor(key, color) {
    const pts = rows.map((r, i) => {
      const x = PAD + i * xStep;
      const y = PAD + (1 - r[key] / 100) * (H - PAD * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    return `<polyline points="${pts.join(" ")}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" opacity="0.95"/>`;
  }

  const gridLines = [0, 25, 50, 75, 100]
    .map((v) => {
      const y = PAD + (1 - v / 100) * (H - PAD * 2);
      return `<line x1="${PAD}" y1="${y}" x2="${W - PAD}" y2="${y}" stroke="#1a2c4a" stroke-width="1"/>`;
    })
    .join("");

  svg.innerHTML =
    gridLines +
    pathFor("disk_pct", "#7c9cf0") +
    pathFor("mem_pct", "#f0a93a") +
    pathFor("cpu_pct", "#00d9c0");
}

async function loadTelemetryHistory() {
  if (!selectedMachine) return;
  try {
    const rows = await getJSON(
      `/api/history/telemetry?machine_id=${encodeURIComponent(selectedMachine)}&limit=40`
    );
    renderChart(rows);
  } catch (e) {
    console.error(e);
  }
}

// ---------- agent cards ----------
function renderSecurity(events, latestEvents) {
  document.getElementById("s-events").textContent = events.length;
  const list = document.getElementById("security-mini-list");
  if (!latestEvents.length) {
    list.innerHTML = `<div class="mini-empty">No anomalies flagged yet</div>`;
    return;
  }
  list.innerHTML = latestEvents
    .slice(0, 6)
    .map(
      (e) => `
      <div class="mini-row sev-${e.severity}">
        <span class="mono">${e.machine_id}</span>
        <span>${e.detail}</span>
      </div>`
    )
    .join("");
}

function renderPredictive(latestPredictions) {
  const atRisk = latestPredictions.filter((p) => p.label !== "healthy");
  document.getElementById("p-atrisk").textContent = atRisk.length;
  const list = document.getElementById("predictive-mini-list");
  if (!latestPredictions.length) {
    list.innerHTML = `<div class="mini-empty">Awaiting first inference cycle</div>`;
    return;
  }
  list.innerHTML = latestPredictions
    .slice(0, 6)
    .map((p) => {
      const feats = JSON.parse(p.top_features || "[]").join(", ");
      return `
      <div class="mini-row label-${p.label}">
        <span class="mono">${p.machine_id}</span>
        <span>${p.label.replace("_", " ")} · risk ${(p.failure_risk * 100).toFixed(0)}% (${feats})</span>
      </div>`;
    })
    .join("");
}

function renderSoftware(data) {
  const rateEl = document.getElementById("sw-rate");
  rateEl.textContent = data.stats.success_rate != null ? data.stats.success_rate.toFixed(0) + "%" : "—";
  const list = document.getElementById("deploy-mini-list");
  if (!data.recent.length) {
    list.innerHTML = `<div class="mini-empty">No deployments queued yet</div>`;
    return;
  }
  list.innerHTML = data.recent
    .slice(0, 6)
    .map(
      (d) => `
      <div class="mini-row status-${d.status}">
        <span class="mono">${d.machine_id}</span>
        <span>${d.package} — ${d.status}</span>
      </div>`
    )
    .join("");
}

function renderRecovery(data) {
  const rateEl = document.getElementById("r-rate");
  rateEl.textContent = data.stats.success_rate != null ? data.stats.success_rate.toFixed(0) + "%" : "—";
  const list = document.getElementById("recovery-mini-list");
  if (!data.recent.length) {
    list.innerHTML = `<div class="mini-empty">No recovery actions triggered yet</div>`;
    return;
  }
  list.innerHTML = data.recent
    .slice(0, 6)
    .map(
      (r) => `
      <div class="mini-row result-${r.result}">
        <span class="mono">${r.machine_id}</span>
        <span>${r.action} — ${r.result}</span>
      </div>`
    )
    .join("");
}

// ---------- decisions ----------
function renderDecisions(decisions) {
  const counts = { monitoring: 0, warning: 0, alert: 0 };
  decisions.forEach((d) => (counts[d.level] = (counts[d.level] || 0) + 1));
  document.getElementById("tier-monitoring-count").textContent = counts.monitoring;
  document.getElementById("tier-warning-count").textContent = counts.warning;
  document.getElementById("tier-alert-count").textContent = counts.alert;

  const list = document.getElementById("decision-list");
  const sorted = decisions.slice().sort((a, b) => b.score - a.score);
  list.innerHTML = sorted
    .map(
      (d) => `
      <div class="decision-row level-${d.level}">
        <div class="d-top"><span>${d.machine_id}</span><span>${d.level} · ${d.score.toFixed(2)}</span></div>
        <div class="d-reason">${d.reason}</div>
      </div>`
    )
    .join("");
}

// ---------- spike control ----------
function populateSpikeSelect(machineIds) {
  const sel = document.getElementById("spike-machine");
  if (sel.options.length) return;
  const sims = machineIds.filter((m) => m !== "LAB-PC-00 (host)");
  sel.innerHTML = sims.map((m) => `<option value="${m}">${m}</option>`).join("");
}

document.getElementById("spike-btn").addEventListener("click", async () => {
  const sel = document.getElementById("spike-machine");
  const machineId = sel.value;
  if (!machineId) return;
  try {
    await getJSON("/api/simulate/spike", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ machine_id: machineId, duration_seconds: 18 }),
    });
    logEvent("monitoring", `Load spike injected on ${machineId} for 18s`);
  } catch (e) {
    console.error(e);
  }
});

document.getElementById("deploy-btn").addEventListener("click", async () => {
  const input = document.getElementById("deploy-package");
  const pkg = input.value.trim() || "unnamed-package";
  try {
    const res = await getJSON("/api/deployments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ package: pkg }),
    });
    logEvent("software", `Queued "${pkg}" across ${res.count} machines`);
    input.value = "";
    await refreshSoftware();
  } catch (e) {
    console.error(e);
  }
});

// ---------- polling ----------
async function refreshSoftware() {
  const data = await getJSON("/api/deployments");
  renderSoftware(data);
}

let lastSeenDecisionIds = new Set();
let lastSeenSecurityIds = new Set();
let lastSeenRecoveryIds = new Set();

async function pollOnce() {
  try {
    const state = await getJSON("/api/state");
    setPulse(true);
    document.getElementById("cycle-count").textContent = state.cycle;

    const summary = await getJSON("/api/stats/summary");
    document.getElementById("m-samples").textContent = summary.monitoring_samples;

    renderFleet(state.telemetry, state.decisions);
    const neighbors = document.getElementById("network-devices");
    const labels = state.neighbors?.map(peer => peer.address + " via " + peer.interface);
    neighbors.replaceChildren(...(labels?.length ? labels : [
      labels ? "No recent devices observed" : "Network discovery unavailable"
    ]).map(label => {
      const item = document.createElement("li");
      item.textContent = label;
      return item;
    }));
    populateSpikeSelect(knownMachineIds);

    if (!document.getElementById("chart-machine-label").textContent) {
      document.getElementById("chart-machine-label").textContent = selectedMachine || "";
    }
    await loadTelemetryHistory();

    const [secEvents, predsLatest, decisionsLatest, deployData, recoveryData] = await Promise.all([
      getJSON("/api/security/events?limit=200"),
      getJSON("/api/predictions/latest"),
      getJSON("/api/decisions/latest"),
      getJSON("/api/deployments"),
      getJSON("/api/recovery/actions"),
    ]);

    renderSecurity(secEvents, secEvents.slice(0, 8));
    renderPredictive(predsLatest);
    renderSoftware(deployData);
    renderRecovery(recoveryData);
    renderDecisions(decisionsLatest);

    // log deltas as human-readable events
    secEvents.slice(0, 5).forEach((e) => {
      if (!lastSeenSecurityIds.has(e.id)) {
        lastSeenSecurityIds.add(e.id);
        logEvent("security", `${e.machine_id}: ${e.detail}`, e.ts);
      }
    });
    recoveryData.recent.slice(0, 5).forEach((r) => {
      if (!lastSeenRecoveryIds.has(r.id)) {
        lastSeenRecoveryIds.add(r.id);
        logEvent("recovery", `${r.machine_id}: ${r.action} — ${r.result}`, r.ts);
      }
    });
    decisionsLatest.forEach((d) => {
      const key = d.machine_id + ":" + d.level + ":" + d.id;
      if (d.level === "alert" && !lastSeenDecisionIds.has(key)) {
        lastSeenDecisionIds.add(key);
        logEvent("predictive", `${d.machine_id} escalated to ALERT — ${d.reason}`, d.ts);
      }
    });
  } catch (e) {
    setPulse(false);
    console.error(e);
  }
}

pollOnce();
setInterval(pollOnce, POLL_MS);
