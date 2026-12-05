"""Tests du contrat d'API du backend web.

Aucun moteur n'est démarré : on remplace ``ServerManager`` par un double qui
enregistre les appels. Ce qui est vérifié ici, c'est le contrat (schémas,
codes d'erreur, authentification), pas le comportement du GPU.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.web.app import create_app


class FakeController:
    def __init__(self, instance_id="5", running=False):
        self.instance_id = instance_id
        self.is_running = running
        self.pid = 4242 if running else None
        self.tokens_per_sec = 472.5 if running else 0
        self.last_prefill_s = 6.1 if running else 0
        self.last_error = ""
        self.logs = ["ligne 1", "ligne 2"]
        self.started = []
        self.stopped = 0

    def start(self, model, mtp="", mmproj=""):
        self.started.append(model)
        if not model:
            self.last_error = "modèle absent"
            return False
        self.is_running = True
        return True

    def stop(self):
        self.stopped += 1
        self.is_running = False


class FakeManager:
    def __init__(self, controllers):
        self._controllers = controllers
        self._listeners = []

    def ids(self):
        return list(self._controllers)

    def controller(self, iid):
        return self._controllers[iid]

    def any_running(self):
        return any(c.is_running for c in self._controllers.values())

    def remove_instance(self, iid):
        self._controllers.pop(iid, None)

    def add_listener(self, cb):
        self._listeners.append(cb)

    def remove_listener(self, cb):
        if cb in self._listeners:
            self._listeners.remove(cb)


class FakeConfig:
    """Config minimale : instances + valeurs par instance."""

    def __init__(self, instances, values=None, global_values=None):
        self._instances = instances
        self._values = values or {}
        self._global = global_values or {}

    def instance_ids(self):
        return list(self._instances)

    def get_instance(self, iid):
        return self._instances.setdefault(iid, {"name": f"Instance {iid}", "port": 1414})

    def instance_value(self, iid, key, default=None):
        return self._values.get((iid, key), self._instances.get(iid, {}).get(key, default))

    def set_instance_value(self, iid, key, value):
        self._instances.setdefault(iid, {})[key] = value

    def get(self, key, default=None):
        return self._global.get(key, default)

    def save(self):
        self._global["saved"] = True

    def set(self, key, value):
        self._global[key] = value

    def display_model_name(self, path):
        return Path(path).name if path else ""

    def is_halogen_model(self, path):
        return str(path).endswith(".hgn")

    def is_lucebox_model(self, path):
        return "lucebox" in str(path).lower()

    def is_infernix_engine(self, path):
        return str(path).endswith(".infernix")

    def ninfer_variant_label(self, path):
        return "NInfer"

    def get_model_settings(self, path):
        return self._values.setdefault("model_settings", {}).get(Path(path).name, {})

    def set_model_settings(self, path, settings):
        bucket = self._values.setdefault("model_settings", {}).setdefault(Path(path).name, {})
        bucket.update(settings)

    def get_model_setting(self, path, key, default=None):
        stored = self.get_model_settings(path)
        if key in stored:
            return stored[key]
        return self._global.get(key, default)


@pytest.fixture()
def client(tmp_path):
    instances = {"5": {"name": "Instance 5 (Qwen4)", "port": 1414,
                       "last_model": str(tmp_path / "model.infernix")}}
    config = FakeConfig(instances, values={("5", "port", 1414): 1414},
                        global_values={"models_path": str(tmp_path)})
    controller = FakeController("5")
    app = create_app(config=config, server_manager=FakeManager({"5": controller}),
                     bind_host="127.0.0.1")
    return TestClient(app), controller, config


def test_health_libre_sans_session(client):
    api, _, _ = client
    assert api.get("/api/health").json()["ok"] is True


def test_status_expose_les_instances(client):
    api, controller, _ = client
    data = api.get("/api/status").json()
    assert [i["id"] for i in data["instances"]] == ["5"]
    assert data["instances"][0]["running"] is False
    controller.is_running = True
    assert api.get("/api/status").json()["instances"][0]["running"] is True


def test_start_puis_stop(client):
    api, controller, _ = client
    started = api.post("/api/instances/5/start", json={})
    assert started.status_code == 200 and started.json()["ok"] is True
    assert controller.started and controller.started[0].endswith("model.infernix")

    stopped = api.post("/api/instances/5/stop", json={})
    assert stopped.status_code == 200 and controller.stopped == 1


def test_instance_inconnue_404(client):
    api, _, _ = client
    assert api.post("/api/instances/99/start", json={}).status_code == 404


def test_start_sans_modele_409(tmp_path):
    instances = {"5": {"name": "Vide", "port": 1414, "last_model": ""}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="127.0.0.1")
    api = TestClient(app)
    assert api.post("/api/instances/5/start", json={}).status_code == 409


def test_liste_fichiers_du_serveur(client, tmp_path):
    api, _, _ = client
    (tmp_path / "srv.gguf").write_bytes(b"x")
    data = api.get("/api/fs/list").json()
    assert "srv.gguf" in [e["name"] for e in data["entries"]]


def test_liste_fichiers_traversee_refusee(client):
    api, _, _ = client
    assert api.get("/api/fs/list", params={"path": "/etc"}).status_code == 403
    assert api.get("/api/fs/list", params={"path": "../../.."}).status_code == 403


def test_expose_requiert_une_session(tmp_path):
    """Sur 0.0.0.0 sans mot de passe, l'API doit rester fermée."""
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path),
                                                  "web_password": ""})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="0.0.0.0")
    api = TestClient(app)
    assert api.get("/api/health").status_code == 200
    assert api.get("/api/status").status_code == 401


