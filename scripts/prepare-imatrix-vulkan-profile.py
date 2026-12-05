#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prépare le profil Qwen3.8-Flash-Next « ROCmFP4-FAST-imatrix v2 » (fork Vulkan
LaurentZuijdwijk / agentionai) dans le manager ROCmFP4-Manager, pour être
exécuté APRÈS avoir fermé le manager (la config est sur-écrite par l'app
pendant qu'elle tourne).

Usage :
    python3 scripts/prepare-imatrix-vulkan-profile.py            # applique
    python3 scripts/prepare-imatrix-vulkan-profile.py --dry-run  # prévisualise

Contexte (2026-08-30, réorientation utilisateur) :
  « rester sur Vulkan, hip est toujours moins performant » — le meilleur
  ratio qualité/budget trouvé sur HuggingFace (org agentionai) pour
  Qwen3.8-Flash-Next est la quant ROCmFP4-FAST **imatrix v2** :
      87.06 GiB, PPL 4.1062 (+2.48 % vs 4.0068 unquant)
  Elle bat AesSedai IQ3_S (107 GiB, +6.10 %) et IQ4_XS (117 GiB, +3.12 %)
  en qualité pour une taille plus petite, et est le seul quant à tenir
  100 % en mémoire unifiée (128 Go) sans sacrifier la qualité.

  Fichier retenu (vérifié par parsing du header GGUF, /tmp/agx/parse2.py) :
      agentionai/Qwen3.8-Flash-Next-ROCmFP4-FAST-imatrix-GGUF
      → Qwen3.8-Flash-Next-ROCmFP4-FAST-imatrix-v2-ple16.gguf (racine)
      = layout per-head : 16 tenseurs ple_ngram_embd.0..15 de 1.304 GiB
        → aucun tenseur > 4 GiB → OK driver Vulkan RADV sans hack.
  ⚠️ NE PAS confondre avec v2/...-imatrix-v2.gguf : même build mais table
     n-gram JOINED en un seul tenseur de 20.86 GiB (hors limite Vulkan 4 GiB).

  Runtime : le fork Vulkan local ~/ROCmFPX-profiles/qwen4exp, mis à jour le
  30/08 sur la tête de branche upstream (510155c) :
      - 510155c  vulkan: GGML_OP_TOP_K pour k > 1 workgroup
                  (fin de l'offload CPU de l'indexeur QSA)
      - 322e5cd  fix two MTP trunk crashes
      - 2049c1e  PLE on-disk / ngram history KV / MTP-only wiring
      Le patch local self_k_rot de la v1 n'est plus nécessaire : le code
      upstream gère désormais les rotations Hadamard dans qwen4exp.cpp
      (lignes ~877-941). Sauvegardes de secours du patch ancien :
      ~/ROCmFPX-profiles/qwen4exp-self_k_rot.patch + branche locale
      local/patch-799bf4d.

  ⚠️ DEVICE : cette machine a DEUX devices Vulkan :
      Vulkan0 = NVIDIA RTX 5090 (OCuLink, 32 Go) — INUTILISABLE (ROCmFP4 = AMD)
      Vulkan1 = AMD Radeon 8060S (RADV STRIX_HALO, 108 Go) — la cible
  → device = Vulkan1 (re-Detect si le matériel change).

  MTP : démarré INACTIF sur ce target. Le head 4-bit MTP-ROCmFP4-FAST est en
  décalage de précision avec ce fichier (draft FP4 flat vs gate/up Q4_K —
  « needs requantizing » selon la carte agentionai). Le head MTP-Q8_0
  (3.85 Go, téléchargé dans mtp/) est le seul candidat ; sa dernière
  validation date du target ROCmFP4-FAST (28.1→30.3 t/s, accept 0.587) —
  à retester sur imatrix dans un second temps. Le champ last_mtp_model de
  l'instance 2 est pré-rempli avec ce head pour faciliter ce test.

  Après validation chez l'utilisateur : SUPPRIMER
  ~/models/unsloth/Qwen3.8-Flash-Next-UD-IQ3_XXS (77 Go) — volontairement
  PAS fait par ce script (le modèle reste en alternative jusqu'au feu vert).

Ce que le script fait sur ~/.config/rocmfp4-manager/settings.json :
  1. Sauvegarde settings.json → settings.json.bak-<timestamp>
  2. rocmfpx_profiles["qwen4exp"] : complète cmake_flags (Vulkan) — sans
     eux le bouton « Install » du manager échoue ; label mis à jour.
  3. model_settings du fichier ple16 : Vulkan1 (backend + device),
     -ngl 99, ctx 32768, -b 8192 / -ub 2048, KV q8_0, MTP off,
     profil qwen4exp, port 1414.
  4. model_advanced_args : reasoning (deepseek) + échantillonnage de la
     famille, SANS token VAR=VALEUR (ROCBLAS = ROCm/HIP uniquement),
     SANS -t (le fork corrige l'offload CPU upstream).
  5. Instance 2 : last_model = fichier ple16, last_mtp_model = head
     MTP-Q8_0 (pré-rempli), last_draft_model vidé.
  6. NE touche PAS aux profils UD-IQ3_XXS / STRIX_LEAN (alternatives).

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
MODEL_DIR = Path.home() / "models" / "agentionai" / "Qwen3.8-Flash-Next-ROCmFP4-FAST-imatrix"
MODEL_NAME = "Qwen3.8-Flash-Next-ROCmFP4-FAST-imatrix-v2-ple16.gguf"
MODEL_PATH = MODEL_DIR / MODEL_NAME
MTP_HEAD = MODEL_DIR / "mtp" / "Qwen3.8-Flash-Next-MTP-Q8_0.gguf"

# --- Profil runtime : fork Vulkan LaurentZuijdwijk (clone local déjà fait,
#     buildé et mis à jour sur 510155c le 30/08) ---
QWEN4EXP_PROFILE = {
    "repo_url": "https://github.com/LaurentZuijdwijk/llama.cpp.git",
    "branch": "vulkan/qwen4exp-rocmfpx",
    "build_dir": "build",
    "label": "qwen4exp (llama.cpp Vulkan fork, ROCmFP4 + MTP)",
    # Obligatoire pour que le bouton « Install » du manager puisse rebuild :
    # sans cmake_flags ni build_script, build() échoue.
    "cmake_flags": [
        "-DGGML_VULKAN=ON",
        "-DCMAKE_BUILD_TYPE=Release",
    ],
}

# --- Profil du modèle imatrix v2 (ple16) ---
# Valeurs : commande de la carte agentionai (-ngl 99 -c 32768) + règle
# « never use bf16 KV » + -b/-ub de la config validée de la v2.
# device = Vulkan1 (8060S) : Vulkan0 est la RTX 5090 OCuLink, inutilisable
# avec les types ROCmFP4 (AMD gfx1151 only).
# MTP off au départ (head 4-bit mismatched ; head Q8_0 à retester ensuite).
OVERRIDES_IMATRIX = {
    "backend": "Vulkan1",
    "device": "Vulkan1",
    "context_size": 32768,
    "batch_size": 8192,
    "ubatch_size": 2048,
    "gpu_layers": 99,
    "cache_type_k": "q8_0",
    "cache_type_v": "q8_0",
    "flash_attn": False,      # la carte ne passe pas -fa ; attention QSA custom
    "no_kv_unified": False,
    "mtp_enabled": False,
    "mtp_ngram": False,
    "mtp_n_max": 3,           # prêt si on active le head Q8_0 (mesure agentionai : n_max 3 = 32.4 t/s sur FAST)
    "mtp_p_min": 0.60,
    "mtp_p_split": 0.10,
    "rocmfpx_active_profile": "qwen4exp",
    "port": 1414,
}

# Args avancés : SANS token VAR=VALEUR (ROCBLAS_USE_HIPBLASLT = ROCm/HIP,
# inutile sur le build Vulkan ; le manager patché saurait l'extraire
# quand même, mais on n'a pas à le passer), SANS -t (l'offload CPU de
# l'indexeur est corrigé dans 510155c), reasoning + échantillonnage
# identiques à la config validée de la v2.
NEW_ADVANCED_IMATRIX = ("--reasoning-format deepseek --reasoning-budget 32768 "
                        "--temp 0.6 --top-p 0.95 --top-k 20 --min-p 0 "
                        "--presence-penalty 1.0 --repeat-penalty 1.05 "
                        "--repeat-last-n 256 --no-webui")

# Base de repli si aucune entrée model_settings pré-existante pour ce modèle.
FALLBACK_BASE = {
    "backend": "Vulkan1", "device": "Vulkan1", "context_size": 32768,
    "batch_size": 8192, "ubatch_size": 2048, "gpu_layers": 99,
    "flash_attn": False, "no_kv_unified": False,
    "env_hsa_override_gfx": False, "env_unified_memory": False,
    "env_prepend_ld_library_path": False, "parallel": 1,
    "cache_type_k": "q8_0", "cache_type_v": "q8_0",
    "mtp_enabled": False, "mtp_ngram": False,
    "mtp_n_max": 3, "mtp_p_min": 0.60, "mtp_p_split": 0.10,
    "devices": "", "split_mode": "none", "tensor_split": "",
    "main_gpu": 5, "mmproj_device": "",
    "ninfer_kv_capacity": "auto", "ninfer_kv_dtype": "bf16",
    "ninfer_max_concurrency": 2, "ninfer_spec": "ngram",
    "ninfer_draft_tokens": 3, "ninfer_lm_head_draft": True,
    "ninfer_vision": False, "ninfer_model_id": "",
    "rocmfpx_active_profile": "qwen4exp", "port": 1414,
    "ninfer_variant": "5090",
}


def manager_running() -> bool:
    """Le manager (src/main.py) doit être FERMÉ avant d'éditer la config."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().decode(errors="replace")
        except OSError:
            continue
        if "main.py" in cmd and "ROCmFP4-Manager" in cmd:
            print(f"ERREUR : le manager tourne encore (pid {pid}) : {cmd!r}")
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
            print(f"NOTE (dry-run) : modèle pas encore téléchargé : {MODEL_PATH}")
        else:
            sys.exit(f"ERREUR : modèle introuvable : {MODEL_PATH}\n"
                     f"Le téléchargement est-il terminé ? (hf_hub_download, ~87 GiB)")
    elif MODEL_PATH.stat().st_size != 93_484_237_760:
        print(f"ATTENTION : taille du modèle = {MODEL_PATH.stat().st_size} "
              f"(attendu 93 484 237 760) — le téléchargement est-il complet ?")
    if not MTP_HEAD.is_file():
        print(f"NOTE : head MTP-Q8_0 introuvable ({MTP_HEAD}) — "
              "le champ last_mtp_model pointera sur ce chemin quand même ;"
              " télécharge-le avant d'activer le MTP.")
    if not dry_run and manager_running():
        sys.exit(1)

    with open(CONFIG_PATH, encoding="utf-8") as f:
        s = json.load(f)

    ms = s.setdefault("model_settings", {})
    ma = s.setdefault("model_advanced_args", {})
    changes = []

    # --- 1. Profil ROCmFPX "qwen4exp" (complète cmake_flags + label) ---
    prof = s.setdefault("rocmfpx_profiles", {})
    cur = prof.get("qwen4exp")
    want = dict(QWEN4EXP_PROFILE)
    if not cur:
        prof["qwen4exp"] = want
        changes.append("profil rocmfpx_profiles[\"qwen4exp\"] ajouté "
                       "(clone + build déjà faits dans ~/ROCmFPX-profiles/qwen4exp @ 510155c)")
    else:
        merged = {**cur, **want}
        if merged != cur:
            prof["qwen4exp"] = merged
            changes.append("profil qwen4exp : cmake_flags (Vulkan) + label complets")

    # --- 2. model_settings du modèle imatrix v2 (ple16) ---
    base = ms.get(model_key) or dict(FALLBACK_BASE)
    new_cfg = dict(base)
    new_cfg.update(OVERRIDES_IMATRIX)
    # Build Vulkan : les variables ROCm/HIP sont inutiles.
    new_cfg["env_hsa_override_gfx"] = False
    new_cfg["env_unified_memory"] = False
    new_cfg["env_prepend_ld_library_path"] = False  # rpath CMake $ORIGIN suffit
    if ms.get(model_key) != new_cfg:
        ms[model_key] = new_cfg
        changes.append(
            f"model_settings[{model_key!r}] = profil Vulkan "
            f"(device {new_cfg['device']}, ctx {new_cfg['context_size']}, "
            f"-b {new_cfg['batch_size']} -ub {new_cfg['ubatch_size']}, -ngl {new_cfg['gpu_layers']}, "
            f"KV q8_0, MTP {'ON' if new_cfg['mtp_enabled'] else 'off'}, "
            f"profil {new_cfg['rocmfpx_active_profile']})")

    # --- 3. model_advanced_args du modèle ---
    if ma.get(model_key) != NEW_ADVANCED_IMATRIX:
        ma[model_key] = NEW_ADVANCED_IMATRIX
        changes.append(f"model_advanced_args[{model_key!r}] = {NEW_ADVANCED_IMATRIX!r}")

    # --- 4. Instance 2 : modèle imatrix + head MTP Q8_0 pré-rempli ---
    inst = s.get("instances", {})
    i2 = inst.get("2")
    if isinstance(i2, dict):
        if i2.get("last_model") != str(MODEL_PATH):
            i2["last_model"] = str(MODEL_PATH)
            changes.append(f"instance 2 : last_model = {MODEL_PATH}")
        if i2.get("last_mtp_model") != str(MTP_HEAD):
            i2["last_mtp_model"] = str(MTP_HEAD)
            changes.append(f"instance 2 : last_mtp_model = {MTP_HEAD} (head Q8_0, MTP resté off)")
        if i2.get("last_draft_model"):
            i2["last_draft_model"] = ""
            changes.append("instance 2 : last_draft_model vidé")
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
    print("Redémarre maintenant le manager : l'instance 2 est prête sur "
          "imatrix v2 ple16 (profil qwen4exp Vulkan, device Vulkan1, port 1414, MTP off).")


if __name__ == "__main__":
    main()