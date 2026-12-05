"""Journal fichier de l'application.

Les moteurs écrivent leurs propres logs par instance dans
``~/.cache/rocmfp4-manager/logs/`` ; ce module tient celui de l'application
elle-même, pour les événements qui n'ont pas de processus associé : autostart,
démarrages/arrêts décidés par l'UI, erreurs de configuration. Sans lui, un
échec d'autostart ne laissait de trace qu'en mémoire et dans une popup.
"""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path.home() / ".cache" / "rocmfp4-manager" / "logs"
LOG_PATH = LOG_DIR / "app.log"

_logger = logging.getLogger("rocmfp4")
_root_ready = False


def setup(level: int = logging.INFO) -> logging.Logger:
    """Initialise le journal fichier (idempotent)."""
    global _root_ready
    if _root_ready:
        return _logger
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=3,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s  %(levelname)-7s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    _logger.setLevel(level)
    _logger.addHandler(handler)
    _logger.propagate = False
    _root_ready = True
    return _logger


def get() -> logging.Logger:
    """Journal de l'application (initialisé à la demande)."""
    return setup() if not _root_ready else _logger


def log_path() -> Path:
    return LOG_PATH
