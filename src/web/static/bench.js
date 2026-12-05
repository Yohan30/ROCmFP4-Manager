/* Page Bench : mesures de latence/débit et test d'agents concurrents.

   Les mesures tournent côté serveur (POST /api/bench/...), l'avancement arrive
   ensuite en SSE (EventSource ne sait pas faire de POST : on démarre puis on
   s'abonne au flux de la tâche). */

const BENCH_INSTANCE = window.BENCH_INSTANCE || "";
let quickRows = [];
let agentRows = [];
let quickSource = null;
let agentSource = null;
let quickJob = null;
let agentJob = null;

const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

const fmtTps = (value) => (value ? `${value.toFixed(1)} t/s` : "—");
const fmtSec = (value) => (value ? `${value.toFixed(2)} s` : "—");
const fmtCtx = (value) => (value ? `${value.toLocaleString("fr-FR")} tk` : "—");
const fmtK = (tokens) => (tokens >= 1024 ? `${Math.round(tokens / 1024)} k` : `${tokens}`);

/* --- mesures rapides --------------------------------------------------- */

const selectedSizes = () => {
  const sizes = [...document.querySelectorAll("#quick-sizes .chip-active")]
    .map((chip) => Number(chip.dataset.size));
  const custom = Number(document.getElementById("quick-custom").value);
  if (custom) sizes.push(custom);
  return [...new Set(sizes)].sort((a, b) => a - b);
};

const renderQuick = () => {
  const body = document.querySelector("#quick-table tbody");
  if (!quickRows.length) {
    body.innerHTML = '<tr><td colspan="7" class="muted">Aucune mesure.</td></tr>';
  } else {
    body.innerHTML = quickRows.map((row) => `
      <tr>
        <td>${fmtK(row.size)}</td>
        <td>${row.run}</td>
        <td class="right">${row.prompt_tokens.toLocaleString("fr-FR")}</td>
        <td class="right">${fmtSec(row.ttft)}</td>
        <td class="right">${fmtTps(row.prefill_tps)}</td>
        <td class="right strong">${fmtTps(row.decode_tps)}</td>
        <td class="right muted">${fmtSec(row.elapsed)}</td>
      </tr>`).join("");
  }
  renderQuickChart();
  renderQuickSummary();
};

/* Barres comparatives : une par taille de prompt (moyenne des passes). */
const renderQuickChart = () => {
  const chart = document.getElementById("quick-chart");
  const bySize = new Map();
  quickRows.forEach((row) => {
    const entry = bySize.get(row.size) || { decode: [], prefill: [] };
    entry.decode.push(row.decode_tps);
    entry.prefill.push(row.prefill_tps);
    bySize.set(row.size, entry);
  });
  if (!bySize.size) { chart.innerHTML = ""; return; }
  const average = (values) => values.reduce((a, b) => a + b, 0) / values.length;
  const max = Math.max(...[...bySize.values()].map((e) => average(e.decode)), 1);
  chart.innerHTML = [...bySize.entries()].sort((a, b) => a[0] - b[0]).map(([size, entry]) => {
    const decode = average(entry.decode);
    const prefill = average(entry.prefill);
    const width = Math.max(2, (decode / max) * 100);
    return `<div class="chart-row">
      <span class="chart-label">${fmtK(size)}</span>
      <div class="bar"><div class="bar-fill" style="width:${width}%"></div></div>
      <span class="chart-value">${fmtTps(decode)}</span>
      <span class="muted small">préremplissage ${fmtTps(prefill)}</span>
    </div>`;
  }).join("");
};

const median = (values) => {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};

const renderQuickSummary = () => {
  const element = document.getElementById("quick-summary");
  if (!quickRows.length) { element.textContent = ""; return; }
  const decode = median(quickRows.map((r) => r.decode_tps));
  const ttft = median(quickRows.map((r) => r.ttft));
  const prefill = median(quickRows.map((r) => r.prefill_tps));
  element.textContent =
    `médiane : ${fmtTps(decode)} en décodage · ${fmtTps(prefill)} en préremplissage · TTFT ${fmtSec(ttft)}`;
};

document.querySelectorAll("#quick-sizes .chip-toggle").forEach((chip) => {
  chip.addEventListener("click", () => chip.classList.toggle("chip-active"));
});

