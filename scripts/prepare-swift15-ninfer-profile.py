#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pré-enregistre le profil « Swift 1.5 Qwen3.8-27B all-NVFP4 + DFlash2 »
(artefact NInfer kaushikvira) dans le manager ROCmFP4-Manager, sur les mêmes
principes que le profil nicefox (fork co-l/ninfer). Le profil atterrit sur
l'instance 2 (port 1414) ; l'instance 1 (nicefox, 1412) est conservée telle
quelle.

Usage :
    python3 scripts/prepare-swift15-ninfer-profile.py            # applique
    python3 scripts/prepare-swift15-ninfer-profile.py --dry-run  # prévisualise

Contexte (2026-09-27) :
  Post Reddit r/LocalLLM « Swift-1.5 Qwen3.8-27B on a single RTX 5090:
  all-NVFP4 + DFlash2, full 262k context, ~160 tok/s decode »
  (https://www.reddit.com/r/LocalLLM/comments/1wplkrm/)

  Artefact : kaushikvira/Qwen3.8-27B-swift15-nvfp4full-dflash2-NInfer-v3
      qwen3_8_27b_swift15_nvfp4full-dflash2.ninfer — 19 782 447 364 octets
      (18.42 GiB), SHA-256 16f313c043c06a19f7c27d74f8259ed9d86c8cb5beed631efbb96f392b373d96
  Swift 1.5 = ukisai RL+OPD (58,5 % de thinking tokens en moins, +code/agentique).
  All-NVFP4 W4A4 (poids 18.0 GiB VRAM) + DFlash2 K=7 + MTP + vision + proposal head.

  Commande de la carte du modèle (référence) :
      ninfer-serve qwen3_8_27b_swift15_nvfp4full-dflash2.ninfer \
        --model-id Qwen3.8-27B --max-context 262144 --kv-capacity auto --kv-dtype k8v4 \
        --max-concurrency 4 --default-max-tokens 32768 --prefill-chunk 4096 \
        --temperature 0.9 --min-p 0.05 --spec dflash2 --draft-tokens 7 --lm-head-draft \
        --host-kv-mib 49152 --host-state-slots 16 --vision \
        --default-thinking-budget 16384 --preserve-thinking --image-token-budget 1280

  Équivalence manager :
    - binaire = le binaire **NInfer v3** du fork nicefox (branche v3-dev,
      ~/ninfer-nicefox-v3/build/apps/ninfer-serve) via la clé `ninfer_binary`
      (override par modèle) : l'artefact est un conteneur NInfer v3, le binaire
      nicefox v2 (`NINFER\0\x02`) ne le lit pas. Tous les flags de la carte sont
      supportés SAUF --image-token-budget (absent du fork ; optionnel).
    - --temperature 0.9 --min-p 0.05 → args avancés (champ libre).
    - --pending-timeout-ms 120000 conservé (gros prompts + évictions KV host,
      même principe que le nicefox).
    - 48 GiB de RAM pinnée (host-KV) : prévoir la machine "déchargée" avant
      le lancement final (règle absolue : le serveur 1412 courant est l'assistant,
      ne JAMAIS l'arrêter sans l'utilisateur).

Ce que le script fait sur ~/.config/rocmfp4-manager/settings.json :
  1. Sauvegarde settings.json → settings.json.bak-<timestamp>
  2. model_settings["qwen3_8_27b_swift15_nvfp4full-dflash2.ninfer"] :
     profil complet (binaire NInfer v3, ctx 262144, k8v4, C=4, dflash2 K=7,
     host-kv 48 Go, host-state 16, vision, thinking budget 16384).
  3. model_advanced_args : échantillonnage de la carte + pending-timeout.
  4. Instance 2 : last_model = l'artefact Swift 1.5 (prêt pour le lancement
     sur le port 1414). L'instance 1 (nicefox, 1412) est conservée telle
     quelle ; le halogen de l'instance 2 reste en alternative (sa
     model_settings n'est pas touchée).

