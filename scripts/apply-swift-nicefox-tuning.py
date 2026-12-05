#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Optimise le profil « Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer »
(instance 1, port 1412) sur nicefox v2, sans toucher au binaire ni au YaRN.

Usage :
    python3 scripts/apply-swift-nicefox-tuning.py            # applique
    python3 scripts/apply-swift-nicefox-tuning.py --dry-run  # prévisualise

Changements sur ~/.config/rocmfp4-manager/settings.json :
  model_settings[profil Swift] :
    - ninfer_host_kv_mib     → 49152 (48 Go de parking KV, anti-éviction)
    - ninfer_max_concurrency → 2
  Non touché : binaire nicefox v2, nvfp4, MTP, contexte 262144, state-slots.

Sauvegarde : ~/.config/rocmfp4-manager/backups/settings.json.pre-nicefox-tuning-<ts>
Rollback :  python3 scripts/rollback-swift-gzenz.py
            (restaure le dernier backup pre-gzenz-swift / pre-nicefox-tuning
             du dossier backups/ — c'est le même profil d'origine)
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "rocmfp4-manager" / "settings.json"
BACKUP_DIR = CONFIG_PATH.parent / "backups"
PROFILE = "Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer"

CHANGES = {
    "ninfer_host_kv_mib": "49152",
    "ninfer_max_concurrency": 2,
}


def main() -> int:
    dry = "--dry-run" in sys.argv

    data = json.loads(CONFIG_PATH.read_text())
    ms = data["model_settings"].get(PROFILE)
    if ms is None:
        print(f"ERREUR : profil introuvable : {PROFILE}")
        return 1

    if dry:
        for k, v in CHANGES.items():
            print(f"  {k}: {ms.get(k, '(absent)')!r} → {v!r}")
        print("(aucun fichier modifié)")
        return 0

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup = BACKUP_DIR / \
        f"settings.json.pre-nicefox-tuning-{int(time.time())}"
    backup.write_text(CONFIG_PATH.read_text())
    print(f"Backup créé : {backup}")

    ms.update(CHANGES)
    CONFIG_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    print("OK : parking KV 48 Go + concurrence 2 (nicefox v2 inchangé).")
    print("Rollback : python3 scripts/rollback-swift-gzenz.py")
    print("Pense à redémarrer le serveur (Stop/Start instance 1).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
