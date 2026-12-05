#!/usr/bin/env bash
# Force l'arrêt de la génération en cours sur Lemonade.
#
# Lemonade n'expose pas d'endpoint "halt" : quand le bouton Stop de l'interface
# ne coupe pas le décodage, ce script tue le backend llama-server enfant de
# lemond. Le watchdog de lemond détecte la mort du backend et recharge le modèle
# (ce qui stoppe la génération, au prix d'un rechargement ~10-15 s).
#
# Usage : sudo lemonade-force-stop   (ou sans sudo si l'utilisateur peut gérer le process)

set -u

MAINPID=$(systemctl show lemond -p MainPID --value 2>/dev/null)

if [ -z "$MAINPID" ] || [ "$MAINPID" = "0" ]; then
  echo "lemond n'est pas en cours d'exécution." >&2
  exit 1
fi

KILLED=0
for p in $(pgrep -P "$MAINPID" 2>/dev/null); do
  if ps -p "$p" -o comm= 2>/dev/null | grep -qi 'llama-server'; then
    echo "Arrêt du backend llama-server (PID $p)..."
    kill "$p" 2>/dev/null
    sleep 1
    kill -9 "$p" 2>/dev/null
    KILLED=1
  fi
done

if [ "$KILLED" = "0" ]; then
  echo "Aucun backend llama-server actif (pas de génération en cours ?)."
  exit 0
fi

echo "Génération stoppée. lemond va recharger le modèle automatiquement."
