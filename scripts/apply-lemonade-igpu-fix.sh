#!/usr/bin/env bash
# ============================================================================
#  Fix B — Le 9B (et tout modèle llama.cpp de Lemonade) ne touche plus la 5090
#
#  Installe le wrapper corrigé qui masque le NVIDIA au backend Vulkan de
#  llama.cpp (GGML_VK_VISIBLE_DEVICES=1). Résultat : les modèles Lemonade
#  repartent sur l'iGPU Strix (124 Go) et libèrent la VRAM de la 5090 pour
#  NInfer — c'était l'intention d'origine du wrapper.
#
#  Backup automatique de la copie installée avant remplacement.
#  Ne touche à AUCUN modèle chargé (l'option de déchargement est proposée
#  explicitement, jamais imposée).
#
#  Usage : bash scripts/apply-lemonade-igpu-fix.sh
# ============================================================================
set -euo pipefail
cd "$(dirname "$0")/.."

SRC="scripts/lemonade-vulkan-strix-wrapper.sh"
DEST_DIR="$HOME/.local/share/lemonade"
DEST="$DEST_DIR/llama-server-vulkan-strix"
REAL_BIN="$HOME/Modeles/bin/llamacpp/vulkan/llama-server"

echo "==> 1/4  Verification des sources"
[ -f "$SRC" ] || { echo "ERREUR: $SRC introuvable"; exit 1; }
[ -x "$REAL_BIN" ] || { echo "ERREUR: binaire llama-server introuvable ($REAL_BIN)"; exit 1; }
echo "    OK"

echo "==> 2/4  Backup de la copie installée"
mkdir -p "$DEST_DIR"
STAMP="$(date +%Y%m%d-%H%M%S)"
BK="$DEST_DIR/llama-server-vulkan-strix.bak-$STAMP"
if [ -f "$DEST" ]; then
  cp -p "$DEST" "$BK"
  echo "    sauvegardé : $DEST -> $BK"
else
  echo "    (aucune copie installée — premier déploiement)"
fi

echo "==> 3/4  Installation du wrapper corrigé"
cp -p "$SRC" "$DEST"
chmod +x "$DEST"
echo "    installé : $DEST"

echo "==> 4/4  Verification (devices vus par llama.cpp via le wrapper)"
echo "    Attendu : SEUL l'iGPU (AMD Radeon 8060S), plus de RTX 5090."
"$DEST" --list-devices 2>&1 | head -5

echo
echo "✅ Wrapper en place."
echo
echo "   Le masquage prend effet au PROCHAIN chargement d'un modèle Lemonade."
echo
echo "   Pour libérer les ~1,7 Go de la 5090 MAINTENANT, deux options :"
echo "     a) Décharger le 9B (il repartira sur l'iGPU au prochain usage) :"
echo "          lemonade unload Qwen3.5-9B-MTP-GGUF"
echo "     b) Redémarrer le service lemond (nécessite sudo, recharge à froid)."
echo
echo "   Côté NInfer : les buffers média restent aux défauts moteur (1024/2048 MiB)."
echo "   Grâce à la 5090 libérée par ce fix, la vision dispose de ~31 Go — rien"
echo "   à réduire. (Réglables si besoin : Config → NInfer → Media cache/live MiB.)"
echo "   Redémarre le manager puis relance l'instance 1 avec la vision."