def test_login_avec_mot_de_passe(tmp_path):
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path),
                                                  "web_password": "secret"})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="127.0.0.1")
    api = TestClient(app)
    assert api.get("/api/status").status_code == 401
    assert api.post("/login", data={"password": "faux"}, follow_redirects=False).status_code == 303
    ok = api.post("/login", data={"password": "secret"}, follow_redirects=False)
    assert ok.status_code == 303
    assert api.get("/api/status").status_code == 200


def test_sse_rejoue_le_backlog(client):
    """Le flux de logs doit renvoyer l'historique puis rester ouvert."""
    api, _, _ = client
    with api.stream("GET", "/api/instances/5/logs") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = []
        for line in response.iter_lines():
            lines.append(line)
            if len(lines) >= 4:
                break
        body = "\n".join(lines)
        assert "event: log" in body
        assert "ligne 1" in body


# --- réglages, profils de modèle, clés nommées -------------------------------

def test_model_settings_lecture_et_ecriture(client, tmp_path):
    api, _, config = client
    model = tmp_path / "m.infernix"
    model.write_bytes(b"x")

    # Valeurs par défaut héritées de la config globale
    data = api.get("/api/model-settings", params={"path": str(model)}).json()
    assert set(data["settings"]) >= {"context_size", "ninfer_kv_dtype"}

    saved = api.put("/api/model-settings", json={
        "path": str(model),
        "settings": {"context_size": "524288", "ninfer_kv_dtype": "k8v4"}})
    assert saved.status_code == 200
    assert saved.json()["settings"]["context_size"] == 524288
    assert config.get_model_settings(str(model))["ninfer_kv_dtype"] == "k8v4"


def test_model_settings_valeur_invalide_422(client, tmp_path):
    api, _, _ = client
    model = tmp_path / "m.infernix"
    model.write_bytes(b"x")
    bad = api.put("/api/model-settings", json={
        "path": str(model), "settings": {"context_size": "beaucoup"}})
    assert bad.status_code == 422
    assert "entier" in bad.json()["detail"]


def test_model_settings_cle_inconnue_ignoree(client, tmp_path):
    api, _, config = client
    model = tmp_path / "m.infernix"
    model.write_bytes(b"x")
    api.put("/api/model-settings", json={
        "path": str(model), "settings": {"cle_bidon": "1", "ninfer_vision": False}})
    stored = config.get_model_settings(str(model))
    assert "cle_bidon" not in stored
    assert stored["ninfer_vision"] is False


def test_settings_globaux_masquent_le_mot_de_passe(tmp_path):
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path),
                                                  "web_password": "secret"})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="127.0.0.1")
    api = TestClient(app)

    # Définir un mot de passe ferme l'API : c'est le comportement voulu.
    assert api.get("/api/settings").status_code == 401
    api.post("/login", data={"password": "secret"}, follow_redirects=False)

    data = api.get("/api/settings").json()
    assert data["web_password"] != "secret"        # jamais renvoyé en clair
    assert data["web_password_set"] is True

    # Un envoi vide ne doit pas effacer le mot de passe existant
    api.put("/api/settings", json={"web_password": ""})
    assert config._global["web_password"] == "secret"

    api.put("/api/settings", json={"web_password": "nouveau"})
    assert config._global["web_password"] == "nouveau"


