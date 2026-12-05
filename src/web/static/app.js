/* ROCmFP4 Manager — comportements de l'interface web.
   Aucune dépendance : fetch pour les actions, EventSource pour les logs. */

const api = async (path, options = {}) => {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch (_) { body = text; }
  if (!response.ok) {
    const message = (body && body.detail) || (body && body.error) || response.statusText;
    throw new Error(message);
  }
  return body;
};

const setStatus = (text, meta = "") => {
  const el = document.getElementById("status-text");
  const metaEl = document.getElementById("status-meta");
  if (el) el.textContent = text;
  if (metaEl) metaEl.textContent = meta;
};

/* --- actions serveur ------------------------------------------------- */
document.querySelectorAll("[data-action]").forEach((button) => {
  button.addEventListener("click", async () => {
    const action = button.dataset.action;
    const instance = button.dataset.instance;
    const feedback = document.getElementById("action-feedback");
    button.disabled = true;
    if (feedback) feedback.textContent = `${action}…`;
    try {
      await api(`/api/instances/${instance}/${action}`, { method: "POST", body: "{}" });
      if (feedback) feedback.textContent = "";
      setStatus(`Instance ${instance} : ${action} ok`);
      setTimeout(() => window.location.reload(), 800);
    } catch (error) {
      if (feedback) feedback.textContent = "";
      setStatus(`Erreur : ${error.message}`);
      button.disabled = false;
    }
  });
});

/* --- port LAN modifiable --------------------------------------------- */
const portInput = document.getElementById("port-input");
const portApply = document.getElementById("port-apply");
if (portInput && portApply) {
  const help = document.getElementById("port-help");
  const save = async () => {
    const port = Number(portInput.value);
    try {
      const result = await api(`/api/instances/${portInput.dataset.instance}/port`, {
        method: "POST",
        body: JSON.stringify({ port }),
      });
      const adapter = document.getElementById("state-adapter");
      if (adapter) adapter.textContent = result.port + 1;
      if (help) {
        help.textContent = result.restart_required
          ? `Adaptateur sur ${result.port + 1} — redémarrage du moteur requis`
          : `Adaptateur sur ${result.port + 1} · doublons autorisés`;
        help.style.color = result.restart_required ? "var(--warning)" : "";
      }
      setStatus(`Port ${result.port} enregistré`);
    } catch (error) {
      setStatus(`Erreur : ${error.message}`);
    }
  };
  portApply.addEventListener("click", save);
  portInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") save();
  });
}

/* --- ajout d'instance ------------------------------------------------- */
const addBtn = document.getElementById("add-instance");
if (addBtn) {
  addBtn.addEventListener("click", async () => {
    addBtn.disabled = true;
    try {
      const result = await api("/api/instances", { method: "POST", body: "{}" });
      window.location.href = `/server?instance=${result.id}`;
    } catch (error) {
      addBtn.disabled = false;
      setStatus(`Erreur : ${error.message}`);
    }
  });
}

/* --- suppression d'instance ------------------------------------------ */
const deleteBtn = document.getElementById("delete-instance");
if (deleteBtn) {
  deleteBtn.addEventListener("click", async () => {
    const instance = deleteBtn.dataset.instance;
    const label = deleteBtn.dataset.label || `instance ${instance}`;
    const confirmation = confirm(
      `Supprimer « ${label} » ?\n\n` +
      "Le moteur sera arrêté s'il tourne, et le profil de paramètres de " +
      "l'instance sera retiré. Les fichiers de modèle ne sont pas touchés.");
    if (!confirmation) return;
    deleteBtn.disabled = true;
    setStatus(`Suppression de l'instance ${instance}…`);
    try {
      const result = await api(`/api/instances/${instance}`, { method: "DELETE" });
      setStatus(result.stopped ? "Instance supprimée (moteur arrêté)"
                               : "Instance supprimée");
      setTimeout(() => { window.location.href = "/server"; }, 700);
    } catch (error) {
      deleteBtn.disabled = false;
      setStatus(`Erreur : ${error.message}`);
    }
  });
}