Idempotent : relancer le script ne crée pas de doublons.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "rocmfp4-manager" / "settings.json"
MODEL_PATH = Path.home() / "ninfer-nicefox" / "models" / "qwen3.8-swift.ninfer"
MODEL_NAME = MODEL_PATH.name
# Ancien nom du fichier (avant renommage 27/09) : la clé correspondante est
# retirée de model_settings / model_advanced_args pour ne pas la laisser derrière.
OLD_MODEL_NAME = "qwen3_8_27b_swift15_nvfp4full-dflash2.ninfer"
EXPECTED_SIZE = 19_782_447_364  # 18.42 GiB (carte du modèle)
# Binaire NInfer v3 (fork nicefox, branche v3-dev) : l'artefact est un
# conteneur v3, le binaire nicefox v2 ne le lit pas.
NINFER_V3_BINARY = Path.home() / "ninfer-nicefox-v3" / "build" / "apps" / \
    "ninfer-serve"

# --- Profil du modèle (équivalent 1:1 de la commande de la carte, mapping
#     des clés ninfer_*/model_settings du manager) ---
OVERRIDES_SWIFT15 = {
    # Moteur : binaire NInfer v3 (fork nicefox, branche v3-dev).
    # L'artefact Swift 1.5 est un conteneur NInfer **v3** (`NINFER\0\x03`) ;
    # le binaire nicefox v2 (~/ninfer-nicefox, `NINFER\0\x02` + JSON directory)
    # ne le lit PAS (« artifact magic is not NInfer v2 »). On pointe donc le
    # binaire de la branche v3-dev (reader v3), construit dans ~/ninfer-nicefox-v3.
    # `ninfer_binary` = override par modèle (prioritaire sur la variante).
    "ninfer_variant": "nicefox",
    "ninfer_binary": str(NINFER_V3_BINARY),
    "ninfer_model_id": "Qwen3.8-27B",
    # Contexte 262k complet, KV k8v4 (K int8 / V fp4), pool auto.
    "context_size": 262144,
    "ninfer_kv_capacity": "auto",
    "ninfer_kv_dtype": "k8v4",
    # 4 sessions concurrentes 262k (state-slots device = C par défaut moteur).
    "ninfer_max_concurrency": 4,
    # Spéculatif DFlash2 K=7 + proposal head optimisé.
    "ninfer_spec": "dflash2",
    "ninfer_draft_tokens": 7,
    "ninfer_lm_head_draft": True,
    # Parking KV en RAM : 48 GiB pinnés, 16 slots de catalogues.
    "ninfer_host_kv_mib": 49152,
    "ninfer_host_state_slots": 16,
    "ninfer_device_state_slots": 0,   # défaut moteur = max-concurrency
    "ninfer_max_pending_requests": 0,
    "ninfer_max_private_continuations": 0,
    "ninfer_max_shared_prefixes": 0,
    # Vision + thinking.
    "ninfer_vision": True,
    "ninfer_preserve_thinking": True,
    "ninfer_default_thinking_budget": 16384,
    # Plafond de sortie + préfill (carte du modèle).
    "ninfer_default_max_tokens": 32768,
    "ninfer_prefill_chunk": 4096,
    # Extension YaRN : inactive (contexte natif 262144 suffit).
    "ninfer_rope_scaling_factor": "0.0",
    "ninfer_rope_original_context": "262144",
    "ninfer_tolerant_tool_calls": False,
    "ninfer_pending_timeout_ms": "0",  # posé dans les args avancés (120000)
    "port": 1414,  # instance 2 (le port effectif vient de l'instance)
}

# Args avancés : échantillonnage de la carte + pending-timeout (gros prompts
# + évictions KV host 21-53 s → éviter les 503 "no stream response").
NEW_ADVANCED_SWIFT15 = (
    "--temperature 0.9 --min-p 0.05 --pending-timeout-ms 120000"
)

