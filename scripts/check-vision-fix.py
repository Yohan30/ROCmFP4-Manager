#!/usr/bin/env python3
"""Vérifie que le proxy EN COURS D'EXÉCUTION sait reconstruire les images
envoyées en JSON d'octets (autrement dit : que le correctif est bien chargé).

À lancer après avoir redémarré le manager :
    venv/bin/python scripts/check-vision-fix.py

Une seule requête de test (image minuscule + 2 messages) est envoyée au proxy ;
le backend reçoit une requête normale, rien n'est modifié.
"""
import argparse
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402
from PIL import Image  # noqa: E402


def small_png() -> bytes:
    """Image de test : assez grosse pour que le texte non converti dépasse la
    limite du moteur (⇒ HTTP 400), mais minuscule une fois convertie."""
    import random

    width, height = 1280, 960
    img = Image.new("RGB", (width, height), (30, 60, 120))
    rnd = random.Random(42)
    px = img.load()
    for y in range(0, height, 3):
        for x in range(0, width, 3):
            v = rnd.randrange(256)
            px[x, y] = (v, (v * 5) % 256, (v * 11) % 256)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def payload_text(raw: bytes) -> str:
    """Texte d'un résultat d'outil tel que l'écrit l'extension VS Code."""
    obj = {"data": {str(i): b for i, b in enumerate(raw)}, "mimeType": "image/png"}
    return json.dumps(obj, separators=(",", ":"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=1413, help="port du proxy (défaut 1413)")
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    try:
        models = requests.get(f"{base}/v1/models", timeout=10).json().get("data", [])
    except Exception as exc:  # noqa: BLE001
        print(f"❌ proxy {args.port} injoignable : {exc}")
        return 2
    if not models:
        print(f"❌ aucun modèle exposé par le proxy {args.port} (instance arrêtée ?)")
        return 2
    model = models[0]["id"]

    text = payload_text(small_png())
    body = {
        "model": model,
        "max_tokens": 8,
        "messages": [
            {"role": "user", "content": "test vision"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "screenshot", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": text},
        ],
    }

    print(f"Proxy {base} — modèle « {model} »")
    print(f"Texte de test : {len(text):,} caractères (JSON d'octets, comme le client VS Code)\n")

    try:
        r = requests.post(f"{base}/v1/chat/completions", json=body, timeout=180)
    except Exception as exc:  # noqa: BLE001
        print(f"❌ requête impossible : {exc}")
        return 2

    print(f"Réponse : HTTP {r.status_code}")
    if r.status_code != 200:
        code = ""
        try:
            code = r.json().get("error", {}).get("code", "")
        except Exception:  # noqa: BLE001
            pass
        print(f"  code = {code}")
        if code == "context_length_exceeded":
            print("\n⏳ Correctif NON chargé : le proxy tourne encore avec l'ancien code.")
            print("   → Fermez le manager, relancez-le, puis redémarrez l'instance 1.")
            return 1
        return 2

    usage = r.json().get("usage", {}) or {}
    prompt_tokens = usage.get("prompt_tokens")
    print(f"  prompt_tokens = {prompt_tokens}")
    if prompt_tokens is not None and prompt_tokens < 2000:
        print(
            "\n✅ Correctif ACTIF : l'image a été reconstruite "
            f"({prompt_tokens} tokens au lieu de plusieurs centaines de milliers)."
        )
        return 0
    print("\n⚠️  Le prompt reste volumineux : relancez le manager pour charger le correctif.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
