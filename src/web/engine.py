"""Accès HTTP commun aux moteurs (NInfer, Infernix, Halogen, llama-server).

Deux particularités constatées sur cette machine :

* Infernix **valide** le champ ``model`` d'une requête chat (llama-server
  l'ignore) — il faut donc annoncer l'identifiant que le moteur publie ;
* aucun moteur n'annonce de charset dans son ``Content-Type`` : un flux SSE
  décodé par ``requests`` avec ``decode_unicode=True`` sort en ISO-8859-1
  (accents cassés). On décode donc toujours l'UTF-8 à la main.
"""

import json
from pathlib import Path

import requests


def engine_endpoint(config, instance_id: str) -> tuple[str, dict]:
    """URL de base du moteur de l'instance et en-têtes d'authentification."""
    port = int(config.instance_value(instance_id, "port", 1412))
    host = config.instance_value(instance_id, "host", "127.0.0.1") or "127.0.0.1"
    if host in ("0.0.0.0", "::", "*"):
        host = "127.0.0.1"
    headers = {"Content-Type": "application/json"}
    if (config.instance_value(instance_id, "api_key_enabled", False)
            and config.instance_value(instance_id, "api_key", "")):
        headers["Authorization"] = f"Bearer {config.instance_value(instance_id, 'api_key')}"
    return f"http://{host}:{port}", headers


def engine_model(base: str, headers: dict, config, instance_id: str) -> str:
    """Identifiant de modèle annoncé par le moteur (obligatoire dans la requête)."""
    try:
        with requests.get(f"{base}/v1/models", headers=headers, timeout=10) as response:
            if response.status_code == 200:
                data = (response.json().get("data") or [])
                if data and data[0].get("id"):
                    return data[0]["id"]
    except (requests.RequestException, ValueError):
        pass
    return Path(config.instance_value(instance_id, "last_model", "")).name or "local"


def estimate_tokens(text: str) -> int:
    """Estimation grossière (~4 caractères par jeton) pour les moteurs muets."""
    return max(1, len(text or "") // 4)


def iter_events(response):
    """Itère les objets JSON d'un flux ``text/event-stream`` chat/completions."""
    for raw in response.iter_lines(decode_unicode=False):
        if not raw:
            continue
        line = raw.decode("utf-8", "replace")
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        try:
            yield json.loads(data)
        except json.JSONDecodeError:
            continue


def server_context(base: str, headers: dict) -> int | None:
    """Contexte réel du serveur s'il est exposé par ``/v1/models``."""
    try:
        with requests.get(f"{base}/v1/models", headers=headers, timeout=5) as response:
            for model in response.json().get("data", []):
                for key in ("context_length", "max_model_len", "n_ctx"):
                    if model.get(key):
                        return int(model[key])
    except (requests.RequestException, ValueError, TypeError):
        pass
    return None
