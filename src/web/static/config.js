/* Page Configuration : formulaire du profil du modèle courant. */

const collectForm = (root) => {
  const payload = {};
  root.querySelectorAll("[name]").forEach((element) => {
    if (element.type === "checkbox") payload[element.name] = element.checked;
    else payload[element.name] = element.value;
  });
  return payload;
};

const saveBtn = document.getElementById("config-save");
if (saveBtn && window.CONFIG_PATH) {
  saveBtn.addEventListener("click", async () => {
    const feedback = document.getElementById("config-feedback");
    const settings = collectForm(document.querySelector(".page"));
    feedback.textContent = "Enregistrement…";
    try {
      await api("/api/model-settings", {
        method: "PUT",
        body: JSON.stringify({ path: window.CONFIG_PATH, settings }),
      });
      feedback.textContent = "Enregistré";
      setStatus("Profil du modèle enregistré");
    } catch (error) {
      feedback.textContent = "";
      setStatus(`Erreur : ${error.message}`);
    }
  });
}
