#!/usr/bin/env bash
# start-instance-1.sh — Relance l'instance 1 (port 1412) avec la commande sauvegardée.
#
# Usage : bash scripts/start-instance-1.sh
# La commande d'origine est lue depuis /tmp/instance1-cmd.txt
# (créée par stop-instance-1.sh ou par test-swift-gzenz.sh).
# Si le fichier n'existe pas, la commande nicefox de référence est utilisée.
set -u
PORT=1412
CMD_FILE=/tmp/instance1-cmd.txt
FALLBACK="$HOME/ninfer-nicefox/build/apps/ninfer-serve $HOME/ninfer-nicefox/models/Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer --host 0.0.0.0 --port $PORT --max-context 262144 --model-id qwen3.8-27b-swift --kv-capacity auto --kv-dtype nvfp4 --max-concurrency 4 --spec mtp --draft-tokens 4 --lm-head-draft --vision --host-kv-mib 12288 --device-state-slots 4 --host-state-slots 96 --max-pending-requests 16 --max-private-continuations 128 --max-shared-prefixes 64 --preserve-thinking --default-max-tokens 65536 --pending-timeout-ms 120000"

if [ -f "$CMD_FILE" ]; then
  CMD=$(cat "$CMD_FILE")
  echo "Utilise la commande sauvegardée : $CMD_FILE"
else
  CMD="$FALLBACK"
  echo "ATTENTION : $CMD_FILE introuvable — commande nicefox de référence utilisée."
fi

nohup bash -c "$CMD" > /tmp/instance1.log 2>&1 &
PID=$!
sleep 6
if kill -0 "$PID" 2>/dev/null && curl -s -m 3 "http://localhost:$PORT/v1/models" | grep -q "qwen3.8"; then
  echo "Instance 1 relancée (PID $PID) et répondante sur le port $PORT."
else
  echo "ATTENTION : processus lancé (PID $PID) mais pas encore confirmé."
  echo "Vérifiez : tail -20 /tmp/instance1.log  et  curl http://localhost:$PORT/v1/models"
fi
