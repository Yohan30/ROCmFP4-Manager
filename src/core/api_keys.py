"""Clés API nommées, globales à l'application.

Le moteur (`infernix-serve`, `llama-server`) n'accepte qu'une seule clé
(`--api-key`) et n'a aucune notion de nom. Pour donner à plusieurs clients —
VS Code, Open WebUI, un téléphone — des clés distinctes, nommées et révocables
indépendamment, la validation se fait dans l'adaptateur Responses (port du
serveur + 1) : il compare le jeton reçu à cette liste, puis relaie la requête
vers le moteur avec la clé interne de celui-ci.

La liste est **globale** : elle ne dépend ni de l'instance ni du modèle, donc
changer de modèle ne demande jamais de régénérer les clés.
"""

import secrets
import time
from typing import Optional

CONFIG_KEYS = "api_keys"
CONFIG_ENABLED = "api_keys_enabled"

KEY_PREFIX = "sk-"


def generate_key() -> str:
    """Nouvelle clé, au format des API OpenAI (sk- + 32 caractères hex)."""
    return KEY_PREFIX + secrets.token_hex(16)


class ApiKeyStore:
    """Lecture/écriture des clés nommées dans la config globale."""

    def __init__(self, config):
        self.config = config
        # Dernière utilisation : gardée en mémoire seulement, sinon chaque
        # requête réécrirait settings.json.
        self._last_used: dict[str, float] = {}

    # -- état global ------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.config.get(CONFIG_ENABLED, False))

    def set_enabled(self, value: bool):
        self.config.set(CONFIG_ENABLED, bool(value))
        self.config.save()

    @property
    def enforcing(self) -> bool:
        """Vrai si l'adaptateur doit exiger une clé nommée."""
        return self.enabled and bool(self.active_keys())

    def keys(self) -> list:
        raw = self.config.get(CONFIG_KEYS, [])
        if not isinstance(raw, list):
            return []
        return [k for k in raw if isinstance(k, dict) and k.get("key")]

    def active_keys(self) -> list:
        return [k for k in self.keys() if k.get("enabled", True)]

    def _write(self, keys: list):
        self.config.set(CONFIG_KEYS, keys)
        self.config.save()

    # -- opérations -------------------------------------------------------
    def add(self, name: str) -> dict:
        entry = {
            "id": secrets.token_hex(4),
            "name": (name or "clé").strip()[:60],
            "key": generate_key(),
            "created": time.strftime("%Y-%m-%d %H:%M"),
            "enabled": True,
        }
        keys = self.keys()
        keys.append(entry)
        self._write(keys)
        return entry

    def update(self, key_id: str, **fields):
        keys = self.keys()
        changed = False
        for entry in keys:
            if entry.get("id") == key_id:
                for name, value in fields.items():
                    if name in ("name", "enabled", "key"):
                        entry[name] = value
                        changed = True
        if changed:
            self._write(keys)

    def remove(self, key_id: str):
        self._write([k for k in self.keys() if k.get("id") != key_id])
        self._last_used.pop(key_id, None)

    # -- validation -------------------------------------------------------
    def authenticate(self, token: str) -> Optional[dict]:
        """Retourne l'entrée correspondant au jeton, ou None."""
        if not token or not self.enabled:
            return None
        token = token.strip()
        for entry in self.active_keys():
            if secrets.compare_digest(str(entry.get("key", "")), token):
                return entry
        return None

    def touch(self, key_id: str):
        self._last_used[key_id] = time.time()

    def last_used(self, key_id: str) -> float:
        return self._last_used.get(key_id, 0.0)
