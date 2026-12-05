#!/usr/bin/env bash
# test-swift-gzenz.sh — Test autonome: gzenz + Swift + YaRN 2.12 (ctx 512000)
#
# Ce script:
#   1. sauvegarde la commande de l'instance 1 (port 1412)
#   2. l'arrête (y compris si le manager la relance)
#   3. lance gzenz avec le Swift + YaRN
#   4. attend le chargement, vérifie la réponse, fait un smoke test
#   5. restaure TOUJOURS l'instance 1 d'origine
#
# À lancer depuis un terminal:  bash scripts/test-swift-gzenz.sh
set -u
PORT=1412
BIN="$HOME/ninfer-gzenz/build/apps/ninfer-serve"
MODEL="$HOME/ninfer-nicefox/models/Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer"
LOG=/tmp/gzenz-swift-test.log
CMD_FILE=/tmp/instance1-cmd.txt

get_pid_on_port() {
  ss -tlnp 2>/dev/null | awk -v p=":$PORT" '$4 ~ p {print $0}' | grep -oP 'pid=\K[0-9]+' | head -1
}

echo "=== [1/5] Sauvegarde de la commande actuelle (port $PORT) ==="
if [ ! -f "$CMD_FILE" ]; then
  PID=$(get_pid_on_port)
  [ -n "$PID" ] && tr '\0' ' ' < /proc/$PID/cmdline > "$CMD_FILE"
fi
[ -f "$CMD_FILE" ] && echo "Commande sauvegardée dans $CMD_FILE" || echo "ATTENTION: pas de commande sauvegardée"

echo "=== [2/5] Arrêt de l'instance courante (et de ses relances) ==="
STOPPED=1
for i in $(seq 1 20); do
  PID=$(get_pid_on_port)
  [ -z "$PID" ] && STOPPED=0 && break
  echo "  kill PID $PID (tentative $i/20)"
  kill "$PID" 2>/dev/null
  sleep 2
done
if [ "$STOPPED" = "1" ]; then
  echo "ERREUR: le port $PORT reste occupé. Abandon sans lancer le test."
  exit 1
fi
echo "Port $PORT libéré."
sleep 3  # laisse la VRAM se libérer

echo "=== [3/5] Démarrage de gzenz + Swift + YaRN 2.12 ==="
nohup "$BIN" "$MODEL" --host 0.0.0.0 --port $PORT --model-id qwen3.8-27b-swift \
  --max-context 380000 --rope-scaling-factor 1.45 --rope-scaling-original-context 262144 \
  --kv-dtype nvfp4 --kv-capacity auto --max-concurrency 2 --spec mtp --draft-tokens 4 \
  --lm-head-draft --vision --host-kv-mib 49152 --device-state-slots 4 --host-state-slots 96 \
  --max-pending-requests 16 --max-private-continuations 128 --max-shared-prefixes 64 \
  --default-max-tokens 65536 --pending-timeout-ms 120000 > "$LOG" 2>&1 &
TEST_PID=$!
echo "Test PID $TEST_PID — log: $LOG (suivi live: tail -f $LOG)"

echo "=== [4/5] Attente du chargement (max 4 min) ==="
SUCCESS=0
for i in $(seq 1 80); do
  sleep 3
  if ! kill -0 "$TEST_PID" 2>/dev/null; then
    echo "ÉCHEC: le processus de test s'est tué pendant le chargement."
    break
  fi
  if curl -s -m 2 "http://localhost:$PORT/v1/models" | grep -q "qwen3.8"; then
    echo "OK: le modèle sert sur le port $PORT."
    echo "--- max_model_len exposé: ---"
    curl -s -m 2 "http://localhost:$PORT/v1/models" | head -c 400; echo
    echo "--- smoke test (chat) ---"
    curl -s -m 60 "http://localhost:$PORT/v1/chat/completions" \
      -H 'Content-Type: application/json' \
      -d '{"model":"qwen3.8-27b-swift","messages":[{"role":"user","content":"Dites bonjour en une phrase courte."}],"max_tokens":32}' | head -c 600
    echo
    SUCCESS=1
    break
  fi
done
if [ "$SUCCESS" = "0" ]; then
  echo "ÉCHEC: pas de réponse du modèle."
  echo "--- 25 dernières lignes du log ---"
  tail -25 "$LOG"
fi

echo "=== [5/5] Restauration de l'instance 1 d'origine ==="
kill "$TEST_PID" 2>/dev/null
for i in 1 2 3 4 5 6 7 8 9 10; do
  kill -0 "$TEST_PID" 2>/dev/null || break
  sleep 1
done
sleep 3
if [ -f "$CMD_FILE" ]; then
  nohup bash -c "$(cat "$CMD_FILE")" > /tmp/instance1.log 2>&1 &
  REST_PID=$!
  sleep 6
  if kill -0 "$REST_PID" 2>/dev/null && curl -s -m 3 "http://localhost:$PORT/v1/models" | grep -q qwen3.8; then
    echo "INSTANCE 1 RESTAURÉE (PID $REST_PID) et répondante."
  else
    echo "ATTENTION: restauration lancée (PID $REST_PID) mais pas encore confirmée."
    echo "Vérifiez: curl http://localhost:$PORT/v1/models"
  fi
else
  echo "ATTENTION: $CMD_FILE introuvable — relancez l'instance 1 via le manager."
fi

echo "=== FIN ==="
echo "Résultat test: $([ $SUCCESS = 1 ] && echo SUCCÈS || echo ÉCHEC)"
echo "Log complet: $LOG"
