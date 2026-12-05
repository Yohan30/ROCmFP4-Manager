/* Page Settings : réglages globaux. */

const saveSettingsBtn = document.getElementById("settings-save");
if (saveSettingsBtn) {
  saveSettingsBtn.addEventListener("click", async () => {
    const feedback = document.getElementById("settings-feedback");
    const payload = {};
    document.querySelectorAll("[name]").forEach((element) => {
      if (element.type === "checkbox") payload[element.name] = element.checked;
      else if (element.value !== "") payload[element.name] = element.value;
    });
    feedback.textContent = "Enregistrement…";
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      feedback.textContent = "Enregistré";
      setStatus("Réglages globaux enregistrés");
    } catch (error) {
      feedback.textContent = "";
      setStatus(`Erreur : ${error.message}`);
    }
  });
}
