/* Page Models : liste des modèles du serveur, sélection, assignation. */

let allModels = [];
let selected = null;

const fmtSize = (bytes) => {
  if (!bytes) return "—";
  const units = ["o", "Ko", "Mo", "Go", "To"];
  let value = bytes, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${value.toFixed(unit > 2 ? 2 : 1)} ${units[unit]}`;
};

/* « Infernix », « GGUF », « NVFP4 »… d'après le nom du fichier. */
const kindOf = (name) => {
  const lower = name.toLowerCase();
  if (lower.endsWith(".infernix")) return "Infernix";
  if (lower.endsWith(".ninfer")) return "NInfer";
  if (lower.endsWith(".hgn")) return "Halogen";
  if (lower.endsWith(".gguf")) return "GGUF";
  return "—";
};

const render = () => {
  const filter = (document.getElementById("models-filter").value || "").toLowerCase();
  const body = document.querySelector("#models-table tbody");
  const rows = allModels.filter((m) => !filter || m.name.toLowerCase().includes(filter));
  body.innerHTML = "";
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="4" class="muted">Aucun modèle</td></tr>';
    return;
  }
  rows.forEach((model) => {
    const tr = document.createElement("tr");
    if (selected && selected.path === model.path) tr.className = "selected";
    tr.innerHTML = `<td>${model.display || model.name}</td>
                    <td><span class="pill">${kindOf(model.name)}</span></td>
                    <td class="right">${fmtSize(model.size)}</td>
                    <td class="right"><button class="btn btn-small">Choisir</button></td>`;
    tr.querySelector("button").addEventListener("click", (event) => {
      event.stopPropagation();
      select(model);
    });
    tr.addEventListener("click", () => select(model));
    body.appendChild(tr);
  });
};

const select = (model) => {
  selected = model;
  render();
  const card = document.getElementById("model-detail-card");
  card.hidden = false;
  document.getElementById("model-detail-title").textContent = model.display || model.name;
  document.getElementById("model-detail-path").textContent = model.path;
  document.getElementById("model-config").href =
    `/config?instance=${window.INSTANCE_ID}&path=${encodeURIComponent(model.path)}`;
};

const load = async () => {
  const body = document.querySelector("#models-table tbody");
  try {
    const data = await api("/api/models");
    allModels = data.models || [];
    document.getElementById("models-root").textContent = data.root;
    render();
  } catch (error) {
    body.innerHTML = `<tr><td colspan="4" class="error">${error.message}</td></tr>`;
  }
};

const assign = async (startAfter) => {
  if (!selected) return;
  try {
    await api(`/api/instances/${window.INSTANCE_ID}/model`, {
      method: "POST",
      body: JSON.stringify({ path: selected.path }),
    });
    setStatus(`Modèle assigné : ${selected.display || selected.name}`);
    if (startAfter) {
      await api(`/api/instances/${window.INSTANCE_ID}/start`, { method: "POST", body: "{}" });
      setStatus("Démarrage demandé");
    }
  } catch (error) {
    setStatus(`Erreur : ${error.message}`);
  }
};

document.getElementById("models-filter").addEventListener("input", render);
document.getElementById("models-refresh").addEventListener("click", load);
document.getElementById("model-use").addEventListener("click", () => assign(false));
document.getElementById("model-start").addEventListener("click", () => assign(true));
load();
