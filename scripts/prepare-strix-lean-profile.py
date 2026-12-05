#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prépare le profil Qwen3.8-Flash-Next MTP (EngramHalo + UD-IQ3_XXS) dans le
manager ROCmFP4-Manager, pour être exécuté APRÈS avoir fermé le manager
(la config est sur-écrite par l'app pendant qu'elle tourne).

Usage :
    python3 scripts/prepare-strix-lean-profile.py            # applique les changements
    python3 scripts/prepare-strix-lean-profile.py --dry-run  # n'affiche que les changements

Contexte (2026-08-29) :
  Le MTP de Qwen3.8-Flash-Next sur Strix Halo n'est valide QUE sur le fork
  Aristo94/EngramHalo.cpp (branche strix-halo-qwen4exp, ROCm/HIP gfx1151) avec
  un target GGUF « standard » (le runtime n'a pas les types ROCmFP4) + le
  sidecar MTP d'EasiiX. Combo validée par l'auteur :
      -m Qwen3.8-Flash-Next-UD-IQ3_XXS-00001-of-00003.gguf
      -md mtp-Qwen3.8-Flash-Next-Q8_0.gguf
      --spec-type draft-mtp,ngram-mod --spec-draft-n-max 4 --spec-draft-p-min 0.75
  => 24.4 -> 39.3 tok/s sur code (RAM mode, ctx 32K) sur le même hardware.

  Le target ROCmFP4 STRIX_LEAN (kingjones30) reste sur le disque comme
  alternative « sans MTP » (qualité quant plus fine, décode ~20 tok/s) :
  un 2e profil de modèle + profil kingjones30 sont également préparés.

Ce que le script fait sur ~/.config/rocmfp4-manager/settings.json :
  1. Sauvegarde settings.json -> settings.json.bak-<timestamp>
  2. Profil ROCmFPX "engramhalo" (EngramHalo.cpp @ strix-halo-qwen4exp,
     clone déjà fait + buildé dans ~/ROCmFPX-profiles/engramhalo, binaire
     validé ; cmake_flags identiques au build manuel).
  3. model_settings du target UD-IQ3_XXS : ROCm0, ctx 32768, -b 8192
     (reco du README du fork) / -ub 2048, KV q8_0, MTP ACTIVÉ (n_max 4,
     p_min 0.75, p_split 0.10, ngram-mod ON), profil engramhalo.
  4. model_advanced_args du target UD : ROCBLAS_USE_HIPBLASLT=1 (token
     VAR=VALEUR → extrait par le manager patché vers l'env du serveur),
     -t 4 (reco RAM mode du README), reasoning + échantillonnage.
  5. Instance 2 : last_model = UD-IQ3_XXS shard 1, last_mtp_model =
     mtp-Qwen3.8-Flash-Next-Q8_0.gguf (EasiiX), last_draft_model vidé.
  6. Profil alternatif ROCmFP4 : model_settings + args du shard STRIX_LEAN
     (profil kingjones30) pour repasser sans MTP si besoin.
  7. Retire les entrées orphelines FAST (modèle supprimé du disque).

NB : le head converti mtp-Qwen3.8-Flash-Next-Q8_0_BLK0.gguf (bloc 0) n'est
    PAS utilisé : le loader MTP du fork EngramHalo attend le bloc 48 original
    (nextn_predict_layers=1) ; le sidecar EasiiX d'origine fait le travail.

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
UD_DIR = Path("/home/Yohan/models/unsloth/Qwen3.8-Flash-Next-UD-IQ3_XXS")
MTP_HEAD = Path("/home/Yohan/models/rocmfp4/Qwen3.8-Flash-Next-ROCmFP4-STRIX_LEAN-GGUF/mtp/mtp-Qwen3.8-Flash-Next-Q8_0.gguf")
LEANDIR = Path("/home/Yohan/models/rocmfp4/Qwen3.8-Flash-Next-ROCmFP4-STRIX_LEAN-GGUF")
FAST_KEY = "Qwen3.8-Flash-Next-ROCmFP4-FAST-00001-of-00005.gguf"

# --- Profil cible MTP (EngramHalo + UD-IQ3_XXS) ---
# Valeurs : config A « interactive » du README du fork (RAM mode, single slot)
# + flags de mesure du sidecar EasiiX.
# backend/device ROCm0 : le fork est ROCm/HIP-only ; ROCm0 = Radeon 8060S (gfx1151).
# -b 8192 / -ub 2048 : reco explicite du README (le build courant exige -ub 2048
# pour le per-block QSA bias, #27742).
# KV q8_0 : règle n°1 du README (« never use bf16 KV »).
# MTP : sidecar EasiiX + --spec-type draft-mtp,ngram-mod (mtp_ngram=True),
# n_max 4 / p_min 0.75 (le seuil garde la prose sans régression) / p_split 0.10.
# -t 4 : reco du README (mis en args avancés).
OVERRIDES_UD = {
    "backend": "ROCm0",
    "device": "ROCm0",
    "context_size": 32768,
    "batch_size": 8192,
    "ubatch_size": 2048,
    "cache_type_k": "q8_0",
    "cache_type_v": "q8_0",
    "mtp_enabled": True,
    "mtp_ngram": True,
    "mtp_n_max": 4,
    "mtp_p_min": 0.75,
    "mtp_p_split": 0.10,
    "rocmfpx_active_profile": "engramhalo",
    "port": 1414,
}

# Args avancés du target UD : -t 4 (reco RAM mode) + ROCBLAS_USE_HIPBLASLT=1
# (variable d'env : depuis le patch du 29/08, le manager extrait les tokens
# VAR=VALEUR des args avancés et les met dans l'environnement du serveur au
# lieu de la passer en ligne de commande) + reasoning (format deepseek,
# budget plafond) + échantillonnage de la famille.
# SANS -t 16/-tb (le README du fork fixe -t 4 en RAM mode), SANS -dio /
# --no-mmap / --reasoning-preserve (indisponibles ou contre-productifs),
# SANS --spec-type / --spec-draft-* (produits par mtp_enabled=True).
NEW_ADVANCED_UD = ("ROCBLAS_USE_HIPBLASLT=1 -t 4 --reasoning-format deepseek "
                   "--reasoning-budget 32768 --temp 0.6 --top-p 0.95 --top-k 20 "
                   "--min-p 0 --presence-penalty 1.0 --repeat-penalty 1.05 "
                   "--repeat-last-n 256 --no-webui")

# --- Profil alternatif ROCmFP4 (sans MTP) : kingjones30 + STRIX_LEAN ---
OVERRIDES_LEAN = {
    "backend": "ROCm0",
    "device": "ROCm0",
    "context_size": 32768,
    "batch_size": 2048,
    "ubatch_size": 2048,
    "cache_type_k": "q8_0",
    "cache_type_v": "q8_0",
    "mtp_enabled": False,
    "rocmfpx_active_profile": "kingjones30",
    "port": 1414,
}

ADVANCED_LEAN = ("-t 16 -tb 16 --reasoning-format deepseek "
                 "--reasoning-budget 32768 --temp 0.6 --top-p 0.95 --top-k 20 "
                 "--min-p 0 --presence-penalty 1.0 --repeat-penalty 1.05 "
                 "--repeat-last-n 256 --spec-type ngram-mod")

ENGRAMHALO_PROFILE = {
    "repo_url": "https://github.com/Aristo94/EngramHalo.cpp.git",
    "branch": "strix-halo-qwen4exp",
    "build_dir": "build",
    "label": "EngramHalo (llama.cpp + qwen4exp MTP, HIP gfx1151)",
    "cmake_flags": [
        "-DGGML_HIP=ON",
        "-DGPU_TARGETS=gfx1151",
        "-DGGML_NATIVE=ON",
        "-DCMAKE_BUILD_TYPE=Release",
    ],
}


def find_ud_model_path() -> str:
    """Chemin complet du shard 1 du target UD-IQ3_XXS."""
    base = UD_DIR / "UD-IQ3_XXS"
    root = UD_DIR if (UD_DIR / "Qwen3.8-Flash-Next-UD-IQ3_XXS-00001-of-00003.gguf").exists() else base
    shards = sorted(root.glob("Qwen3.8-Flash-Next-UD-IQ3_XXS-*-of-*.gguf"))
    if not shards:
        sys.exit(f"ERREUR : aucun shard UD-IQ3_XXS trouvé dans {root}\n"
                 f"Le téléchargement est-il terminé ? (log : /tmp/ud-download.log)")
    if len(shards) < 3:
        print(f"ATTENTION : seulement {len(shards)} shard(s) détecté(s) (attendu : 3) — "
              "le téléchargement est-il terminé ?")
    return str(shards[0])


def find_lean_key() -> str:
    if not LEANDIR.is_dir():
        return ""
    shards = sorted(LEANDIR.glob("Qwen3.8-Flash-Next-Q4_0-ROCmFP4-STRIX_LEAN-*-of-*.gguf"))
    return shards[0].name if shards else ""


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
    ud_model_path = find_ud_model_path()
    ud_key = Path(ud_model_path).name
    lean_key = find_lean_key()

    if not MTP_HEAD.is_file():
        sys.exit(f"ERREUR : sidecar MTP introuvable : {MTP_HEAD}")
    if not dry_run and manager_running():
        sys.exit(1)
    if not CONFIG_PATH.is_file():
        sys.exit(f"ERREUR : config introuvable : {CONFIG_PATH}")
    with open(CONFIG_PATH, encoding="utf-8") as f:
        s = json.load(f)

    ms = s.setdefault("model_settings", {})
    ma = s.setdefault("model_advanced_args", {})
    changes = []

    # --- 0. Profils ROCmFPX : engramhalo (MTP) + kingjones30 (alt ROCmFP4) ---
    prof = s.setdefault("rocmfpx_profiles", {})
    if "engramhalo" not in prof:
        prof["engramhalo"] = dict(ENGRAMHALO_PROFILE)
        changes.append("profil rocmfpx_profiles[\"engramhalo\"] ajouté "
                       "(clone + build déjà faits dans ~/ROCmFPX-profiles/engramhalo, binaire validé)")
    elif prof["engramhalo"] != ENGRAMHALO_PROFILE:
        prof["engramhalo"] = dict(ENGRAMHALO_PROFILE)
        changes.append("profil engramhalo : branch/build_dir/cmake_flags corrigés")
    if "kingjones30" not in prof:
        prof["kingjones30"] = {
            "repo_url": "https://github.com/kingjones30/ROCmFPX.git",
            "branch": "main",
            "build_dir": "build",
            "label": "ROCmFPX + qwen4exp (HIP gfx1151, fork kingjones30, sans MTP)",
        }
        changes.append("profil rocmfpx_profiles[\"kingjones30\"] ajouté (alternative sans MTP)")

    # --- 1. model_settings target UD-IQ3_XXS (profil principal MTP) ---
    fast_cfg = ms.get(FAST_KEY)
    if not fast_cfg:
        # Pas de profil FAST (déjà nettoyé ?) -> valeurs de repli sûres.
        fast_cfg = {
            "backend": "Vulkan1", "device": "Vulkan1", "context_size": 65536,
            "batch_size": 8192, "ubatch_size": 4096, "gpu_layers": 999,
            "flash_attn": True, "no_kv_unified": False,
            "env_hsa_override_gfx": True, "env_unified_memory": True,
            "env_prepend_ld_library_path": False, "parallel": 1,
            "cache_type_k": "q8_0", "cache_type_v": "q8_0",
            "mtp_enabled": False, "mtp_ngram": False,
            "mtp_n_max": 4, "mtp_p_min": 0.55, "mtp_p_split": 0.10,
            "devices": "", "split_mode": "none", "tensor_split": "",
            "main_gpu": 5, "mmproj_device": "",
            "ninfer_kv_capacity": "auto", "ninfer_kv_dtype": "bf16",
            "ninfer_max_concurrency": 2, "ninfer_spec": "ngram",
            "ninfer_draft_tokens": 3, "ninfer_lm_head_draft": True,
            "ninfer_vision": False, "ninfer_model_id": "",
            "rocmfpx_active_profile": "charlie-main", "port": 1414,
            "ninfer_variant": "5090",
        }
        print("NOTE : profil FAST introuvable, valeurs de repli utilisées.")
    new_cfg = dict(fast_cfg)
    new_cfg.update(OVERRIDES_UD)
    # Le fork EngramHalo n'a pas d'op ROCmFP4 : le forcer bien sur ROCm.
    new_cfg["flash_attn"] = True
    new_cfg["env_hsa_override_gfx"] = True
    new_cfg["env_unified_memory"] = True
    new_cfg["env_prepend_ld_library_path"] = False  # le .so hip du build est auto-local
    if ms.get(ud_key) != new_cfg:
        ms[ud_key] = new_cfg
        changes.append(
            f"model_settings[{ud_key!r}] = profil MTP "
            f"(ctx {new_cfg['context_size']}, -b {new_cfg['batch_size']} -ub {new_cfg['ubatch_size']}, "
            f"KV q8_0, MTP ACTIVÉ n_max={new_cfg['mtp_n_max']} p_min={new_cfg['mtp_p_min']} "
            f"ngram-mod, profil {new_cfg['rocmfpx_active_profile']})")

    # --- 2. model_advanced_args target UD ---
    if ma.get(ud_key) != NEW_ADVANCED_UD:
        ma[ud_key] = NEW_ADVANCED_UD
        changes.append(f"model_advanced_args[{ud_key!r}] = {NEW_ADVANCED_UD!r}")

    # --- 3. Instance 2 : target UD + sidecar MTP EasiiX ---
    inst = s.get("instances", {})
    i2 = inst.get("2")
    if isinstance(i2, dict):
        if i2.get("last_model") != ud_model_path:
            i2["last_model"] = ud_model_path
            changes.append(f"instance 2 : last_model = {ud_model_path}")
        if i2.get("last_mtp_model") != str(MTP_HEAD):
            i2["last_mtp_model"] = str(MTP_HEAD)
            changes.append(f"instance 2 : last_mtp_model = {MTP_HEAD}")
        if i2.get("last_draft_model"):
            i2["last_draft_model"] = ""
            changes.append("instance 2 : last_draft_model vidé")
    else:
        print("ATTENTION : instance 2 introuvable, ignorée.")

    # --- 4. Profil alternatif ROCmFP4 STRIX_LEAN (sans MTP) ---
    if lean_key:
        lean_cfg = dict(fast_cfg)
        lean_cfg.update(OVERRIDES_LEAN)
        if ms.get(lean_key) != lean_cfg:
            ms[lean_key] = lean_cfg
            changes.append(
                f"model_settings[{lean_key!r}] = profil ROCmFP4 sans MTP "
                f"(profil {lean_cfg['rocmfpx_active_profile']}, args ngram-mod) — alternative")
        if ma.get(lean_key) != ADVANCED_LEAN:
            ma[lean_key] = ADVANCED_LEAN
            changes.append(f"model_advanced_args[{lean_key!r}] = args ngram-mod (alt ROCmFP4)")

    # --- 5. Nettoyage des entrées orphelines FAST (modèle supprimé du disque) ---
    if FAST_KEY in ms:
        del ms[FAST_KEY]
        changes.append(f"retiré model_settings[{FAST_KEY!r}] (modèle supprimé du disque)")
    if FAST_KEY in ma:
        del ma[FAST_KEY]
        changes.append(f"retiré model_advanced_args[{FAST_KEY!r}] (modèle supprimé du disque)")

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
          "UD-IQ3_XXS + MTP (sidecar EasiiX, profil engramhalo, port 1414).")


if __name__ == "__main__":
    main()