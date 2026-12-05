"""Tests de la recherche HuggingFace et des benchmarks HTTP (sans réseau).

La recherche Hub et les mesures moteur sont remplacées par des doubles : on
vérifie le contrat des routes (validation, état exposé, garde-fous) et la
mécanique de suivi (journal d'événements, hub de téléchargements).
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.web import bench, hf
from src.web.app import create_app
from src.web.jobs import JobLog


class FakeController:
    def __init__(self, running=True):
        self.is_running = running
        self.logs = ["llama_model_load: kv self size [2 slots] = 4058.75 MiB"]

    def stop(self):
        self.is_running = False


class FakeManager:
    def __init__(self, controllers):
        self._controllers = controllers

    def ids(self):
        return list(self._controllers)

    def controller(self, iid):
        return self._controllers[iid]

    def any_running(self):
        return any(c.is_running for c in self._controllers.values())

    def remove_instance(self, iid):
        self._controllers.pop(iid, None)


class FakeConfig:
    def __init__(self, instances, global_values=None, models_path=""):
        self._instances = instances
        self._global = global_values or {}
        self.models_path = models_path

    def instance_ids(self):
        return list(self._instances)

    def get_instance(self, iid):
        return self._instances.setdefault(iid, {})

    def instance_value(self, iid, key, default=None):
        return self._instances.get(iid, {}).get(key, default)

    def set_instance_value(self, iid, key, value):
        self._instances.setdefault(iid, {})[key] = value

    def get(self, key, default=None):
        return self._global.get(key, default)

    def set(self, key, value):
        self._global[key] = value

    def save(self):
        self._global["saved"] = True

    def display_model_name(self, path):
        return Path(path).name if path else ""


def _client(tmp_path, running=True, global_values=None):
    instances = {"1": {"name": "Instance 1", "port": 1414,
                       "last_model": "/models/test.gguf"}}
    config = FakeConfig(instances, global_values=global_values or {},
                        models_path=str(tmp_path))
    manager = FakeManager({"1": FakeController(running)})
    return TestClient(create_app(config, manager, bind_host="127.0.0.1")), config


# --- recherche HuggingFace -------------------------------------------------

def test_recherche_normalise_et_met_en_cache(tmp_path, monkeypatch):
    calls = []

    class FakeHF:
        def search_models(self, query, limit=None):
            calls.append((query, limit))
            return [{"id": "a/b", "name": "b"}]

    monkeypatch.setattr(hf, "_hf", lambda: FakeHF())
    monkeypatch.setattr(hf, "_cache", {})
    client, _ = _client(tmp_path)
    first = client.get("/api/hf/search?q=Qwen&limit=7").json()
    second = client.get("/api/hf/search?q=qwen&limit=7").json()
    assert first["count"] == 1 and second["count"] == 1
    assert len(calls) == 1, "le second appel doit venir du cache"
    assert calls[0] == ("Qwen", 7)


def test_recherche_borne_la_limite(tmp_path, monkeypatch):
    seen = {}

    class FakeHF:
        def search_models(self, query, limit=None):
            seen["limit"] = limit
            return []

    monkeypatch.setattr(hf, "_hf", lambda: FakeHF())
    monkeypatch.setattr(hf, "_cache", {})
    client, _ = _client(tmp_path)
    client.get("/api/hf/search?q=x&limit=99999")
    assert seen["limit"] == hf.MAX_LIMIT


def test_fichiers_refuse_un_depot_invalide(tmp_path):
    client, _ = _client(tmp_path)
    response = client.get("/api/hf/files?repo=pas-un-depot")
    assert response.status_code == 400


def test_fichiers_liste_les_gguf(tmp_path, monkeypatch):
    class FakeHF:
        def get_model_info(self, repo):
            return {"id": repo, "downloads": 3, "likes": 1, "tags": ["gguf"],
                    "gguf_files": [{"filename": "a.gguf", "size": 10}]}

    monkeypatch.setattr(hf, "_hf", lambda: FakeHF())
    client, _ = _client(tmp_path)
    data = client.get("/api/hf/files?repo=a/b").json()
    assert data["gguf_files"][0]["filename"] == "a.gguf"


# --- téléchargements -------------------------------------------------------

class FakeDownloadTask:
    def __init__(self):
        self.paused = self.resumed = self.cancelled = 0

    def pause(self):
        self.paused += 1

    def resume(self):
        self.resumed += 1

    def cancel(self):
        self.cancelled += 1


class FakeModelManager:
    """Enregistre les téléchargements demandés et rejoue des événements."""

    def __init__(self):
        self.listeners = []
        self.started = []
        self.task = FakeDownloadTask()
        self.models_path = Path("/tmp")

    def add_listener(self, callback):
        self.listeners.append(callback)

    def _emit(self, event, data):
        for callback in self.listeners:
            callback(event, data)

    def download_model(self, repo_id, filename, token=None, subdir=""):
        self.started.append((repo_id, filename, subdir))
        task_id = 1000 + len(self.started)
        self._emit("download_start", {"task": task_id, "name": filename, "repo": repo_id})
        self._emit("download_progress", {"task": task_id, "name": filename,
                                        "downloaded": 50, "total": 100, "percent": 50.0})
        return task_id

    def pause_download(self, task_id):
        self.task.pause()
        self._emit("download_paused", {"task": task_id})

    def resume_download(self, task_id):
        self.task.resume()
        self._emit("download_resumed", {"task": task_id})

    def cancel_download(self, task_id):
        self.task.cancel()
        self._emit("download_cancelled", {"task": task_id})


def _hub(tmp_path):
    config = FakeConfig({}, models_path=str(tmp_path))
    manager = FakeModelManager()
    return hf.DownloadHub(config, manager=manager), manager


def test_hub_lance_et_suit_un_telechargement(tmp_path):
    hub, manager = _hub(tmp_path)
    task = hub.start("auteur/modele", "fichier.gguf", subdir="sous")
    assert manager.started == [("auteur/modele", "fichier.gguf", "sous")]
    state = hub.snapshot()[0]
    assert state["id"] == task and state["percent"] == 50.0
    assert state["state"] == "running"


def test_hub_pause_garde_l_etat_paused(tmp_path):
    hub, manager = _hub(tmp_path)
    task = hub.start("auteur/modele", "fichier.gguf")
    hub.action(task, "pause")
    assert hub.snapshot()[0]["state"] == "paused"
    assert manager.task.paused == 1
    hub.action(task, "cancel")
    assert hub.snapshot()[0]["state"] == "cancelled"


def test_hub_refuse_un_chemin_hors_racine(tmp_path):
    hub, _ = _hub(tmp_path)
    with pytest.raises(Exception):
        hub.start("auteur/modele", "f.gguf", subdir="../ailleurs")


def test_hub_accepte_les_sous_dossiers_du_depot(tmp_path):
    hub, _ = _hub(tmp_path)
    hub.start("auteur/modele", "v2/fichier.gguf")
    assert hub.snapshot()[0]["name"] == "v2/fichier.gguf"


def test_route_downloads_expose_l_etat(tmp_path, monkeypatch):
    client, _ = _client(tmp_path)
    hub = client.app.state.downloads
    fake = FakeModelManager()
    hub._manager = fake
    hub._manager.add_listener(hub._on_event)
    response = client.post("/api/downloads",
                           json={"repo": "auteur/modele", "files": ["a.gguf"],
                                 "subdir": "dossier"})
    assert response.status_code == 200
    assert response.json()["tasks"]
    data = client.get("/api/downloads").json()
    assert data["downloads"][0]["name"] == "a.gguf"
    task = data["downloads"][0]["id"]
    assert client.post(f"/api/downloads/{task}/pause").status_code == 200
    assert fake.task.paused == 1


def test_route_downloads_valide_le_depot(tmp_path):
    client, _ = _client(tmp_path)
    assert client.post("/api/downloads", json={"repo": "x", "files": ["a.gguf"]}).status_code == 400
    assert client.post("/api/downloads", json={"repo": "a/b", "files": []}).status_code == 400

# --- benchmarks ------------------------------------------------------------

def test_bench_refuse_une_instance_arretee(tmp_path):
    client, _ = _client(tmp_path, running=False)
    response = client.post("/api/bench/quick", json={"instance": "1", "sizes": [2048]})
    assert response.status_code == 409


def test_bench_refuse_une_instance_inconnue(tmp_path):
    client, _ = _client(tmp_path)
    assert client.post("/api/bench/quick", json={"instance": "9"}).status_code == 404


def test_bench_valide_les_tailles(tmp_path):
    client, _ = _client(tmp_path)
    assert client.post("/api/bench/quick",
                       json={"instance": "1", "sizes": [10]}).status_code == 422


def test_bench_stream_les_evenements(tmp_path, monkeypatch):
    """Le flux SSE relaie les événements du journal, puis se ferme."""
    started = {}

    def fake_run_quick(job, config, instance_id, base, headers, *args):
        started["sizes"] = args[0]
        job.emit("notice", "départ")
        job.emit("run", {"size": 2048, "run": 1, "prompt_tokens": 10,
                         "ttft": 0.1, "elapsed": 0.2, "prefill_tps": 100.0,
                         "completion_tokens": 8, "decode_tps": 80.0})
        job.finish()
        job.emit("done", None)

    monkeypatch.setattr(bench, "run_quick", fake_run_quick)
    client, _ = _client(tmp_path)
    response = client.post("/api/bench/quick",
                           json={"instance": "1", "sizes": [2048, 4096], "runs": 1})
    job_id = response.json()["job"]
    body = client.get(f"/api/bench/{job_id}/stream").text
    assert "event: notice" in body and "event: run" in body and "event: done" in body
    assert started["sizes"] == [2048, 4096]


def test_bench_stop_inconnu(tmp_path):
    client, _ = _client(tmp_path)
    assert client.post("/api/bench/j99/stop").status_code == 404


def test_joblog_ne_redonne_pas_les_evenements(tmp_path):
    job = JobLog()
    job.emit("a", 1)
    job.emit("b", 2)
    first = job.since(0)
    assert [event[1] for event in first] == ["a", "b"]
    assert job.since(first[-1][0]) == []
    job.emit("c", 3)
    assert [event[1] for event in job.since(first[-1][0])] == ["c"]


def test_kv_info_lit_les_logs():
    assert "4058.75 MiB" in bench.kv_info(FakeController())


def test_found_bug_detecte_la_parite():
    assert bench.found_bug("l'erreur est n % 2 == 0, il faut != pour inverser")
    assert not bench.found_bug("bonjour")


def test_build_prompt_respecte_la_taille():
    assert len(bench.build_prompt(2048)) >= 2048 * 4


# --- fenêtre native : session locale sans mot de passe ---------------------

class _AuthConfig:
    def __init__(self, password=""):
        self._values = {"web_password": password}

    def get(self, key, default=None):
        return self._values.get(key, default)


def test_jeton_local_valide_et_signature():
    from src.web.auth import AuthManager
    auth = AuthManager(_AuthConfig("secret"), bind_host="0.0.0.0")
    token = auth.issue_token()
    assert auth.valid(token)
    # Un jeton d'un autre mot de passe est refusé (la signature en dépend).
    other = AuthManager(_AuthConfig("autre"), bind_host="0.0.0.0")
    assert not other.valid(token)


def test_jeton_local_expire():
    from src.web.auth import AuthManager
    auth = AuthManager(_AuthConfig("secret"), bind_host="0.0.0.0")
    assert not auth.valid(auth.issue_token(ttl=-10))


def test_jeton_local_refuse_sans_mot_de_passe_si_expose():
    from src.web.auth import AuthManager
    with pytest.raises(RuntimeError):
        AuthManager(_AuthConfig(""), bind_host="0.0.0.0").issue_token()
    # Sur la boucle locale, pas de mot de passe = pas de session à signer.
    assert AuthManager(_AuthConfig(""), bind_host="127.0.0.1").issue_token()


def test_raccourci_de_session_pointe_vers_la_fenetre_web(tmp_path, monkeypatch):
    from src.web import desktop
    monkeypatch.setenv("HOME", str(tmp_path))
    written = desktop.install_shortcuts()
    assert len(written) == 2
    autostart = (tmp_path / ".config" / "autostart" / "rocmfp4-manager.desktop").read_text()
    assert "-m src.web.desktop" in autostart
    assert "src/main.py" not in autostart, "l'ancien manager Qt ne doit plus démarrer"
    assert "Hidden=true" not in autostart


# --- arrêt d'un moteur adopté : ne jamais stopper notre propre unité --------

def test_systemctl_uniquement_pour_une_unite_dediee(monkeypatch):
    """Un moteur hébergé par le manager ne doit jamais être arrêté via systemd.

    Il vit dans le cgroup du manager : ``systemctl --user stop`` arrêterait
    l'interface (bug du ``restart`` d'instance, et de tout client pilotant un
    moteur hébergé par le service). Seule une unité **dont le moteur est le
    processus principal** est arrêtée par systemd.
    """
    from src.utils import process_utils

    # Moteur enfant d'une autre unité (celle du manager) : MainPID != moteur.
    monkeypatch.setattr(process_utils, "user_systemd_unit",
                        lambda pid: "rocmfp4-web.service")
    monkeypatch.setattr(process_utils, "unit_main_pid", lambda unit: 999)
    assert process_utils.stop_unit_for(4242) is None, "le manager serait arrêté"

    # Unité dédiée au moteur : MainPID == moteur → arrêt par systemd.
    monkeypatch.setattr(process_utils, "user_systemd_unit",
                        lambda pid: "ninfer-27b.service")
    monkeypatch.setattr(process_utils, "unit_main_pid", lambda unit: 4242)
    assert process_utils.stop_unit_for(4242) == "ninfer-27b.service"

    # Aucune unité (processus lancé à la main) → signal.
    monkeypatch.setattr(process_utils, "user_systemd_unit", lambda pid: None)
    assert process_utils.stop_unit_for(4242) is None


def test_unit_main_pid_lit_systemd(monkeypatch):
    from src.utils import process_utils

    class Result:
        stdout = "1234\n"

    monkeypatch.setattr(process_utils.subprocess, "run", lambda *a, **k: Result())
    assert process_utils.unit_main_pid("x.service") == 1234

    class Empty:
        stdout = "0\n"

    monkeypatch.setattr(process_utils.subprocess, "run", lambda *a, **k: Empty())
    assert process_utils.unit_main_pid("x.service") is None
