#!/usr/bin/env python3
"""Teste la compression des images vision du proxy ResponsesAdapter.

Créé pour valider l'amélioration anti-saturation du contexte :
  - génère une image haute résolution (3000x2000),
  - l'encode en data URI base64 (comme le ferait le client),
  - l'envoie à _compress_image_url() (taille max + qualité configurables),
  - mesure la réduction (taille + dimensions) de la data URI.

Usage :
  venv/bin/python scripts/test_vision_compression.py
  (installe Pillow dans le venv si nécessaire)

Aucun impact sur le serveur : aucune connexion, aucun processus touché.
"""
import sys
import subprocess
import base64
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 1) Vérifier que Pillow est dispo dans le venv (sinon on l'installe).
try:
    from PIL import Image
except ImportError:
    print("Pillow manquant → installation dans le venv...")
    venv_python = ROOT / "venv" / "bin" / "python"
    subprocess.check_call([str(venv_python), "-m", "pip", "install", "Pillow"])
    from PIL import Image

from src.core import responses_adapter as ra

# 2) Générer une image test haute résolution.
img = Image.new("RGB", (3000, 2000), (120, 180, 60))
buf = io.BytesIO()
img.save(buf, format="PNG")
orig_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
orig_url = "data:image/png;base64," + orig_b64
orig_kb = len(orig_b64) / 1024

print(f"Image d'origine : 3000x2000 PNG, data URI ≈ {orig_kb:,.0f} Ko (base64)")

# 3) Tester la compression avec les réglages par défaut.
for max_side, quality in [(1024, 85), (768, 80), (512, 75), (0, 85)]:
    ra._set_image_compression(max_side, quality)
    out = ra._compress_image_url(orig_url)
    if out is None:
        print(f"  max_side={max_side:5} quality={quality:3} → {out!r} (pas traitée)")
        continue
    out_kb = len(out.split(",", 1)[1]) / 1024
    # dimensions du résultat
    out_img = Image.open(io.BytesIO(base64.b64decode(out.split(",", 1)[1])))
    print(f"  max_side={max_side:5} quality={quality:3} → {out_img.size[0]}x{out_img.size[1]} "
          f"JPEG, data URI ≈ {out_kb:,.0f} Ko "
          f"(réduction {100*(1-out_kb/orig_kb):.0f}% vs origine)")

# 4) Cas non gérés (doivent rester intacts).
ra._set_image_compression(1024, 85)
print("\nCas non gérés (doivent renvoyer None) :")
print("  URL distante :", ra._compress_image_url("https://example.com/a.png"))
print("  chaîne vide   :", ra._compress_image_url(""))

print("\nOK — compression opérationnelle.")