/* --- panneau de logs : hauteur réglable, agrandir, plein écran -------- */
const logCard = document.getElementById("log-card");
const logHandle = document.getElementById("log-resize");
if (logCard) {
  const MIN_H = 140;
  const STORAGE_KEY = "rocmfp4.logHeight";
  let previousHeight = null;

  const applyHeight = (px, save = true) => {
    const max = Math.max(MIN_H, window.innerHeight - 160);
    const height = Math.min(Math.max(px, MIN_H), max);
    logCard.style.height = `${height}px`;
    if (save) {
      try { localStorage.setItem(STORAGE_KEY, String(height)); } catch (_) {}
    }
    return height;
  };

  const currentHeight = () =>
    logCard.getBoundingClientRect().height || MIN_H;

  const saved = Number(localStorage.getItem(STORAGE_KEY) || 0);
  if (saved >= MIN_H) applyHeight(saved, false);

  /* Poignée : glisser vers le haut agrandit le panneau. */
  if (logHandle) {
    logHandle.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      logHandle.setPointerCapture(event.pointerId);
      logHandle.classList.add("dragging");
      document.body.classList.add("log-resizing");
      const startY = event.clientY;
      const startHeight = currentHeight();

      const onMove = (moveEvent) => {
        applyHeight(startHeight + (startY - moveEvent.clientY), false);
      };
      const onUp = () => {
        logHandle.classList.remove("dragging");
        document.body.classList.remove("log-resizing");
        logHandle.removeEventListener("pointermove", onMove);
        applyHeight(currentHeight(), true);
      };
      logHandle.addEventListener("pointermove", onMove);
      logHandle.addEventListener("pointerup", onUp, { once: true });
    });
  }

  /* Agrandir : double la hauteur, puis restaure (comme le bouton Qt). */
  const maximizeBtn = document.getElementById("log-maximize");
  if (maximizeBtn) {
    maximizeBtn.addEventListener("click", () => {
      if (previousHeight !== null) {
        applyHeight(previousHeight);
        previousHeight = null;
        maximizeBtn.textContent = "Agrandir";
      } else {
        previousHeight = currentHeight();
        applyHeight(previousHeight * 2);
        maximizeBtn.textContent = "Restaurer";
      }
    });
  }

  /* Plein écran : API Fullscreen, repli CSS si refusée (iframe, permissions). */
  const fullscreenBtn = document.getElementById("log-fullscreen");
  if (fullscreenBtn) {
    const isFullscreen = () =>
      document.fullscreenElement === logCard ||
      document.body.classList.contains("logs-fullscreen");

    const setLabel = () => {
      fullscreenBtn.textContent = isFullscreen() ? "Restaurer" : "Plein écran";
    };

    fullscreenBtn.addEventListener("click", async () => {
      if (isFullscreen()) {
        if (document.fullscreenElement) await document.exitFullscreen().catch(() => {});
        document.body.classList.remove("logs-fullscreen");
      } else if (logCard.requestFullscreen) {
        try {
          await logCard.requestFullscreen();
        } catch (_) {
          document.body.classList.add("logs-fullscreen");
        }
      } else {
        document.body.classList.add("logs-fullscreen");
      }
      setLabel();
    });

    document.addEventListener("fullscreenchange", setLabel);
    setLabel();
  }
}

