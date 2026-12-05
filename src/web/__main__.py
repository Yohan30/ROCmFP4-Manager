"""Lancement du backend web (API + front).

    python -m src.web                 # 127.0.0.1:8760 (local, sans mot de passe)
    python -m src.web --host 0.0.0.0  # accessible sur le réseau (mot de passe requis)

L'hôte et le port se règlent aussi dans la config (`web_host`, `web_port`).
"""

import argparse

import uvicorn

from src.utils.config import Config
from src.web.app import create_app


def main(argv=None):
    parser = argparse.ArgumentParser(description="ROCmFP4 Manager — backend web")
    parser.add_argument("--host", default=None, help="adresse d'écoute")
    parser.add_argument("--port", type=int, default=None, help="port d'écoute")
    args = parser.parse_args(argv)

    config = Config()
    host = args.host or str(config.get("web_host", "127.0.0.1"))
    port = args.port or int(config.get("web_port", 8760))

    app = create_app(config, bind_host=host)
    uvicorn.run(
        app, host=host, port=port, log_level="info",
        # Les flux SSE (logs, statut) restent ouverts : sans cette borne,
        # uvicorn attend indéfiniment à l'arrêt et systemd finit par tuer le
        # processus (SIGABRT, core dump) à chaque redémarrage.
        timeout_graceful_shutdown=4,
    )


if __name__ == "__main__":
    main()