const stopQuick = async () => {
  if (quickJob) {
    try { await api(`/api/bench/${quickJob}/stop`, { method: "POST" }); } catch (_) {}
  }
};

document.getElementById("quick-run").addEventListener("click", async () => {
  const sizes = selectedSizes();
  if (!sizes.length) { setStatus("Choisis au moins une taille de prompt"); return; }
  quickRows = [];
  renderQuick();
  document.getElementById("quick-run").disabled = true;
  document.getElementById("quick-stop").disabled = false;
  document.getElementById("quick-status").textContent = "démarrage…";
  try {
    const result = await api("/api/bench/quick", {
      method: "POST",
      body: JSON.stringify({
        instance: BENCH_INSTANCE,
        sizes,
        max_tokens: Number(document.getElementById("quick-tokens").value),
        runs: Number(document.getElementById("quick-runs").value),
        nothink: document.getElementById("quick-nothink").checked,
      }),
    });
    quickJob = result.job;
    follow(quickJob, "quick", {
      run: (data) => { quickRows.push(data); renderQuick(); },
      notice: (data) => { document.getElementById("quick-status").textContent = data; },
      error: (data) => {
        document.getElementById("quick-status").textContent = "erreur";
        setStatus(`Bench : ${data}`);
      },
      done: () => finishQuick(),
    });
  } catch (error) {
    document.getElementById("quick-status").textContent = "";
    document.getElementById("quick-run").disabled = false;
    document.getElementById("quick-stop").disabled = true;
    setStatus(`Bench : ${error.message}`);
  }
});

document.getElementById("quick-stop").addEventListener("click", stopQuick);

const finishQuick = () => {
  document.getElementById("quick-run").disabled = false;
  document.getElementById("quick-stop").disabled = true;
  document.getElementById("quick-status").textContent =
    quickRows.length ? `${quickRows.length} mesure(s)` : "";
  if (quickSource) { quickSource.close(); quickSource = null; }
};

/* --- agents concurrents ------------------------------------------------ */

const renderAgents = () => {
  const body = document.querySelector("#agents-table tbody");
  if (!agentRows.length) {
    body.innerHTML = '<tr><td colspan="8" class="muted">Aucun test lancé.</td></tr>';
    return;
  }
  body.innerHTML = agentRows.map((row) => `
    <tr>
      <td>${row.agent}</td>
      <td class="right">${row.turns_done}</td>
      <td class="right">${fmtSec(row.ttft)}</td>
      <td class="right">${fmtSec(row.elapsed)}</td>
      <td class="right strong">${fmtTps(row.tps)}</td>
      <td class="right">${row.tokens.toLocaleString("fr-FR")}</td>
      <td class="right">${fmtCtx(row.ctx_est)}</td>
      <td>${row.error ? `<span class="error small">${esc(row.error)}</span>`
        : (row.found ? "✅ trouvée" : "❌ pas trouvée")}</td>
    </tr>`).join("");
};

const agentCtx = {};

const updateAgentBar = (data) => {
  const target = Number(document.getElementById("agents-ctx").value) || 1;
  const container = document.getElementById("agent-bars");
  let row = document.getElementById(`agent-${data.agent}`);
  if (!row) {
    row = document.createElement("div");
    row.id = `agent-${data.agent}`;
    row.className = "agent-row";
    row.innerHTML = `<span class="agent-name">Agent ${data.agent}</span>
      <div class="bar"><div class="bar-fill" style="width:0%"></div></div>
      <span class="agent-value muted"></span>`;
    container.appendChild(row);
  }
  if (data.ctx) agentCtx[data.agent] = data.ctx;
  const ctx = agentCtx[data.agent] || 0;
  const percent = Math.min(100, Math.round((ctx / target) * 100));
  row.querySelector(".bar-fill").style.width = `${percent}%`;
  row.querySelector(".agent-value").textContent =
    `${fmtCtx(ctx)} / ${fmtK(target)} · ${data.tokens || 0} tk · ${data.state}`;
};

