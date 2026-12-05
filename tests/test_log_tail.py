"""Suivi du fichier de log d'un moteur adopté.

Un moteur lancé hors du manager n'a pas de pipe stdout : sans ce suivi,
l'instance affiche « running » mais son journal reste vide. Le test vérifie
l'amorçage (les lignes déjà écrites) puis l'arrivée des nouvelles lignes.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.core.server_controller import ServerController


class MiniConfig:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def instance_value(self, iid, key, default=None):
        return self.values.get((iid, key), default)

    def set_instance_value(self, iid, key, value):
        self.values[(iid, key)] = value

    def save(self):
        pass

    def display_model_name(self, path):
        return Path(path).name if path else ""

    def get_model_setting(self, path, key, default=None):
        return self.values.get(key, default)

    def get_model_settings(self, path):
        return {}

    def is_halogen_model(self, path):
        return False

    def is_ninfer_model(self, path):
        return True

    def is_infernix_engine(self, path):
        return True


def _wait(condition, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_amorcage_puis_nouvelles_lignes(tmp_path):
    log_file = tmp_path / "ninfer-9.log"
    log_file.write_text(
        "2026-12-05 18:59:15 INFO  engine ready | total 8.0s\n"
        "2026-12-05 18:59:15 INFO  capacity | 1,048,640 tokens (k4v2 KV)\n",
        encoding="utf-8")

    controller = ServerController(MiniConfig(), "9")
    controller._running = True
    controller._monitor_log_file(log_file)

    assert _wait(lambda: len(controller.logs) >= 2), controller.logs
    assert any("capacity" in line for line in controller.logs)

    # Une ligne ajoutée après coup doit remonter d'elle-même
    with open(log_file, "a", encoding="utf-8") as handle:
        handle.write("2026-12-05 19:00:00 INFO  decode | 472.8 tok/s\n")

    assert _wait(lambda: any("472.8" in line for line in controller.logs)), controller.logs
    # Et la métrique doit être extraite de la ligne
    assert controller.tokens_per_sec == 472.8

    controller._running = False


def test_fichier_absent_ne_plante_pas(tmp_path):
    controller = ServerController(MiniConfig(), "9")
    controller._running = True
    controller._monitor_log_file(tmp_path / "inexistant.log")
    time.sleep(0.3)
    assert controller.logs == []
    controller._running = False
