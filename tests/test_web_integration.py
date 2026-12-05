"""Test d'intégration : vrai moteur via l'API web.

Marqué ``slow`` : il démarre réellement le moteur de l'instance 5, attend
qu'il réponde, vérifie le flux SSE puis l'arrête. À lancer explicitement :

    INFERNIX_IT=1 venv/bin/python -m pytest tests/test_web_integration.py -v

Sans la variable d'environnement, le module est ignoré — la suite rapide ne
dépend jamais d'un GPU.
"""

import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.utils.config import Config
from src.web.app import create_app

pytestmark = pytest.mark.skipif(
    os.environ.get("INFERNIX_IT") != "1",
    reason="test d'intégration : INFERNIX_IT=1 pour l'exécuter",
)

INSTANCE = os.environ.get("INFERNIX_IT_INSTANCE", "5")


@pytest.fixture(scope="module")
def live_client():
    config = Config()
    app = create_app(config, bind_host="127.0.0.1")
    client = TestClient(app)
    # Dès qu'un mot de passe est configuré (cas normal : interface exposée au
    # LAN), l'API exige une session : on la crée ici comme le ferait un client.
    password = str(config.get("web_password", "") or "")
    if password:
        response = client.post("/login", data={"password": password},
                               follow_redirects=False)
        assert response.status_code == 303, response.text
        assert "rocmfp4_session" in response.cookies or "rocmfp4_session" in \
            client.cookies, "session non créée"
    return client, config


def _wait_health(port: int, timeout: float = 120.0) -> bool:
    import requests
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(f"http://127.0.0.1:{port}/health", timeout=2).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def test_cycle_complet_du_moteur(live_client):
    api, config = live_client
    port = int(config.instance_value(INSTANCE, "port", 1414))

    before = api.get("/api/status").json()
    already = next((i for i in before["instances"] if i["id"] == INSTANCE), {})
    if already.get("running"):
        api.post(f"/api/instances/{INSTANCE}/stop", json={})
        time.sleep(5)

    started = api.post(f"/api/instances/{INSTANCE}/start", json={})
    assert started.status_code == 200, started.text
    assert _wait_health(port), "le moteur n'a pas répondu sur /health"

    status = api.get("/api/status").json()
    current = next(i for i in status["instances"] if i["id"] == INSTANCE)
    assert current["running"] is True
    assert current["pid"]

    # Les logs doivent arriver par SSE (au moins une ligne réelle)
    with api.stream("GET", f"/api/instances/{INSTANCE}/logs") as response:
        assert response.status_code == 200
        lines = []
        for line in response.iter_lines():
            if line:
                lines.append(line)
            if len(lines) > 20:
                break
        assert any("event: log" in line for line in lines)

    stopped = api.post(f"/api/instances/{INSTANCE}/stop", json={})
    assert stopped.status_code == 200
    time.sleep(5)
    after = api.get("/api/status").json()
    assert next(i for i in after["instances"] if i["id"] == INSTANCE)["running"] is False