# Base de repli si aucune entrée model_settings pré-existante (mêmes clés que
# le profil nicefox, pour que l'UI charge tous les champs).
FALLBACK_BASE = {
    "backend": "Vulkan0", "device": "auto",
    "context_size": 262144,
    "batch_size": 2048, "ubatch_size": 256, "gpu_layers": 999,
    "flash_attn": True, "no_kv_unified": False,
    "env_hsa_override_gfx": True, "env_unified_memory": True,
    "env_prepend_ld_library_path": False, "parallel": 1,
    "cache_type_k": "f16", "cache_type_v": "f16",
    "mtp_enabled": False, "mtp_ngram": False,
    "mtp_n_max": 5, "mtp_p_min": 0.75, "mtp_p_split": 0.09,
    "devices": "", "split_mode": "layer", "tensor_split": "",
    "main_gpu": 0, "mmproj_device": "",
    "ninfer_kv_capacity": "auto", "ninfer_kv_dtype": "bf16",
    "ninfer_max_concurrency": 2, "ninfer_spec": "mtp",
    "ninfer_draft_tokens": 3, "ninfer_lm_head_draft": True,
    "ninfer_vision": False, "ninfer_model_id": "",
    "ninfer_variant": "5090", "ninfer_binary": "",
    "ninfer_rope_scaling_factor": "0.0",
    "ninfer_rope_original_context": "262144",
    "ninfer_host_kv_mib": "0", "ninfer_default_max_tokens": "0",
    "ninfer_tolerant_tool_calls": False,
    "ninfer_preserve_thinking": False,
    "ninfer_device_state_slots": "0", "ninfer_host_state_slots": "0",
    "ninfer_max_pending_requests": "0",
    "ninfer_max_private_continuations": "0",
    "ninfer_max_shared_prefixes": "0", "ninfer_pending_timeout_ms": "0",
    "ninfer_default_thinking_budget": "0", "ninfer_prefill_chunk": "0",
    "port": 1412,
}


