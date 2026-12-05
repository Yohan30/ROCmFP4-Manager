#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prépare le profil Qwen3.8-Flash-Next ROCmFP4 STRIX_LEAN dans le manager
ROCmFP4-Manager, pour être exécuté APRÈS avoir fermé le manager
(la config est sur-écrite par l'app pendant qu'elle tourne).

Usage :
    python3 scripts/prepare-strix-lean-profile.py            # applique les changements
    python3 scripts/prepare-strix-lean-profile.py --dry-run  # n'affiche que les changements

Ce que le script fait sur ~/.config/rocmfp4-manager/settings.json :
  1. Sauvegarde settings.json -> settings.json.bak-<timestamp>
  2. Enregistre le profil ROCmFPX "kingjones30" (fork kingjones30/ROCmFPX,
     build_dir "build" -> binaire ~/ROCmFPX-profiles/kingjones30/build/bin/llama-server).
  3. Ajoute model_settings["<shard1 STRIX_LEAN>.gguf"] : copie du profil FAST
     avec cache K/V q8_0 (reco carte du modèle), MTP DÉSACTIVÉ
     (le fork kingjones30 ne lit pas nextn_predict_layers pour qwen4exp :
     le contexte MTP échoue au chargement — vérifié empiriquement),
     et rocmfpx_active_profile "kingjones30"
     (build HIP gfx1151 — le build Vulkan qwen4exp OOMe sur ce modèle 98,5 Go :
     la table PLE 51B est dupliquée en RAM hôte).
  4. Ajoute model_advanced_args : args FAST SANS -dio (direct I/O = OOM-kill
     garanti sur un modèle de 98,5 Go — la table PLE doit rester en page cache),
     SANS --no-mmap / --reasoning-preserve (absents du build HIP), avec
     --spec-type ngram-mod (spéculatif n-gram, le seul spec supporté utilement
     par ce runtime sur qwen4exp) ; tout --spec-draft-*/--spec-type issu du
     profil FAST est retiré.
  5. Instance 2 : last_model pointé sur STRIX_LEAN ; last_mtp_model /
     last_draft_model vidés (aucun head draft n'est utilisable par ce runtime).
  6. Retire les entrées orphelines du modèle FAST (supprimé du disque).

NB : le head MTP converti (mtp/mtp-Qwen3.8-Flash-Next-Q8_0_BLK0.gguf) est
    conservé sur le disque pour un runtime futur qui lirait
    nextn_predict_layers sur qwen4exp — il n'est référencé nulle part ici.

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
MODEL_DIR = Path("/home/Yohan/models/rocmfp4/Qwen3.8-Flash-Next-ROCmFP4-STRIX_LEAN-GGUF")
FAST_KEY = "Qwen3.8-Flash-Next-ROCmFP4-FAST-00001-of-00005.gguf"

# Clés du profil FAST à réutiliser, avec les valeurs STRIX_LEAN qui diffèrent.
# (valeurs par défaut publiées par la carte du modèle)
# backend/device -> ROCm0 : le build kingjones30 est HIP-only (GGML_VULKAN=OFF),
# les ops PLE ne tournent sur GPU que via HIP (le build Vulkan les déportait sur
# la RAM hôte et faisait OOM la machine).
# context/batch/ubatch -> valeurs par défaut de la carte du modèle (ligne
# « -fa on -ctk q8_0 -ctv q8_0 -c 32768 -ub 2048 ») ; la carte publie aussi des
# chiffres valides à 65k/131k/262k si on veut plus de contexte.
# mtp_enabled False : le fork kingjones30 ne charge jamais
# qwen4exp.nextn_predict_layers (qwen4exp.cpp n'a pas de get_key dessus) =>
# « context type MTP requested but model doesn't contain MTP layers » ->
# échec du chargement du draft. Spéculatif ngram-mod seulement (en args avancés).
OVERRIDES = {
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


def find_strixd_key() -> str:
    """Nom du fichier du shard 1 dans le dossier de téléchargement."""
    if not MODEL_DIR.is_dir():
        sys.exit(f"ERREUR : dossier modèle introuvable : {MODEL_DIR}")
    shards = sorted(MODEL_DIR.glob("Qwen3.8-Flash-Next-Q4_0-ROCmFP4-STRIX_LEAN-*-of-*.gguf"))
    if not shards:
        shards = sorted(MODEL_DIR.glob("*00001-of-*.gguf"))
    if not shards:
        sys.exit(f"ERREUR : aucun shard trouvé dans {MODEL_DIR}")
    key = shards[0].name
    # Vérifie que les fichiers cités existent (shards complets).
    if len(shards) < 3:
        print(f"ATTENTION : seulement {len(shards)} shard(s) détecté(s) (attendu : 3) — "
              "le téléchargement est-il terminé ?")
    return key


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
    key = find_strixd_key()
    model_path = str(MODEL_DIR / key)

    if not dry_run and manager_running():
        sys.exit(1)

    if not CONFIG_PATH.is_file():
        sys.exit(f"ERREUR : config introuvable : {CONFIG_PATH}")
    with open(CONFIG_PATH, encoding="utf-8") as f:
        s = json.load(f)

    ms = s.setdefault("model_settings", {})
    ma = s.setdefault("model_advanced_args", {})
    changes = []

    # --- 0. Profil ROCmFPX kingjones30 (runtime officiel du modèle) ---
    prof = s.setdefault("rocmfpx_profiles", {})
    if "kingjones30" not in prof:
        prof["kingjones30"] = {
            "repo_url": "https://github.com/kingjones30/ROCmFPX.git",
            "branch": "main",
            "build_dir": "build",
            "label": "ROCmFPX + qwen4exp (HIP gfx1151, fork kingjones30)",
        }
        changes.append("profil rocmfpx_profiles[\"kingjones30\"] ajouté "
                       "(binaire ~/ROCmFPX-profiles/kingjones30/build/bin/llama-server)")
    elif prof["kingjones30"].get("build_dir") != "build":
        prof["kingjones30"]["build_dir"] = "build"
        changes.append("profil kingjones30 : build_dir corrigé en \"build\"")

    # --- 1. model_settings : copie du profil FAST + overrides STRIX_LEAN ---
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
            "devices": "", "split_mode": "none", "tensor_split": "",
            "main_gpu": 5, "mmproj_device": "",
            "ninfer_kv_capacity": "auto", "ninfer_kv_dtype": "bf16",
            "ninfer_max_concurrency": 2, "ninfer_spec": "ngram",
            "ninfer_draft_tokens": 3, "ninfer_lm_head_draft": True,
            "ninfer_vision": False, "ninfer_model_id": "",
            "rocmfpx_active_profile": "kingjones30", "port": 1414,
            "ninfer_variant": "5090",
        }
        print("NOTE : profil FAST introuvable, valeurs de repli utilisées.")
    new_cfg = dict(fast_cfg)
    new_cfg.update(OVERRIDES)
    if ms.get(key) != new_cfg:
        ms[key] = new_cfg
        changes.append(f"model_settings[{key!r}] = profil STRIX_LEAN "
                       f"(ctx {new_cfg['context_size']}, cache {new_cfg['cache_type_k']}/{new_cfg['cache_type_v']}, "
                       f"MTP désactivé (non supporté par kingjones30 sur qwen4exp), "
                       f"profil {new_cfg['rocmfpx_active_profile']})")

    # --- 2. model_advanced_args : args FAST SANS -dio / --no-mmap /
    #     --reasoning-preserve (indisponibles sur le build HIP kingjones30),
    #     SANS --spec-type/--spec-draft-* (aucun draft utilisable sur ce
    #     runtime) + --spec-type ngram-mod (spéculatif n-gram seul) ---
    fast_args = ma.get(FAST_KEY, "")
    drop = {"-dio", "--no-mmap", "--reasoning-preserve"}
    tokens, skip_next = [], False
    for a in fast_args.split():
        if skip_next:
            skip_next = False
            continue
        if a in drop:
            continue
        if a == "--spec-type":
            skip_next = True
            continue
        if a.startswith("--spec-draft"):
            continue
        tokens.append(a)
    new_args = " ".join(tokens)
    if not new_args:
        new_args = ("-t 16 -tb 16 --reasoning-format deepseek "
                    "--reasoning-budget 32768 --temp 0.6 --top-p 0.95 --top-k 20 "
                    "--min-p 0 --presence-penalty 1.0 --repeat-penalty 1.05 --repeat-last-n 256")
    if any(a in drop for a in new_args.split()):
        sys.exit("ERREUR : un flag interdit (-dio/--no-mmap/--reasoning-preserve) "
                 "subsiste dans les args (inattendu).")
    if "--spec-type" not in new_args.split():
        new_args += " --spec-type ngram-mod"
    if ma.get(key) != new_args:
        ma[key] = new_args
        changes.append(f"model_advanced_args[{key!r}] = {new_args!r}  "
                       "(FAST sans -dio/--no-mmap/--reasoning-preserve, + --spec-type ngram-mod)")

    # --- 3. Instance 2 : dernier modèle ; head draft vidé (MTP indisponible) ---
    inst = s.get("instances", {})
    i2 = inst.get("2")
    if isinstance(i2, dict):
        if i2.get("last_model") != model_path:
            i2["last_model"] = model_path
            changes.append(f"instance 2 : last_model = {model_path}")
        if i2.get("last_mtp_model"):
            i2["last_mtp_model"] = ""
            changes.append("instance 2 : last_mtp_model vidé (MTP non supporté par ce runtime)")
        if i2.get("last_draft_model"):
            i2["last_draft_model"] = ""
            changes.append("instance 2 : last_draft_model vidé")
    else:
        print("ATTENTION : instance 2 introuvable, ignorée.")

    # --- 4. Nettoyage des entrées orphelines FAST (modèle supprimé du disque) ---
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
    print("Redémarre maintenant le manager : le profil STRIX_LEAN est prêt sur l'instance 2.")


if __name__ == "__main__":
    main()