#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bascule le profil « Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer »
(instance 1, port 1412) du binaire nicefox v2 vers le fork gzenz avec
extension de contexte YaRN (~512k tokens).

Usage :
    python3 scripts/apply-swift-gzenz-profile.py            # applique
    python3 scripts/apply-swift-gzenz-profile.py --dry-run  # prévisualise

Changements sur ~/.config/rocmfp4-manager/settings.json :
  model_settings[profil Swift] :
    - ninfer_binary            → ~/ninfer-gzenz/build/apps/ninfer-serve
                                 (doit être la build patchée : détection du
                                  profil Qwen38Nvfp4 + ignore des objets dflash2/*)
    - ninfer_rope_scaling_factor → 1.45 (YaRN, valeurs validées sur la carte)
    - context_size             → 380000 (KV auto ≈ 420k tokens, marge ~1 Go)
    - ninfer_host_kv_mib       → 49152 (48 Go de parking KV)
    - ninfer_max_concurrency   → 2
  Non touché : spec mtp, draft-tokens 4, lm-head-draft, vision, nvfp4,
  state-slots, pending-timeout, default-max-tokens.

Côté client : contexte par session ≈ 370000-380000, 2 sessions max.

Sauvegarde : ~/.config/rocmfp4-manager/backups/settings.json.pre-gzenz-swift-<ts>
Rollback :  python3 scripts/rollback-swift-gzenz.py
Puis : redémarrer le serveur (bouton Stop/Start de l'instance 1).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "rocmfp4-manager" / "settings.json"
BACKUP_DIR = CONFIG_PATH.parent / "backups"
PROFILE = "Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer"
GZENZ_BINARY = Path.home() / "ninfer-gzenz" / "build" / "apps" / "ninfer-serve"

CHANGES = {
    "ninfer_binary": str(GZENZ_BINARY),
    "ninfer_rope_scaling_factor": "1.45",
    "context_size": 380000,
    "ninfer_host_kv_mib": "49152",
    "ninfer_max_concurrency": 2,
}


def main() -> int:
    dry = "--dry-run" in sys.argv

    if not GZENZ_BINARY.is_file():
        print(f"ERREUR : binaire gzenz introuvable : {GZENZ_BINARY}")
        return 1

    data = json.loads(CONFIG_PATH.read_text())
    ms = data["model_settings"].get(PROFILE)
    if ms is None:
        print(f"ERREUR : profil introuvable dans settings.json : {PROFILE}")
        return 1

    if dry:
        print(f"Profil : {PROFILE}")
        for k, v in CHANGES.items():
            print(f"  {k}: {ms.get(k, '(absent)')!r} → {v!r}")
        print("(aucun fichier modifié)")
        return 0

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup = BACKUP_DIR / \
        f"settings.json.pre-gzenz-swift-{int(time.time())}"
    backup.write_text(CONFIG_PATH.read_text())
    print(f"Backup créé : {backup}")

    ms.update(CHANGES)
    CONFIG_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    print("OK : profil Swift basculé sur gzenz + YaRN 1.45 (ctx 380000, "
          "host-kv 48 Go, concurrence 2).")
    print("Rollback : python3 scripts/rollback-swift-gzenz.py")
    print("Pense à redémarrer le serveur (bouton Stop/Start de l'instance 1).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
