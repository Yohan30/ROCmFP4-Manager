#!/usr/bin/env bash
# ============================================================================
#  Vérifie la disposition des ports de l'instance 1
#  Attendu (architecture normale) :
#    1412 = BACKEND  (ninfer / llama-server — c'est ce que voient les clients)
#    1413 = PROXY    (adaptateur, compression des images)
#  Lecture seule : ne modifie/arrête AUCUN processus.
#  Usage : bash scripts/check-instance1-ports.sh
# ============================================================================
set -u

echo "=== Ports 1412 (backend attendu) / 1413 (proxy attendu) ==="
ss -tlnp 2>/dev/null | grep -E ":1412|:1413" || echo "  aucun des deux n'écoute"

echo
echo "=== Processus backend (ninfer / llama-server) ==="
ps -eo pid,rss,lstart,cmd 2>/dev/null | grep -iE "ninfer-serve|llama-server" | grep -v grep \
  | awk '{printf "  PID %s  RSS %.1f Go  %s\n", $1, $2/1048576, $NF}'

echo
echo "=== Mémoire VRAM RTX 5090 ==="
nvidia-smi --query-gpu=memory.used,memory.free --format=csv,noheader 2>/dev/null \
  | awk -F',' '{printf "  utilisé %s / libre %s\n", $1, $2}' || echo "  nvidia-smi indisponible"

echo
echo "=== Interprétation ==="
B=$(ss -tln 2>/dev/null | grep -c ":1412")
P=$(ss -tln 2>/dev/null | grep -c ":1413")
[ "$B" -gt 0 ] && echo "  ✔ backend présent sur 1412" || echo "  ✘ rien sur 1412 (backend non démarré)"
[ "$P" -gt 0 ] && echo "  ✔ proxy présent sur 1413"    || echo "  ✘ rien sur 1413 (proxy non démarré)"
echo
echo "  Rappel : un seul backend doit tourner (pas de doublon ninfer)"
echo "  pour éviter le conflit de VRAM sur la 5090."
