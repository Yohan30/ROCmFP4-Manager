/* Recherche HuggingFace + téléchargements (tout se passe sur le serveur). */

const hfQuery = document.getElementById("hf-query");
const hfTable = document.querySelector("#hf-table tbody");
const hfCount = document.getElementById("hf-count");
const hfSearchBtn = document.getElementById("hf-search");
const hfOnlyRoc = document.getElementById("hf-rocmfp4");
const hfHideGated = document.getElementById("hf-gated");
const filesDialog = document.getElementById("hf-files");

let hfResults = [];
let hfRepo = "";
let hfFiles = [];
let selectedFiles = new Set();
let downloadsState = [];

/* Échappe les métadonnées du Hub avant insertion dans le DOM. */
const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

const fmtBytes = (bytes) => {
  if (!bytes) return "—";
  const units = ["o", "Ko", "Mo", "Go", "To"];
  let value = bytes, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${value.toFixed(unit > 2 ? 2 : 1)} ${units[unit]}`;
};

const fmtCount = (n) => {
  if (!n) return "—";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)} M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(0)} k`;
  return String(n);
};

/* Quantization lisible, d'après le nom du fichier (mêmes règles que l'app Qt). */
const QUANTS = [
  [/Q4_0_ROCMFP4_FAST/i, "ROCmFP4 FAST"],
  [/Q4_0_ROCMFP4_STRIX_LEAN/i, "ROCmFP4 STRIX_LEAN"],
  [/Q4_0_ROCMFP4_COHERENT/i, "ROCmFP4 COHERENT"],
  [/Q4_0_ROCMFP4/i, "ROCmFP4"],
  [/ROCMFP4/i, "ROCmFP4"],
  [/iMatrix/i, "iMatrix"],
  [/MTP/i, "MTP"],
  [/Q8_0/i, "Q8_0"],
  [/Q6_K/i, "Q6_K"],
  [/Q5_K_M/i, "Q5_K_M"],
  [/Q4_K_M/i, "Q4_K_M"],
  [/Q4_0/i, "Q4_0"],
  [/NVFP4/i, "NVFP4"],
  [/BF16/i, "BF16"],
  [/F16/i, "F16"],
];

const quantOf = (name) => {
  for (const [pattern, label] of QUANTS) if (pattern.test(name)) return label;
  return "—";
};

const isRecommended = (name) =>
  /rocmfp4|imatrix/i.test(name) && !/mtp/i.test(name);

/* --- recherche ------------------------------------------------------- */

const history = JSON.parse(localStorage.getItem("hf-history") || "[]");
const historyList = document.getElementById("hf-history");
const renderHistory = () => {
  if (!historyList) return;
  historyList.innerHTML = history.slice(0, 12)
    .map((q) => `<option value="${q}"></option>`).join("");
};
renderHistory();

const search = async (query) => {
  if (!query) return;
  hfSearchBtn.disabled = true;
  hfSearchBtn.textContent = "Recherche…";
  hfTable.innerHTML = '<tr><td colspan="6" class="muted">Interrogation du Hub…</td></tr>';
  try {
    const data = await api(`/api/hf/search?q=${encodeURIComponent(query)}&limit=120`);
    hfResults = data.results || [];
    if (!history.includes(query)) {
      history.unshift(query);
      localStorage.setItem("hf-history", JSON.stringify(history.slice(0, 12)));
      renderHistory();
    }
    renderResults();
    setStatus(`${data.count} résultat(s) pour « ${query} »`);
  } catch (error) {
    hfTable.innerHTML = `<tr><td colspan="6" class="error">Recherche impossible : ${error.message}</td></tr>`;
  } finally {
    hfSearchBtn.disabled = false;
    hfSearchBtn.textContent = "Rechercher";
  }
};

const renderResults = () => {
  const onlyRoc = hfOnlyRoc.checked;
  const hideGated = hfHideGated.checked;
  const rows = hfResults.filter((r) => (!onlyRoc || r.is_rocmfp4)
    && (!hideGated || !r.gated));
  hfCount.textContent = `${rows.length} résultat(s)`;
  if (!rows.length) {
    hfTable.innerHTML = '<tr><td colspan="6" class="muted">Aucun résultat.</td></tr>';
    return;
  }
  hfTable.innerHTML = "";
  rows.forEach((model) => {
    const tr = document.createElement("tr");
    const badge = model.is_rocmfp4
      ? '<span class="pill rocm">ROCmFP4</span>'
      : '<span class="pill">GGUF</span>';
    tr.innerHTML = `
      <td class="mono">${esc(model.name)}${model.is_rocmfp4 ? " ⭐" : ""}${model.gated ? ' <span class="pill key">🔒 licence</span>' : ""}</td>
      <td class="muted">${esc(model.author)}</td>
      <td class="right">${fmtCount(model.downloads)}</td>
      <td class="right">${model.total_size ? fmtBytes(model.total_size) : "—"}</td>
      <td>${badge}</td>
      <td class="right"><button class="btn btn-small">Fichiers</button></td>`;
    tr.addEventListener("dblclick", () => showFiles(model.id));
    tr.querySelector("button").addEventListener("click", (event) => {
      event.stopPropagation();
      showFiles(model.id);
    });
    hfTable.appendChild(tr);
  });
};

