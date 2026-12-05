#!/usr/bin/env bash
# ============================================================================
#  Amélioration "Vision" — inversion des ports (proxy sur port public)
#  Ne touche AUCUN processus du serveur (aucun kill, aucun restart).
#  Usage :  bash scripts/apply_vision_compression.sh
# ============================================================================
set -euo pipefail
cd "$(dirname "$0")/.."

PY="venv/bin/python"

echo "==> 1/3  Backup des fichiers modifiés (dossier ./backups/vision-<date>)"
STAMP="$(date +%Y%m%d-%H%M%S)"
BK="backups/vision-$STAMP"
mkdir -p "$BK"
for f in \
  src/core/responses_adapter.py \
  src/core/server_controller.py \
  src/ui/config_tab.py \
  src/utils/config.py \
  config/default_settings.json \
  requirements.txt
do
  if [ -f "$f" ]; then
    dest="$BK/$(echo "$f" | tr '/' '__')"
    cp -p "$f" "$dest"
    echo "    sauvegardé : $f -> $dest"
  fi
done
echo "    Backup -> $BK/"

echo "==> 2/3  Installation de Pillow dans le venv (si absent)"
if "$PY" -c "import PIL" 2>/dev/null; then
  echo "    Pillow déjà présent ($( "$PY" -c "import PIL; print(PIL.__version__)" ))"
else
  "$PY" -m pip install "Pillow>=10.0.0"
  echo "    Pillow installé : $( "$PY" -c "import PIL; print(PIL.__version__)" )"
fi

echo "==> 3/3  Validation de la compression"
"$PY" scripts/test_vision_compression.py

echo
echo "✅ Terminé."
echo
echo "   NOUVELLE ARCHITECTURE DES PORTS (instance 1) :"
echo "     - 1412 (port public, clients)  → PROXY (compression images)"
echo "     - 1413 (port interne)          → backend modèle (ninfer/llama)"
echo
echo "   ⚠️  Migration : le backend ninfer tourne encore sur 1412."
echo "   Procédure (à faire TOI, pour ne pas interrompre le serveur) :"
echo "     1. Arrêter ninfer-serve sur 1412 (depuis l'UI : Stop instance 1,"
echo "        OU kill le PID ninfer-serve — il redémarrera sur 1413)."
echo "     2. Redémarrer le manager (relance src/main.py)."
echo "     3. Relancer l'instance 1 depuis l'UI : ninfer démarre sur 1413,"
echo "        le proxy écoute sur 1412 et compresse les images."
echo
echo "   - Les clients (Open WebUI, etc.) NE CHANGENT RIEN : ils restent"
echo "     pointés sur 1412, et passent désormais par le proxy."
echo "   - Réglages compression : Configuration -> 'Vision (images)'"
echo "     (défauts 1024 px / 85 %). Désactivation : 'Max image size' = 0."
