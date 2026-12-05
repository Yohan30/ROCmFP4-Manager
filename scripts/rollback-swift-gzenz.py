#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Rollback dédié : restaure le profil « Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer »
(instance 1, port 1412) à sa configuration nicefox d'origine (avant bascule gzenz/YaRN).

Usage :
    python3 scripts/rollback-swift-gzenz.py            # restaure
    python3 scripts/rollback-swift-gzenz.py --dry-run  # prévisualise

Ce qui est restauré :
  1. model_settings[profil Swift] → copie du backup (nicefox v2, nvfp4, MTP,
     host-kv 12288, contexte 262144, YaRN off).
  2. instances["1"]              → copie du backup (port 1412, last_model inchangé).

Le backup est créé automatiquement par scripts/apply-swift-gzenz-profile.py
avant la modification. Une sauvegarde de sécurité settings.json.bak-<ts> est
recrée avant la restauration.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "rocmfp4-manager" / "settings.json"
BACKUP_DIR = CONFIG_PATH.parent / "backups"
PROFILE = "Swift-Qwen3.8-27B-OrcaRouter-NVFP4-DFlash2.ninfer"


def find_backup() -> Path | None:
    """Dernier backup pré-appliquée (gzenz OU tuning nicefox)."""
    if not BACKUP_DIR.is_dir():
        return None
    candidates = (list(BACKUP_DIR.glob(f"settings.json.pre-gzenz-swift-*"))
                  + list(BACKUP_DIR.glob(f"settings.json.pre-nicefox-tuning-*")))
    candidates.sort(key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else None


def main() -> int:
    dry = "--dry-run" in sys.argv
    backup = find_backup()
    if backup is None:
        print(f"ERREUR : aucun backup trouvé dans {BACKUP_DIR}/ "
              f"(settings.json.pre-gzenz-swift-*)")
        print("Rien à restaurer — la config est déjà l'originale ?")
        return 1

    current = json.loads(CONFIG_PATH.read_text())
    backup_data = json.loads(backup.read_text())

    swift_backup = backup_data["model_settings"].get(PROFILE)
    if swift_backup is None:
        print(f"ERREUR : le profil {PROFILE} n'existe pas dans le backup.")
        return 1

    if dry:
        print(f"Backup source : {backup}")
        print(f"Profil restauré : {PROFILE}")
        print(json.dumps(swift_backup, indent=2, ensure_ascii=False))
        print("(aucun fichier modifié)")
        return 0

    # Sécurité : re-backup de l'état actuel avant d'écraser
    safe = CONFIG_PATH.with_name(
        f"settings.json.bak-rollback-{int(__import__('time').time())}")
    safe.write_text(json.dumps(current, indent=2, ensure_ascii=False))

    current["model_settings"][PROFILE] = swift_backup
    if "1" in backup_data.get("instances", {}):
        current.setdefault("instances", {})["1"] = \
            backup_data["instances"]["1"]
    CONFIG_PATH.write_text(json.dumps(current, indent=2, ensure_ascii=False))

    print(f"OK : profil Swift restauré depuis {backup.name}")
    print(f"     (état d'avant rollback sauvegardé : {safe.name})")
    print("Pense à redémarrer le serveur (bouton Stop/Start de l'instance 1).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
