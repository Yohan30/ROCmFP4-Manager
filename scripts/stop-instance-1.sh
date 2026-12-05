#!/usr/bin/env bash
# stop-instance-1.sh — Arrête l'instance 1 (port 1412) même si le manager la relance.
#
# Usage : bash scripts/stop-instance-1.sh
# Sauvegarde la commande du processus dans /tmp/instance1-cmd.txt
# (utilisée par start-instance-1.sh pour la restauration).
set -u
PORT=1412
CMD_FILE=/tmp/instance1-cmd.txt

get_pid() { ss -tlnp 2>/dev/null | awk -v p=":$PORT" '$4 ~ p' | grep -oP 'pid=\K[0-9]+' | head -1; }

PID=$(get_pid)
if [ -z "$PID" ]; then
  echo "Aucun processus sur le port $PORT — rien à arrêter."
  exit 0
fi
if [ ! -f "$CMD_FILE" ]; then
  tr '\0' ' ' < /proc/$PID/cmdline > "$CMD_FILE"
  echo "Commande sauvegardée : $CMD_FILE"
fi

for i in 1 2 3 4 5 6 7 8 9 10; do
  PID=$(get_pid)
  [ -z "$PID" ] && break
  echo "Kill PID $PID (tentative $i/10)"
  kill "$PID" 2>/dev/null
  sleep 2
done

PID=$(get_pid)
if [ -n "$PID" ]; then
  echo "ERREUR : le port $PORT reste occupé (PID $PID). Fermez le manager puis relancez ce script."
  exit 1
fi
echo "Instance 1 arrêtée. Relance : bash scripts/start-instance-1.sh"
