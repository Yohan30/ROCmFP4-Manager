#!/bin/bash
# Ouvre la fenêtre native de l'interface web (et démarre le backend au besoin).
#
#   ./start-web.sh                       # fenêtre sur le backend local
#   ./start-web.sh --url http://autre:8760
#
# Le backend (moteurs + interface) est un service utilisateur : fermer la
# fenêtre ne l'arrête pas. Une seule fenêtre à la fois (verrou géré par
# src/web/desktop.py). Voir docs/web-migration.md.
set -u
cd "$(dirname "$0")"

PY=./venv/bin/python
[ -x "$PY" ] || PY=python3

if ! systemctl --user is-active --quiet rocmfp4-web.service; then
    echo "Démarrage du backend (rocmfp4-web)…"
    systemctl --user start rocmfp4-web.service || true
fi

exec "$PY" -m src.web.desktop "$@"
