/* Page API keys : liste nommée, création, révocation, URL d'accès. */

const accessUrl = async () => {
  try {
    const data = await api("/api/status");
    const running = data.instances.find((i) => i.running) || data.instances[0];
    if (!running) return `${window.location.origin}/v1`;
    // Un moteur lié à la boucle locale n'est joignable que depuis le serveur.
    const loopback = ["127.0.0.1", "localhost", "::1"].includes(running.bind_host);
    const host = loopback ? "127.0.0.1" : window.location.hostname;
    return `http://${host}:${running.port + 1}/v1`;
  } catch (_) {
    return `${window.location.origin}/v1`;
  }
};

const renderKeys = async () => {
  const body = document.querySelector("#keys-table tbody");
  try {
    const data = await api("/api/keys");
    document.getElementById("keys-enabled").checked = data.enabled;
    body.innerHTML = "";
    if (!data.keys.length) {
      body.innerHTML = '<tr><td colspan="5" class="muted">Aucune clé</td></tr>';
      return;
    }
    data.keys.forEach((entry) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${entry.name}</td>
        <td class="mono">${entry.masked}</td>
        <td>${entry.created || "—"}</td>
        <td>${entry.enabled ? '<span class="pill ok">active</span>'
                            : '<span class="pill off">révoquée</span>'}</td>
        <td class="right"><button class="btn btn-small" data-toggle="${entry.id}">
          ${entry.enabled ? "Révoquer" : "Réactiver"}</button>
          <button class="btn btn-small danger" data-delete="${entry.id}">Supprimer</button></td>`;
      body.appendChild(tr);
    });
    body.querySelectorAll("[data-toggle]").forEach((button) => {
      button.addEventListener("click", async () => {
        await api(`/api/keys/${button.dataset.toggle}/toggle`, { method: "POST", body: "{}" });
        renderKeys();
      });
    });
    body.querySelectorAll("[data-delete]").forEach((button) => {
      button.addEventListener("click", async () => {
        if (!confirm("Supprimer cette clé ?")) return;
        await api(`/api/keys/${button.dataset.delete}`, { method: "DELETE" });
        renderKeys();
      });
    });
  } catch (error) {
    body.innerHTML = `<tr><td colspan="5" class="error">${error.message}</td></tr>`;
  }
};

const copyTo = async (value, button) => {
  try {
    await navigator.clipboard.writeText(value);
    const original = button.textContent;
    button.textContent = "Copié ✓";
    setTimeout(() => { button.textContent = original; }, 1500);
  } catch (_) {
    setStatus("Copie impossible (contexte non sécurisé ?)");
  }
};

const init = async () => {
  const url = await accessUrl();
  document.getElementById("keys-url").value = url;

  document.getElementById("keys-url-copy").addEventListener("click", (event) =>
    copyTo(url, event.target));
  document.getElementById("keys-refresh").addEventListener("click", renderKeys);
  document.getElementById("keys-enabled").addEventListener("change", async (event) => {
    await api("/api/keys/enabled", {
      method: "POST",
      body: JSON.stringify({ enabled: event.target.checked }),
    });
    setStatus(`Clés nommées ${event.target.checked ? "activées" : "désactivées"}`);
  });

  const dialog = document.getElementById("key-dialog");
  document.getElementById("key-dialog-close").addEventListener("click", () => dialog.close());

  document.getElementById("keys-create").addEventListener("click", async () => {
    const nameField = document.getElementById("keys-name");
    const name = nameField.value.trim() || "clé";
    try {
      const data = await api("/api/keys", {
        method: "POST",
        body: JSON.stringify({ name }),
      });
      const entry = data.entry;
      document.getElementById("key-dialog-note").textContent =
        `Clé « ${entry.name} » prête. Mets cette URL comme adresse de base et la clé ` +
        `comme bearer token (ou en-tête x-api-key).`;
      document.getElementById("key-dialog-key").value = entry.key;
      document.getElementById("key-dialog-url").value = url;
      dialog.showModal();
      document.getElementById("key-dialog-copy-key").onclick = (event) =>
        copyTo(entry.key, event.target);
      document.getElementById("key-dialog-copy-url").onclick = (event) =>
        copyTo(url, event.target);
      nameField.value = "";
      renderKeys();
    } catch (error) {
      setStatus(`Erreur : ${error.message}`);
    }
  });

  renderKeys();
};

init();