def test_cles_nommees_cycle_complet(tmp_path):
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="127.0.0.1")
    api = TestClient(app)

    created = api.post("/api/keys", json={"name": "VS Code"}).json()
    key = created["entry"]["key"]
    key_id = created["entry"]["id"]
    assert key.startswith("sk-")

    listing = api.get("/api/keys").json()["keys"]
    assert listing[0]["name"] == "VS Code"
    assert "key" not in listing[0]           # jamais la clé en clair dans la liste
    assert listing[0]["masked"].endswith(key[-4:])

    assert api.post(f"/api/keys/{key_id}/toggle", json={}).json()["enabled"] is False
    assert api.delete(f"/api/keys/{key_id}").status_code == 200
    assert api.get("/api/keys").json()["keys"] == []


def test_activer_les_cles_nommees(tmp_path):
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="127.0.0.1")
    api = TestClient(app)
    assert api.post("/api/keys/enabled", json={"enabled": True}).json()["enabled"] is True
    assert api.get("/api/keys").json()["enabled"] is True


def test_session_survit_a_un_redemarrage(tmp_path):
    """Le cookie doit rester valide sans état serveur (service redémarré)."""
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    global_values = {"models_path": str(tmp_path), "web_password": "secret"}

    def build():
        config = FakeConfig(instances, global_values=dict(global_values))
        app = create_app(config=config,
                         server_manager=FakeManager({"5": FakeController()}),
                         bind_host="0.0.0.0")
        return TestClient(app)

    first = build()
    first.post("/login", data={"password": "secret"}, follow_redirects=False)
    cookie = first.cookies.get("rocmfp4_session")
    assert cookie

    # Nouveau processus : plus aucune session en mémoire
    second = build()
    second.cookies.set("rocmfp4_session", cookie)
    assert second.get("/api/status").status_code == 200


def test_session_invalidee_par_changement_de_mot_de_passe(tmp_path):
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={
        "models_path": str(tmp_path), "web_password": "ancien"})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="0.0.0.0")
    api = TestClient(app)
    api.post("/login", data={"password": "ancien"}, follow_redirects=False)
    assert api.get("/api/status").status_code == 200

    config._global["web_password"] = "nouveau"
    assert api.get("/api/status").status_code == 401


def test_libelle_court_d_instance(tmp_path):
    """Le libellé doit garder le numéro et éviter « Instance N (…) »."""
    instances = {
        "1": {"name": "Instance 1 (Qwen3.8 27B Uncensored)", "port": 1412,
              "last_model": str(tmp_path / "m.ninfer")},
        "5": {"name": "Instance 5 (Qwen4 35B OpenUncensored Infernix)", "port": 1414,
              "last_model": str(tmp_path / "m.infernix")},
    }
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    app = create_app(config=config,
                     server_manager=FakeManager({k: FakeController(k) for k in instances}),
                     bind_host="127.0.0.1")
    api = TestClient(app)
    labels = {i["id"]: i["label"] for i in api.get("/api/status").json()["instances"]}
    assert labels["1"].startswith("1 · ")
    assert "Instance 1" not in labels["1"]
    assert "Qwen3.8 27B Uncensored" in labels["1"]
    assert labels["5"].startswith("5 · ")


def test_suppression_instance(tmp_path):
    instances = {i: {"name": f"Instance {i}", "port": 1412 + int(i), "last_model": "m"}
                 for i in ("1", "2")}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    manager = FakeManager({k: FakeController(k) for k in instances})
    app = create_app(config=config, server_manager=manager, bind_host="127.0.0.1")
    api = TestClient(app)

    deleted = api.delete("/api/instances/2")
    assert deleted.status_code == 200 and deleted.json()["ok"] is True
    assert api.get("/api/status").json()["instances"][0]["id"] == "1"