document.getElementById("agents-run").addEventListener("click", async () => {
  agentRows = [];
  Object.keys(agentCtx).forEach((key) => delete agentCtx[key]);
  document.getElementById("agent-bars").innerHTML = "";
  renderAgents();
  document.getElementById("agents-summary").textContent = "";
  document.getElementById("agents-run").disabled = true;
  document.getElementById("agents-stop").disabled = false;
  document.getElementById("agents-status").textContent = "démarrage…";
  try {
    const result = await api("/api/bench/agents", {
      method: "POST",
      body: JSON.stringify({
        instance: BENCH_INSTANCE,
        agents: Number(document.getElementById("agents-count").value),
        ctx: Number(document.getElementById("agents-ctx").value),
        max_tokens: Number(document.getElementById("agents-tokens").value),
        turns: Number(document.getElementById("agents-turns").value),
        nothink: document.getElementById("agents-nothink").checked,
        prompt: document.getElementById("agents-prompt").value,
      }),
    });
    agentJob = result.job;
    follow(agentJob, "agents", {
      agent: updateAgentBar,
      agent_done: (data) => { agentRows.push(data); renderAgents(); },
      kv: (data) => { if (data) document.getElementById("agents-status").textContent = data; },
      summary: (data) => showAgentSummary(data),
      notice: (data) => setStatus(data),
      error: (data) => {
        document.getElementById("agents-status").textContent = "erreur";
        setStatus(`Agents : ${data}`);
      },
      done: () => finishAgents(),
    });
  } catch (error) {
    document.getElementById("agents-status").textContent = "";
    document.getElementById("agents-run").disabled = false;
    document.getElementById("agents-stop").disabled = true;
    setStatus(`Agents : ${error.message}`);
  }
});

const showAgentSummary = (data) => {
  document.getElementById("agents-summary").textContent =
    `${data.found}/${data.agents} agent(s) ont trouvé l'erreur · ` +
    `contexte max ${fmtCtx(data.ctx_max_est)} / ${fmtCtx(data.ctx_target)} · ` +
    `${data.wall_s} s · ${fmtTps(data.aggregate_tps)} agrégés` +
    (data.ctx_server ? ` · serveur ${fmtCtx(data.ctx_server)}` : "");
  document.getElementById("agents-status").textContent = data.kv || "";
};

document.getElementById("agents-stop").addEventListener("click", async () => {
  if (agentJob) {
    try { await api(`/api/bench/${agentJob}/stop`, { method: "POST" }); } catch (_) {}
  }
});

const finishAgents = () => {
  document.getElementById("agents-run").disabled = false;
  document.getElementById("agents-stop").disabled = true;
  if (agentSource) { agentSource.close(); agentSource = null; }
};

/* --- abonnement au flux d'une tâche ------------------------------------ */

const follow = (jobId, kind, handlers) => {
  const existing = kind === "quick" ? quickSource : agentSource;
  if (existing) existing.close();
  const source = new EventSource(`/api/bench/${jobId}/stream`);
  if (kind === "quick") quickSource = source; else agentSource = source;
  Object.entries(handlers).forEach(([event, handler]) => {
    source.addEventListener(event, (message) => {
      let data = null;
      try { data = JSON.parse(message.data); } catch (_) { data = message.data; }
      handler(data);
    });
  });
  source.addEventListener("error", () => {
    /* le serveur ferme le flux à la fin : on laisse close() au handler done */
  });
};

/* --- export CSV -------------------------------------------------------- */

const download = (name, rows) => {
  const csv = rows.map((row) => row.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(";")).join("\n");
  const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
};

document.getElementById("quick-export").addEventListener("click", () => {
  if (!quickRows.length) { setStatus("Aucune mesure à exporter"); return; }
  download("bench-latence.csv", [
    ["taille_prompt", "passe", "jetons_prompt", "ttft_s", "prefill_tps", "decode_tps", "duree_s"],
    ...quickRows.map((r) => [r.size, r.run, r.prompt_tokens, r.ttft, r.prefill_tps, r.decode_tps, r.elapsed]),
  ]);
});

document.getElementById("agents-export").addEventListener("click", () => {
  if (!agentRows.length) { setStatus("Aucun test à exporter"); return; }
  download("bench-agents.csv", [
    ["agent", "tours", "ttft_s", "duree_s", "decode_tps", "jetons", "contexte", "erreur_trouvee", "erreur"],
    ...agentRows.map((r) => [r.agent, r.turns_done, r.ttft, r.elapsed, r.tps,
      r.tokens, r.ctx_est, r.found ? "oui" : "non", r.error]),
  ]);
});