/* --- dialogue des fichiers -------------------------------------------- */

const renderFiles = () => {
  const list = document.getElementById("hf-file-list");
  const recommended = hfFiles.filter((f) => isRecommended(f.filename));
  list.innerHTML = "";
  hfFiles.forEach((file, index) => {
    const quant = quantOf(file.filename);
    const recommendedBadge = isRecommended(file.filename) ? " ⭐" : "";
    const li = document.createElement("li");
    li.className = "file-row" + (selectedFiles.has(index) ? " selected" : "");
    li.innerHTML = `
      <input type="checkbox" ${selectedFiles.has(index) ? "checked" : ""}>
      <span class="file-name mono">${esc(file.filename)}${recommendedBadge}</span>
      <span class="pill ${quant.startsWith("ROCmFP4") ? "rocm" : ""}">${quant}</span>
      <span class="size">${fmtBytes(file.size)}</span>`;
    li.addEventListener("click", (event) => {
      if (event.target.tagName !== "INPUT") {
        if (selectedFiles.has(index)) selectedFiles.delete(index);
        else selectedFiles.add(index);
      } else if (event.target.checked) selectedFiles.add(index);
      else selectedFiles.delete(index);
      renderFiles();
    });
    list.appendChild(li);
  });
  const total = [...selectedFiles].reduce((sum, i) => sum + (hfFiles[i]?.size || 0), 0);
  document.getElementById("hf-total").textContent =
    `${selectedFiles.size} fichier(s) · ${fmtBytes(total)}` +
    (recommended.length ? ` · ${recommended.length} recommandé(s)` : "");
};

const showFiles = async (repo) => {
  hfRepo = repo;
  selectedFiles = new Set();
  hfFiles = [];
  document.getElementById("hf-files-title").textContent = repo;
  document.getElementById("hf-files-link").href = `https://huggingface.co/${repo}`;
  document.getElementById("hf-subdir").value = repo.split("/").pop();
  document.getElementById("hf-file-list").innerHTML =
    '<li class="muted">Lecture du dépôt…</li>';
  filesDialog.showModal();
  try {
    const data = await api(`/api/hf/files?repo=${encodeURIComponent(repo)}`);
    hfFiles = (data.gguf_files || []).sort((a, b) => a.filename.localeCompare(b.filename));
    document.getElementById("hf-files-meta").textContent =
      `${hfFiles.length} fichier(s) GGUF · ⬇️ ${fmtCount(data.downloads)} · ❤ ${fmtCount(data.likes)}`;
    renderFiles();
  } catch (error) {
    document.getElementById("hf-file-list").innerHTML =
      `<li class="error">${error.message}</li>`;
  }
};

document.getElementById("hf-select-all").addEventListener("click", () => {
  hfFiles.forEach((_, index) => selectedFiles.add(index));
  renderFiles();
});
document.getElementById("hf-select-none").addEventListener("click", () => {
  selectedFiles.clear();
  renderFiles();
});
document.getElementById("hf-select-roc").addEventListener("click", () => {
  selectedFiles.clear();
  hfFiles.forEach((file, index) => {
    if (isRecommended(file.filename)) selectedFiles.add(index);
  });
  renderFiles();
});
document.getElementById("hf-files-cancel").addEventListener("click", () => filesDialog.close());

document.getElementById("hf-download").addEventListener("click", async () => {
  if (!selectedFiles.size) {
    setStatus("Sélectionne au moins un fichier");
    return;
  }
  const files = [...selectedFiles].map((i) => hfFiles[i].filename);
  const subdir = document.getElementById("hf-subdir").value.trim();
  try {
    const result = await api("/api/downloads", {
      method: "POST",
      body: JSON.stringify({ repo: hfRepo, files, subdir }),
    });
    filesDialog.close();
    setStatus(`${files.length} téléchargement(s) lancé(s) sur le serveur`);
    document.getElementById("downloads-card").hidden = false;
    return result;
  } catch (error) {
    setStatus(`Erreur : ${error.message}`);
  }
});

