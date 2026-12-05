#!/bin/bash
# =============================================================================
# stop-servers.sh — À exécuter TOI (le manager ne s'arrête pas)
#
# Arrête proprement les serveurs qui consomment la RAM/VRAM avant de lancer
# Qwen3.8-Flash-Next (~63-75 Go GTT résident) :
#   1. ninfer-serve (Swift-Qwen3.8-27B, port 1412)  → libère ~40 Go host-KV
#   2. llama-server 9B  (Vulkan, port 8001)         → libère ~10 Go
#
# Le manager adopte les serveurs au démarrage par port : les arrêter est
# sans danger. Re-lance-les ensuite avec les scripts habituels.
# =============================================================================
set -u

echo "=== RAM avant ==="
free -h | head -2
echo

# --- 1. ninfer-serve (port 1412) ---
NINFER_PID=$(ss -tlnp 2>/dev/null | awk -F: '/:1412 /{print $1}' | head -1)
NINFER_PID=$(pgrep -f "ninfer-serve" | head -1)
if [ -n "${NINFER_PID:-}" ]; then
    echo "Arrêt de ninfer-serve (PID $NINFER_PID, Swift-Qwen3.8-27B)..."
    kill "$NINFER_PID"
    for i in $(seq 1 20); do
        kill -0 "$NINFER_PID" 2>/dev/null || break
        sleep 1
    done
    if kill -0 "$NINFER_PID" 2>/dev/null; then
        echo "  → SIGKILL"
        kill -9 "$NINFER_PID"
    fi
    echo "  OK"
else
    echo "ninfer-serve : déjà arrêté"
fi

# --- 2. llama-server 9B (port 8001) ---
P8001=$(pgrep -f "llama-server.*8001" | head -1)
if [ -n "${P8001:-}" ]; then
    echo "Arrêt de llama-server 9B (PID $P8001, port 8001)..."
    kill "$P8001"
    for i in $(seq 1 15); do
        kill -0 "$P8001" 2>/dev/null || break
        sleep 1
    done
    if kill -0 "$P8001" 2>/dev/null; then
        echo "  → SIGKILL"
        kill -9 "$P8001"
    fi
    echo "  OK"
else
    echo "llama-server 9B (8001) : déjà arrêté"
fi

echo
echo "=== RAM après ==="
free -h | head -2
echo
AVAIL=$(awk '/MemAvailable/{printf "%d", $2/1024/1024}' /proc/meminfo)
echo "MemAvailable : ${AVAIL} Go"
if [ "$AVAIL" -lt 95 ]; then
    echo "⚠️  Moins de 95 Go disponibles. Le modèle a besoin de ~65-75 Go GTT."
    echo "    Ferme d'autres applications (navigateur, IDE, Docker...) et relance ce script."
    exit 1
fi
echo "✅ Prêt à lancer :  ./scripts/qwen38-flash/start-qwen38-flash.sh"
