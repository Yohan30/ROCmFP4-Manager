#!/bin/sh
# ===========================================================================
# Lemonade llamacpp (Vulkan) wrapper — BEELINK Strix Halo (Yohan)
# ---------------------------------------------------------------------------
# Restreint TOUS les chargements llamacpp Vulkan via Lemonade à l'iGPU Strix,
# et rend le RTX 5090 invisible au backend. Sur cette machine :
#
#   RTX 5090 (OCuLink, 32 Go) → réservée au moteur NInfer (l'assistant IA),
#             JAMAIS utilisée pour llama.cpp
#   iGPU Strix Halo (124 Go unifiés) → tous les modèles llama.cpp
#
# Le masquage du 5090 est indispensable : `--device` ne suffisait pas, un
# llama.cpp se retrouvait à allouer ~1,7 Go sur le 5090 et privait NInfer de
# la VRAM nécessaire à sa vision.
#
# Si Lemonade a déjà passé un device explicite (clé llamacpp_device du
# recipe dans recipe_options.json, ou --llamacpp-device en CLI), il est
# respecté tel quel : ce wrapper n'ajoute le device que quand AUCUN n'est
# présent dans la ligne de commande.
#
# Le binaire réel est celui « builtin » du paquet lemonade-server (suivi des
# upgrades RPM) : ~/Modeles/bin/llamacpp/vulkan/llama-server
#
# Installation :
#   mkdir -p ~/.local/share/lemonade
#   cp scripts/lemonade-vulkan-strix-wrapper.sh \
#      ~/.local/share/lemonade/llama-server-vulkan-strix
#   chmod +x ~/.local/share/lemonade/llama-server-vulkan-strix
#   lemonade config set llamacpp.vulkan_bin=$HOME/.local/share/lemonade/llama-server-vulkan-strix
#   systemctl --user restart lemond
#
# ⚠️ À re-vérifier après un upgrade RPM de lemonade-server : si la section
#    llamacpp de ~/Modeles/config.json est régénérée (vulkan_bin revenu à
#    "builtin"), re-appliquer la config set ci-dessus.
# ===========================================================================

# Binaire réel : le « builtin » de lemonade vit dans le dossier des modèles
# (~/Modeles/bin/llamacpp/vulkan/llama-server, suivi des upgrades RPM, ex.
# b10375). Le chemin ~/.cache/lemonade est une ancienne copie obsolète
# (symlinks cassés) → repli uniquement.
# Masque le NVIDIA (RTX 5090) au backend Vulkan de llama.cpp : le 5090 reste
# ainsi invisible et ne peut plus y allouer quoi que ce soit (poids, mmproj,
# buffers). Indices ggml-vulkan : 0 = NVIDIA, 1 = iGPU AMD
# (cf. `llama-server --list-devices`). L'iGPU devenant le seul device visible,
# il s'appelle alors « Vulkan0 ».
export GGML_VK_VISIBLE_DEVICES="${LEMONADE_VULKAN_VISIBLE_DEVICES:-1}"

DEFAULT_DEVICE="${LEMONADE_VULKAN_DEFAULT_DEVICE:-Vulkan0}"

REAL_BIN="${LEMONADE_VULKAN_BIN:-}"
if [ -z "$REAL_BIN" ]; then
    for cand in "$HOME/Modeles/bin/llamacpp/vulkan/llama-server" \
                "$HOME/.cache/lemonade/bin/llamacpp/vulkan/llama-server"; do
        if [ -x "$cand" ]; then REAL_BIN="$cand"; break; fi
    done
fi

[ -n "$REAL_BIN" ] && [ -x "$REAL_BIN" ] || {
    echo "llama-server-vulkan-strix: binaire réel introuvable (LEMONADE_VULKAN_BIN non défini ?)" >&2
    exit 127
}

# Les libs partagées du binaire builtin (libllama-common.so.0, ...) sont à
# côté de l'exécutable : prépendre le répertoire à LD_LIBRARY_PATH si le
# lancement manuel ne l'a pas déjà fait (lemond gère son propre env).
REAL_BIN_DIR=$(dirname "$REAL_BIN")
case "${LD_LIBRARY_PATH:-}" in
    "$REAL_BIN_DIR"|"$REAL_BIN_DIR:"*|*":$REAL_BIN_DIR"|*":$REAL_BIN_DIR:"*) ;;
    *) LD_LIBRARY_PATH="$REAL_BIN_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
       export LD_LIBRARY_PATH ;;
esac

# Un device explicite est déjà présent si la ligne de commande contient
# -dev / --device (forme espace ou forme --device=X).
have_device=0
for a in "$@"; do
    case "$a" in
        -dev|--device|-dev=*|--device=*) have_device=1 ;;
    esac
done

if [ "$have_device" -eq 0 ]; then
    set -- --device "$DEFAULT_DEVICE" "$@"
fi

exec "$REAL_BIN" "$@"