/* --- suivi des téléchargements ---------------------------------------- */

const dlList = document.getElementById("dl-list");
const dlSummary = document.getElementById("dl-summary");

const renderDownloads = () => {
  const card = document.getElementById("downloads-card");
  const visible = downloadsState.filter((d) => d.state !== "cancelled");
  if (visible.length && card.hidden) card.hidden = false;
  const active = visible.filter((d) => d.state === "running" || d.state === "paused");
  dlSummary.textContent = active.length
    ? `${active.length} en cours`
    : `${visible.length} terminé(s)`;
  dlList.innerHTML = "";
  visible.forEach((item) => {
    const row = document.createElement("div");
    row.className = `dl-row state-${item.state}`;
    const speed = item.state === "running" && item.speed
      ? `${fmtBytes(item.speed)}/s` : "";
    const percent = item.total
      ? item.percent
      : (item.state === "done" ? 100 : 0);
    row.innerHTML = `
      <div class="dl-head">
        <span class="mono">${esc(item.name)}</span>
        <span class="muted">${esc(item.repo)}</span>
        <span class="spacer"></span>
        <span class="dl-state">${labelOf(item.state)}</span>
        <span class="muted">${fmtBytes(item.downloaded)}${item.total ? " / " + fmtBytes(item.total) : ""}</span>
        <span class="dl-speed">${speed}</span>
      </div>
      <div class="bar"><div class="bar-fill" style="width:${percent}%"></div></div>
      ${item.error ? `<p class="error small">${esc(item.error)}</p>` : ""}`;
    const actions = document.createElement("div");
    actions.className = "dl-actions";
    if (item.state === "running") {
      actions.appendChild(actionButton("Pause", "pause", item.id));
    } else if (item.state === "paused") {
      actions.appendChild(actionButton("Reprendre", "resume", item.id));
    }
    if (item.state === "running" || item.state === "paused") {
      actions.appendChild(actionButton("Annuler", "cancel", item.id));
    } else {
      actions.appendChild(actionButton("Retirer", "hide", item.id));
    }
    row.appendChild(actions);
    dlList.appendChild(row);
  });
};

const labelOf = (state) => ({
  running: "en cours", paused: "en pause", done: "terminé ✅",
  error: "erreur ❌", cancelled: "annulé",
}[state] || state);

const actionButton = (text, action, taskId) => {
  const button = document.createElement("button");
  button.className = "btn btn-small" + (action === "cancel" ? " danger" : "");
  button.textContent = text;
  button.addEventListener("click", async () => {
    if (action === "hide") {
      downloadsState = downloadsState.filter((d) => d.id !== taskId);
      renderDownloads();
      return;
    }
    try {
      await api(`/api/downloads/${taskId}/${action}`, { method: "POST" });
    } catch (error) {
      setStatus(`Erreur : ${error.message}`);
    }
  });
  return button;
};

const syncDownloads = async () => {
  try {
    const data = await api("/api/downloads");
    downloadsState = data.downloads || [];
    renderDownloads();
    if (data.root) document.getElementById("hf-root").textContent = data.root;
  } catch (error) { /* silencieux : le SSE prend le relais */ }
};

const followDownloads = () => {
  const source = new EventSource("/api/downloads/stream");
  source.addEventListener("downloads", (event) => {
    try {
      downloadsState = JSON.parse(event.data);
      renderDownloads();
    } catch (error) { /* trame incomplète */ }
  });
};

document.getElementById("dl-clear").addEventListener("click", () => {
  downloadsState = downloadsState.filter((d) => d.state === "running" || d.state === "paused");
  renderDownloads();
  if (!downloadsState.length) document.getElementById("downloads-card").hidden = true;
});

/* --- branchements ------------------------------------------------------ */

if (hfSearchBtn) {
  hfSearchBtn.addEventListener("click", () => search(hfQuery.value.trim()));
  hfQuery.addEventListener("keydown", (event) => {
    if (event.key === "Enter") search(hfQuery.value.trim());
  });
  hfOnlyRoc.addEventListener("change", renderResults);
  hfHideGated.addEventListener("change", renderResults);
  document.querySelectorAll("#hf-presets .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      hfQuery.value = chip.dataset.q;
      search(chip.dataset.q);
    });
  });
  const last = localStorage.getItem("hf-last") || "";
  if (last) hfQuery.value = last;
  hfQuery.addEventListener("change", () => localStorage.setItem("hf-last", hfQuery.value));
  syncDownloads();
  followDownloads();
}