def manager_running() -> bool:
    """Le manager (src/main.py) doit être FERMÉ avant d'éditer la config.

    Détection robuste : argv contenant ``main.py`` ET (chemin absolu du repo
    dans l'argv OU cwd du process = le repo). La 2e condition est indispensable
    car le manager lancé avec un chemin relatif (``./start.sh`` →
    ``venv/bin/python src/main.py``) n'a PAS le nom du repo dans son argv,
    mais son /proc/PID/cwd pointe bien sur le repo.
    """
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().decode(errors="replace")
        except OSError:
            continue
        if "main.py" not in cmd:
            continue
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = ""
        if "ROCmFP4-Manager" in cmd or "ROCmFP4-Manager" in cwd:
            print(f"ERREUR : le manager tourne encore (pid {pid}, cwd {cwd}) : {cmd!r}")
            print("Ferme-le d'abord, puis relance ce script AVANT de redémarrer le manager.")
            return True
    return False


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    model_key = MODEL_NAME

    # --- Vérifications ---
    if not CONFIG_PATH.is_file():
        sys.exit(f"ERREUR : config introuvable : {CONFIG_PATH}")
    if not MODEL_PATH.is_file():
        if dry_run:
            print(f"NOTE (dry-run) : artefact pas encore téléchargé : {MODEL_PATH}")
        else:
            sys.exit(f"ERREUR : artefact introuvable : {MODEL_PATH}\n"
                     f"Le téléchargement est-il terminé ? (18.42 GiB, "
                     f"kaushikvira/Qwen3.8-27B-swift15-nvfp4full-dflash2-NInfer-v3)")
    elif MODEL_PATH.stat().st_size != EXPECTED_SIZE:
        print(f"ATTENTION : taille de l'artefact = {MODEL_PATH.stat().st_size} "
              f"(attendu {EXPECTED_SIZE}) — le téléchargement est-il complet ?")
    if not NINFER_V3_BINARY.is_file():
        if dry_run:
            print(f"NOTE (dry-run) : binaire v3 absent : {NINFER_V3_BINARY}")
        else:
            sys.exit(
                f"ERREUR : binaire NInfer v3 introuvable : {NINFER_V3_BINARY}\n"
                f"Build : cmake -S ~/ninfer-nicefox-v3 -B ~/ninfer-nicefox-v3/build "
                f"-G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_ARCHITECTURES=120a "
                f"-DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc "
                f"-DCMAKE_CUDA_FLAGS=\"-allow-unsupported-compiler\" puis "
                f"cmake --build ~/ninfer-nicefox-v3/build --target ninfer-serve -j")

    # --- Garde : le manager ne doit pas être ouvert (sa copie mémoire
    #     écraserait l'écriture au prochain Start/Save) ---
    if manager_running():
        if dry_run:
            print("ATTENTION (dry-run) : le manager tourne — l'application réelle serait écrasée par sa copie mémoire au prochain Start. Ferme-le avant de lancer sans --dry-run.")
        else:
            sys.exit(1)

    with open(CONFIG_PATH, encoding="utf-8") as f:
        s = json.load(f)

    ms = s.setdefault("model_settings", {})
    ma = s.setdefault("model_advanced_args", {})
    changes = []

    # --- 0. Nettoyage de l'ancienne clé (fichier renommé) ---
    if OLD_MODEL_NAME != model_key:
        for store in (ms, ma):
            if OLD_MODEL_NAME in store:
                del store[OLD_MODEL_NAME]
                changes.append(f"suppression de l'ancienne clé {OLD_MODEL_NAME!r} "
                               f"(fichier renommé en {model_key!r})")

    # --- 1. model_settings de l'artefact Swift 1.5 ---
    base = ms.get(model_key) or dict(FALLBACK_BASE)
    new_cfg = dict(base)
    new_cfg.update(OVERRIDES_SWIFT15)
    if ms.get(model_key) != new_cfg:
        ms[model_key] = new_cfg
        changes.append(
            f"model_settings[{model_key!r}] = profil Swift 1.5 "
            f"(binaire v3, ctx {new_cfg['context_size']}, KV {new_cfg['ninfer_kv_dtype']} auto, "
            f"C={new_cfg['ninfer_max_concurrency']}, {new_cfg['ninfer_spec']} "
            f"K{new_cfg['ninfer_draft_tokens']}, host-kv "
            f"{int(new_cfg['ninfer_host_kv_mib']) // 1024} Go / "
            f"{new_cfg['ninfer_host_state_slots']} slots, vision, "
            f"thinking budget {new_cfg['ninfer_default_thinking_budget']}, "
            f"port {new_cfg['port']})")

    # --- 2. model_advanced_args de l'artefact ---
    if ma.get(model_key) != NEW_ADVANCED_SWIFT15:
        ma[model_key] = NEW_ADVANCED_SWIFT15
        changes.append(f"model_advanced_args[{model_key!r}] = {NEW_ADVANCED_SWIFT15!r}")

    # --- 3. Instance 2 : artefact Swift 1.5 (lancement sur le port de
    #        l'instance 2 = 1414) ; instance 1 (nicefox) conservée telle quelle ---
    inst = s.get("instances", {})
    i2 = inst.get("2")
    if isinstance(i2, dict):
        if i2.get("last_model") != str(MODEL_PATH):
            old = i2.get("last_model", "")
            i2["last_model"] = str(MODEL_PATH)
            changes.append(
                f"instance 2 : last_model = {MODEL_PATH}\n"
                f"  (ancien : {old} — conservé en alternative, ses réglages intacts)")
    else:
        print("ATTENTION : instance 2 introuvable, ignorée.")

    if not changes:
        print("Rien à faire : la config est déjà à jour.")
        return

    print("Changements :" if not dry_run else "[DRY-RUN] Changements qui seraient faits :")
    for c in changes:
        print("  -", c)

    if dry_run:
        print("(aucun fichier modifié)")
        return

    # --- Sauvegarde + écriture atomique ---
    ts = time.strftime("%Y%m%d-%H%M%S")
    backup = CONFIG_PATH.with_name(f"settings.json.bak-{ts}")
    shutil.copy2(CONFIG_PATH, backup)
    tmp = CONFIG_PATH.with_name(f".settings.json.tmp-{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)
    print(f"\nOK : {CONFIG_PATH} mis à jour (sauvegarde : {backup.name})")
    print("Pour le lancement final (machine déchargée, le serveur nicefox 1412 "
          "arrêté par l'utilisateur) :\n"
          "  1. Redémarrer le manager (./start.sh)\n"
          "  2. Onglet Serveur → Instance 2 → Start\n"
          "  Swift 1.5 démarre sur 1414 (binaire NInfer v3, k8v4, C=4, "
          "dflash2 K7, 48 Go host-KV).")
    print("⚠️ GPU : le binaire v3 charge 18 GiB de poids sur la 5090 — le "
          "nicefox 1412 (29.6 GiB) doit être arrêté au préalable.")
    print("⚠️ RAM : le serveur réserve ~48 GiB pinnés en host-KV + l'existant "
          "(NInfer 12 GiB, apps) — libérer la machine avant le lancement.")


if __name__ == "__main__":
    main()