def test_suppression_arrete_le_moteur(tmp_path):
    instances = {i: {"name": f"Instance {i}", "port": 1412, "last_model": "m"}
                 for i in ("1", "2")}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    controller = FakeController("2", running=True)
    manager = FakeManager({"1": FakeController("1"), "2": controller})
    app = create_app(config=config, server_manager=manager, bind_host="127.0.0.1")
    api = TestClient(app)

    result = api.delete("/api/instances/2")
    assert result.status_code == 200
    assert result.json()["stopped"] is True
    assert controller.stopped == 1


def test_derniere_instance_non_supprimable(tmp_path):
    instances = {"1": {"name": "Instance 1", "port": 1412, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    app = create_app(config=config, server_manager=FakeManager({"1": FakeController()}),
                     bind_host="127.0.0.1")
    api = TestClient(app)
    refused = api.delete("/api/instances/1")
    assert refused.status_code == 409
    assert "dernière" in refused.json()["detail"]


def test_ajout_instance(tmp_path):
    instances = {"1": {"name": "Instance 1", "port": 1412, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    added = []

    class AddingManager(FakeManager):
        def add_instance(self):
            new_id = str(len(self._controllers) + 1)
            self._controllers[new_id] = FakeController(new_id)
            added.append(new_id)
            return new_id

    manager = AddingManager({"1": FakeController("1")})
    app = create_app(config=config, server_manager=manager, bind_host="127.0.0.1")
    api = TestClient(app)
    created = api.post("/api/instances", json={})
    assert created.status_code == 200 and created.json()["ok"] is True
    assert created.json()["id"] in manager.ids()


def _server_html(config, manager) -> str:
    app = create_app(config=config, server_manager=manager, bind_host="127.0.0.1")
    return TestClient(app).get("/server").text


def test_endpoint_toujours_en_url_reseau(tmp_path):
    """La carte API affiche l'adresse réseau, sans avertissement loopback."""
    instances = {"5": {"name": "Instance 5", "port": 1414, "last_model": "m",
                       "host": "0.0.0.0"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    html = _server_html(config, FakeManager({"5": FakeController()}))
    assert "127.0.0.1:1414/v1/chat/completions" not in html
    assert "/v1/chat/completions" in html
    assert "boucle locale" not in html


def test_carte_api_signale_la_cle_nommee(tmp_path):
    instances = {"5": {"name": "Instance 5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path),
                                                  "api_keys_enabled": True})
    from src.core.api_keys import ApiKeyStore
    ApiKeyStore(config).add("VS Code")

    html = _server_html(config, FakeManager({"5": FakeController()}))
    assert 'class="pill key"' in html          # étiquette sur l'endpoint protégé
    assert "Bearer" in html


def test_carte_api_sans_cle_n_affiche_aucune_etiquette(tmp_path):
    instances = {"5": {"name": "Instance 5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    html = _server_html(config, FakeManager({"5": FakeController()}))
    assert 'class="pill key"' not in html      # aucune étiquette
    assert "libre" in html                     # /health reste ouvert


def test_carte_api_signale_la_cle_du_moteur(tmp_path):
    instances = {"5": {"name": "Instance 5", "port": 1414, "last_model": "m",
                       "api_key_enabled": True, "api_key": "secret-moteur"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    html = _server_html(config, FakeManager({"5": FakeController()}))
    assert "propre clé" in html


def test_cles_valables_pour_tous_les_modeles_et_instances(tmp_path):
    """Une clé nommée ne doit jamais dépendre du modèle ni de l'instance.

    C'est la promesse de l'onglet : changer de modèle ne doit pas obliger à
    régénérer les clés des clients (VS Code, Open WebUI, téléphone).
    """
    from src.core.api_keys import ApiKeyStore

    instances = {
        "3": {"name": "Instance 3", "port": 1414, "last_model": str(tmp_path / "a.infernix")},
        "5": {"name": "Instance 5", "port": 1414, "last_model": str(tmp_path / "b.ninfer")},
    }
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    store = ApiKeyStore(config)
    store.set_enabled(True)
    entry = store.add("VS Code")

    # Stockée à la racine, jamais dans une instance ni un profil de modèle
    assert config.get("api_keys")
    assert not any("api_keys" in inst for inst in config._instances.values())

    # La même clé vaut pour une autre instance et après un changement de modèle
    config.set_instance_value("5", "last_model", str(tmp_path / "autre.gguf"))
    assert ApiKeyStore(config).authenticate(entry["key"])["name"] == "VS Code"

    # Et une clé révoquée est refusée partout
    store.update(entry["id"], enabled=False)
    assert ApiKeyStore(config).authenticate(entry["key"]) is None


# --- assistant : outils -----------------------------------------------------

def test_outils_refusent_les_commandes_destructrices(tmp_path):
    from src.web.chat import execute_tool
    context = {"config": FakeConfig({}, global_values={"chat_commands": True}),
               "manager": FakeManager({}), "roots": [tmp_path]}
    for command in ("rm -rf /", "mkfs.ext4 /dev/sda1", "shutdown -h now",
                    "dd if=/dev/zero of=/dev/sda"):
        result = execute_tool("run_command", {"command": command, "cwd": str(tmp_path)},
                              context)
        assert result.startswith("Refusé"), (command, result)


def test_outils_executent_dans_les_racines(tmp_path):
    from src.web.chat import execute_tool
    context = {"config": FakeConfig({}, global_values={}),
               "manager": FakeManager({}), "roots": [tmp_path]}
    ok = execute_tool("run_command", {"command": "echo bonjour", "cwd": str(tmp_path)},
                      context)
    assert "code: 0" in ok and "bonjour" in ok


def test_outils_refusent_hors_racine(tmp_path):
    from src.web.chat import execute_tool
    context = {"config": FakeConfig({}, global_values={}),
               "manager": FakeManager({}), "roots": [tmp_path]}
    result = execute_tool("run_command", {"command": "ls", "cwd": "/etc"}, context)
    assert result.startswith("Erreur")
    assert execute_tool("read_file", {"path": "/etc/shadow"}, context).startswith("Erreur")


def test_outils_desactives_par_reglage(tmp_path):
    from src.web.chat import execute_tool
    context = {"config": FakeConfig({}, global_values={"chat_commands": False}),
               "manager": FakeManager({}), "roots": [tmp_path]}
    result = execute_tool("run_command", {"command": "echo x", "cwd": str(tmp_path)},
                          context)
    assert "désactivée" in result


def test_outil_server_status(tmp_path):
    from src.web.chat import execute_tool
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={})
    controller = FakeController("5", running=True)
    context = {"config": config, "manager": FakeManager({"5": controller}),
               "roots": [tmp_path]}
    data = json.loads(execute_tool("server_status", {}, context))
    assert data[0]["instance"] == "5"
    assert data[0]["en_marche"] is True


def test_ajout_du_clavier_port(tmp_path):
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={"models_path": str(tmp_path)})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="127.0.0.1")
    api = TestClient(app)
    assert api.post("/api/instances/5/port", json={"port": 1500}).json()["port"] == 1500
    assert config.instance_value("5", "port") == 1500
    # doublon accepté (plusieurs instances sur le même port)
    assert api.post("/api/instances/5/port", json={"port": 1500}).status_code == 200
    assert api.post("/api/instances/5/port", json={"port": 80}).status_code == 422
    assert api.post("/api/instances/5/port", json={"port": "abc"}).status_code == 422


def test_chat_conserve_les_espaces_des_jetons(tmp_path, monkeypatch):
    """Un jeton peut commencer par une espace : le cadre SSE doit la garder."""
    import src.web.chat as chat_tools
    events = [("token", " bonjour"), ("token", " à toi"), ("notice", "fin"), ("done", None)]

    def fake_run(config, manager, payload, emit):
        for kind, data in events:
            emit(kind, data)

    monkeypatch.setattr(chat_tools, "run_agent", fake_run)
    instances = {"5": {"name": "I5", "port": 1414, "last_model": "m"}}
    config = FakeConfig(instances, global_values={})
    app = create_app(config=config, server_manager=FakeManager({"5": FakeController()}),
                     bind_host="127.0.0.1")
    body = TestClient(app).post("/api/chat", json={"instance": "5", "messages": []}).text

    frames = {}
    for event, data in zip(
            [l[7:] for l in body.splitlines() if l.startswith("event:")],
            [json.loads(l[5:]) for l in body.splitlines() if l.startswith("data:")]):
        frames.setdefault(event, []).append(data)
    assert frames["token"] == [" bonjour", " à toi"]
    assert frames["notice"] == ["fin"]