/* --- logs en direct -------------------------------------------------- */
const logsEl = document.getElementById("logs");
const clearBtn = document.getElementById("log-clear");
if (clearBtn && logsEl) {
  clearBtn.addEventListener("click", () => { logsEl.textContent = ""; });
}
if (logsEl) {
  const instance = logsEl.dataset.instance;
  const stream = new EventSource(`/api/instances/${instance}/logs`);
  const append = (line) => {
    const stick = logsEl.scrollTop + logsEl.clientHeight >= logsEl.scrollHeight - 40;
    logsEl.textContent += line + "\n";
    if (stick) logsEl.scrollTop = logsEl.scrollHeight;
  };
  stream.addEventListener("log", (event) => append(event.data));
  stream.addEventListener("state", (event) => {
    try {
      const payload = JSON.parse(event.data);
      setStatus(`Événement : ${payload.event}`);
    } catch (_) { /* ignore */ }
  });
  stream.onerror = () => setStatus("Flux de logs interrompu (reconnexion…)");
}

/* --- sélecteur de fichiers (toujours côté serveur) ------------------- */
const fsDialog = document.getElementById("fs-dialog");
const pickBtn = document.getElementById("pick-model");
if (pickBtn && fsDialog) {
  const listEl = document.getElementById("fs-list");
  const pathEl = document.getElementById("fs-path");
  const closeBtn = document.getElementById("fs-close");

  const formatSize = (bytes) => {
    if (!bytes) return "";
    const units = ["o", "Ko", "Mo", "Go"];
    let value = bytes;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
    return `${value.toFixed(unit ? 1 : 0)} ${units[unit]}`;
  };

  const browse = async (path = "") => {
    try {
      const data = await api(`/api/fs/list?path=${encodeURIComponent(path)}&show_all=${path ? 1 : 0}`);
      pathEl.textContent = data.path;
      listEl.innerHTML = "";
      if (data.parent) {
        const up = document.createElement("li");
        up.textContent = "⬆ …";
        up.addEventListener("click", () => browse(data.parent));
        listEl.appendChild(up);
      }
      data.entries.forEach((entry) => {
        const item = document.createElement("li");
        const name = document.createElement("span");
        name.textContent = entry.is_dir ? `📁 ${entry.name}` : `📄 ${entry.name}`;
        item.appendChild(name);
        if (!entry.is_dir) {
          const size = document.createElement("span");
          size.className = "size";
          size.textContent = formatSize(entry.size);
          item.appendChild(size);
        }
        item.addEventListener("click", async () => {
          if (entry.is_dir) { browse(entry.path); return; }
          try {
            await api(`/api/instances/${pickBtn.dataset.instance}/model`, {
              method: "POST",
              body: JSON.stringify({ path: entry.path }),
            });
            setStatus(`Modèle sélectionné : ${entry.name}`);
            fsDialog.close();
            setTimeout(() => window.location.reload(), 400);
          } catch (error) {
            setStatus(`Erreur : ${error.message}`);
          }
        });
        listEl.appendChild(item);
      });
    } catch (error) {
      pathEl.textContent = `Erreur : ${error.message}`;
    }
  };

  pickBtn.addEventListener("click", () => {
    fsDialog.showModal();
    browse("");
  });
  closeBtn.addEventListener("click", () => fsDialog.close());
}

/* --- rafraîchissement du statut -------------------------------------- */
const refresh = async () => {
  try {
    const data = await api("/api/status");
    const indicator = document.getElementById("state-indicator");
    const pid = document.getElementById("state-pid");
    const tps = document.getElementById("state-tps");
    const prefill = document.getElementById("state-prefill");
    const current = data.instances.find((i) => i.id === window.SERVER_INSTANCE);
    if (current) {
      if (indicator) {
        indicator.textContent = current.running ? "● Running" : "● Stopped";
        indicator.className = `stat-value ${current.running ? "running" : "stopped"}`;
      }
      if (pid) pid.textContent = current.pid || "—";
      if (tps) tps.textContent = `${current.tokens_per_sec} t/s`;
      if (prefill) prefill.textContent = `${current.last_prefill_s} s`;
    }
    setStatus("Prêt", `${data.instances.filter((i) => i.running).length} / ${data.instances.length} instance(s) active(s)`);
  } catch (_) { /* silencieux : le SSE signale déjà les coupures */ }
};
refresh();
setInterval(refresh, 3000);
