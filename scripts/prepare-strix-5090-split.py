#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prépare une instance (la première libre, 4 sur cette machine — l'instance 3 est
Infernix, voir prepare-infernix-5090.py) : split de couches Qwen3.8-Flash-Next entre la RTX 5090
(eGPU OCuLink) et le Radeon 8060S du Strix Halo, sur un seul processus llama.cpp
backend Vulkan.

À exécuter APRÈS avoir fermé le manager (l'app réécrit settings.json pendant
qu'elle tourne).

Usage :
    python3 scripts/prepare-strix-5090-split.py            # applique
    python3 scripts/prepare-strix-5090-split.py --dry-run  # n'affiche rien de modifié

Pourquoi ce montage (2026-10-13) :
  - Un build Volkan llama.cpp énumère les DEUX GPU de la machine :
        Vulkan0 = NVIDIA GeForce RTX 5090 (32607 MiB)
        Vulkan1 = AMD Radeon 8060S (RADV STRIX_HALO, ~108 GiB de GTT)
    donc un seul processus peut répartir les couches des deux côtés avec
    --device Vulkan0,Vulkan1 --split-mode layer --tensor-split ...
  - On utilise le profil ROCmFPX "qwen4exp" (fork llama.cpp Vulkan
    « qwen4exp-rocmfpx ») car il est déjà enregistré, son binaire est compilé
    (build/bin/llama-server, RUNPATH absolu donc aucune variable LD_* requise)
    et il sait lire les GGUF standards autant que les quants ROCmFP4.
  - Quant STANDARD imposé : un quant ROCmFP4 ne peut PAS traverser un moteur
    CUDA (résultats faux, cf. HawgAuto/strix-halo-egpu-rpc-guide) ; sur le
    chemin Vulkan on reste donc sur un GGUF standard (unsloth UD-IQ3_XXS).
  - --split-mode layer (pipeline) et jamais row : en row (tensor parallèle)
    chaque couche traverse l'OCuLink x4 à chaque token.

Ce que le script fait sur ~/.config/rocmfp4-manager/settings.json :
  1. Sauvegarde settings.json -> settings.json.bak-<timestamp>
  2. Crée un dossier de LIENS dans models_path (aucune copie, aucun octet
     supplémentaire) : <models_path>/Qwen3.8-Flash-Next-UD-IQ3_XXS-SPLIT/
     avec les 3 shards renommés en « ...-SPLIT-0000N-of-00003.gguf ».
     Objectif : obtenir une CLÉ DE MODÈLE distincte. Les paramètres du manager
     sont indexés par nom de fichier (voir Config._model_key) : sans cette
     copie de noms, régler le split écraserait les réglages du même modèle
     utilisé par l'instance 2 (profil EngramHalo/HIP + MTP).
  3. Ajoute l'instance (port = premier libre, 1416 après 1412/1414) et
     pointe son last_model sur le shard 1 du dossier de liens.
  4. Écrit les paramètres par modèle du split :
       rocmfpx_active_profile = qwen4exp   (binaire Vulkan)
       devices                = Vulkan0,Vulkan1  (5090 en premier)
       split_mode             = layer
       tensor_split           = 0.30,0.70   (~25 Go sur la 5090, le reste en GTT)
       main_gpu               = 0            (ignoré en mode layer)
       context_size           = 65536  (premier essai ; 262144 ensuite, voir plus bas)
       cache_type_k/v         = q8_0
       mtp_enabled            = False   (le sidecar MTP est propre aux forks ROCm)
       env_hsa_override_gfx / env_unified_memory = False (variables HIP/ROCm,
       sans effet sur un build Vulkan)
  5. Args avancés du split : échantillonnage de la famille, sans les tokens
     HIP (ROCBLAS_USE_HIPBLASLT) ni -t 4 propres au profil EngramHalo.

Réglages à ajuster selon le premier chargement (Server tab → cette instance) :
  - tensor_split : la fraction change la taille du modèle sur la 5090. Elle a
    31,8 Go libres ; 0.30 ≈ 25 Go de poids + son KV + ses buffers. En cas de
    « failed to allocate » côté Vulkan0, descendre à 0.26,0.74.
  - context_size : passer à 262144 fait grossir le KV d'environ 6 Go répartis
    sur les deux GPU ; baisser alors tensor_split d'un cran si besoin.
  - La ligne de log attendue prouve le split :
      load_tensors: offloading 48 repeating layers to GPU
      load_tensors:   Vulkan0 model buffer size =  ... MiB
      load_tensors:   Vulkan1 model buffer size =  ... MiB

Résultats MESURÉS sur la machine (2026-10-13, Qwen3.8-Flash-Next UD-IQ3_XXS, 82 Go,
ctx 32768, KV q8_0, fa on, b 4096 / ub 2048, cache de shaders Vulkan chaud) :

  montage                        prefill 3k   prefill 16k   decode      mémoire
  ---------------------------    ----------   -----------   --------    -------------
  split 5090 + iGPU (ici)          568 t/s      491 t/s     24-30 t/s   VRAM 20,5 + GTT 48,4 Go
  iGPU seul (même binaire)         431 t/s      377 t/s     22-26 t/s   GTT 69 Go
  Halogen iGPU (image 0.5.6)         —          ~810 t/s    30-41 t/s   (relevés du log)
  Halogen 0.18.x (annoncé amont)  1 740 t/s    1 675 t/s    54-94 t/s   référence machine

  => Le split APPORTE un gain réel sur l'iGPU seul avec le même moteur : environ
     +30 % en prefill et +20 % en decode — la 5090 travaille vraiment (vérifié
     par nvidia-smi + mem_info_gtt_used, ratio 27/73 conforme au -ts 0.30,0.70).
     Mais le moteur Halogen, sur ce même boîtier, reste ~1,6x plus rapide en
     prefill et ~1,5x en decode : pour CE modèle, Halogen demeure le meilleur
     choix. Le goulot n'est ni l'OCuLink x4 ni le split : c'est le chemin
     Vulkan de ce fork pour Qwen4Exp.

  ATTENTION aux mesures à froid : la toute première requête d'un serveur Vulkan
  paie la compilation des pipelines (ici ~25 s de coût fixe), ce qui donne un
  faux « 56 tok/s » de prefill sur un prompt court. Prendre un prompt d'au moins
  3 000 tokens (ou ignorer la première requête) : le débit se stabilise alors
  entre 490 et 570 tok/s quel que soit la longueur.

  NB : `-dev` répété est déprécié dans llama.cpp récent (« only last value will
  be used ») : build_server_args émet désormais un seul `-dev A,B`. Sans ce
  correctif le split retombait silencieusement sur un seul GPU.

Variantes (non configurées ici) :
  - Vrai RPC (celui de HawgAuto/strix-halo-egpu-rpc-guide) : llama-server
    ROCm/HIP local + rpc-server CUDA sur la 5090, `--rpc 127.0.0.1:50052
    -ts 1,1`. C'est la piste la plus prometteuse : elle part du chemin HIP
    (celui qui fait tourner les autres modèles à ~39 tok/s sur cette machine)
    au lieu du Vulkan, et elle est documentée/benchmarkée sur un couple
    Strix Halo + eGPU NVIDIA. Demande un build CUDA+RPC (nvcc 13.4 présent) et
    des versions strictement identiques des deux côtés. Rappel mesuré par
    l'auteur : un quant ROCmFP4 traverse mal le CUDA (résultats faux) → GGUF
    standard obligatoire.
  - Les deux GPU en ROCm/HIP (pas de mixte) : impossible, le second GPU est
    NVIDIA.

Revert : supprimer les entrées `instances["3"]` et `model_settings[<clé SPLIT>]`
de settings.json, et le dossier de liens dans models_path. Idempotent : relancer
le script ne crée pas de doublons.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.utils.config import Config  # noqa: E402

# --- Source : GGUF standard (unsloth UD-IQ3_XXS, 3 shards) ---
SRC_DIR = Path.home() / "models" / "unsloth" / "Qwen3.8-Flash-Next-UD-IQ3_XXS" / "UD-IQ3_XXS"
SRC_STEM = "Qwen3.8-Flash-Next-UD-IQ3_XXS"
SHARDS = 3

# --- Dossier de liens (dans models_path pour rester visible dans l'onglet Models) ---
LINK_DIR_NAME = f"{SRC_STEM}-SPLIT"
LINK_STEM = f"{SRC_STEM}-SPLIT"
SPLIT_SHARD1 = f"{LINK_STEM}-00001-of-{SHARDS:05d}.gguf"

INSTANCE_ID = "4"   # l'instance 3 est désormais Infernix (scripts/prepare-infernix-5090.py)
INSTANCE_HOST = "127.0.0.1"

# --- Paramètres par modèle du split ---
SPLIT_SETTINGS = {
    "rocmfpx_active_profile": "qwen4exp",   # binaire Vulkan (les 2 GPU en Vulkan)
    "devices": "Vulkan0,Vulkan1",           # 5090 d'abord, iGPU Strix ensuite
    "split_mode": "layer",                  # pipeline : un seul passage OCuLink/token
    "tensor_split": "0.30,0.70",            # ~25 Go de poids sur la 5090
    "main_gpu": 0,                          # sans effet en mode layer
    "context_size": 65536,                  # premier essai (262144 ensuite)
    "batch_size": 4096,
    "ubatch_size": 2048,                    # mesuré : 56 tok/s de prefill vs 44 à ub 512
    "gpu_layers": 999,
    "flash_attn": True,
    "no_kv_unified": False,
    "parallel": 1,
    "cache_type_k": "q8_0",
    "cache_type_v": "q8_0",
    "mtp_enabled": False,                   # sidecar MTP réservé aux forks ROCm
    "mtp_ngram": False,
    "env_hsa_override_gfx": False,          # variables HIP : inutiles en Vulkan
    "env_unified_memory": False,
    "env_prepend_ld_library_path": False,    # RUNPATH absolu dans le binaire
    "mmproj_device": "",
}

SPLIT_ADVANCED_ARGS = (
    "--reasoning-format deepseek --reasoning-budget 32768 "
    "--temp 0.6 --top-p 0.95 --top-k 20 --min-p 0 "
    "--presence-penalty 1.0 --repeat-penalty 1.05 --repeat-last-n 256 "
    "--no-webui"
)


def _manager_running() -> bool:
    """Le manager réécrit settings.json : le détecter avant d'écrire."""
    try:
        out = subprocess.run(
            ["pgrep", "-af", r"src/main\.py"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any("main.py" in line and "pgrep" not in line for line in out.splitlines())


def link_dir(models_path: Path) -> Path:
    return models_path / LINK_DIR_NAME


def ensure_links(models_path: Path, dry_run: bool) -> Path:
    """Crée le dossier de liens vers les 3 shards (idempotent)."""
    dest = link_dir(models_path)
    print(f"  · dossier de liens  {dest}")
    if dry_run:
        for i in range(1, SHARDS + 1):
            print(f"      {LINK_STEM}-{i:05d}-of-{SHARDS:05d}.gguf -> {SRC_STEM}-{i:05d}-of-{SHARDS:05d}.gguf")
        return dest

    dest.mkdir(parents=True, exist_ok=True)
    for i in range(1, SHARDS + 1):
        src = SRC_DIR / f"{SRC_STEM}-{i:05d}-of-{SHARDS:05d}.gguf"
        if not src.is_file():
            raise FileNotFoundError(f"shard manquant : {src}")
        link = dest / f"{LINK_STEM}-{i:05d}-of-{SHARDS:05d}.gguf"
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(src)
        print(f"      {link.name} -> {src.name}")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description="Split 5090 + Strix Halo (Vulkan)")
    ap.add_argument("--dry-run", action="store_true", help="n'écrit rien, affiche les changements")
    args = ap.parse_args()

    cfg_path = Path.home() / ".config" / "rocmfp4-manager" / "settings.json"
    config = Config()
    models_path = Path(os.path.expanduser(str(config.get("models_path", ""))))

    print(f"Config   : {cfg_path}")
    print(f"Models   : {models_path}")
    print(f"Source   : {SRC_DIR}")
    print()

    if _manager_running():
        print("⚠  Le manager tourne : il réécrira settings.json. Ferme-le d'abord.")
        if not args.dry_run:
            return 1

    if not SRC_DIR.is_dir():
        print(f"✗ dossier source introuvable : {SRC_DIR}")
        return 1

    print("1) Liens vers les shards")
    dest = ensure_links(models_path, args.dry_run)
    model_path = str(dest / SPLIT_SHARD1)

    print()
    print(f"2) Instance {INSTANCE_ID}")
    instances = config._data.setdefault("instances", {})
    iid = INSTANCE_ID
    if iid in instances:
        print(f"  · instance {iid} existe déjà (port {instances[iid].get('port')})")
    elif args.dry_run:
        used = {int(config.instance_value(i, "port", 0)) for i in config.instance_ids()}
        port = 1414
        while port in used:
            port += 2
        print(f"  · créerait l'instance {iid} sur le port {port}")
    else:
        iid = config.add_instance()
        print(f"  · instance {iid} créée (port {config.instance_value(iid, 'port')})")

    if not args.dry_run:
        config.set_instance_value(iid, "name", "Split 5090+Strix (Vulkan)")
        config.set_instance_value(iid, "host", INSTANCE_HOST)
        config.set_instance_value(iid, "api_mode", "chat_completions")
        config.set_instance_value(iid, "last_model", model_path)
        config.set_instance_value(iid, "last_mtp_model", "")
        config.set_instance_value(iid, "last_mmproj_model", "")
        config.set_instance_value(iid, "last_draft_model", "")
        config.set_instance_value(iid, "active", False)

    print()
    print(f"3) Paramètres du modèle {SPLIT_SHARD1}")
    for k, v in SPLIT_SETTINGS.items():
        cur = config.get_model_setting(model_path, k, None)
        print(f"  · {k:28s} {cur!r} -> {v!r}")
    print(f"  · advanced_args                -> {SPLIT_ADVANCED_ARGS!r}")

    if args.dry_run:
        print("\n(dry-run : rien n'a été écrit)")
        return 0

    if cfg_path.exists():
        bak = cfg_path.with_suffix(f".json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(cfg_path, bak)
        print(f"\n  sauvegarde : {bak}")

    config.set_model_settings(model_path, SPLIT_SETTINGS)
    config.set_model_args(model_path, SPLIT_ADVANCED_ARGS)
    config.save()

    # Vérification par le code du manager lui-même : la ligne de commande réelle.
    config2 = Config()
    cmd = config2.build_server_args(model_path, "", "", instance_id=iid)
    env = config2.build_server_env("/home/Yohan/ROCmFPX-profiles/qwen4exp/build/bin/llama-server",
                                  model_path)
    print("\n=== settings.json écrit ===")
    print(f"  instance {iid} port={config2.instance_value(iid, 'port')} "
          f"last_model={Path(config2.instance_value(iid, 'last_model')).name}")
    print("\n=== commande générée par le manager ===")
    print("  llama-server " + " ".join(cmd))
    print("\n=== env notable ===")
    for k in ("HSA_OVERRIDE_GFX_VERSION", "GGML_HIP_ENABLE_UNIFIED_MEMORY",
              "GGML_VK_FORCE_MAX_BUFFER_SIZE"):
        if k in env:
            print(f"  {k}={env[k]}")
    print("\nRelance le manager, onglet Server, cette instance (port "
          f"{config2.instance_value(iid, 'port')}), puis Start.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
