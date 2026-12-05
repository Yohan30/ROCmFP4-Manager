#!/usr/bin/env python3
"""Valide la ré-extraction des images envoyées « en JSON d'octets » par les clients.

Contexte
--------
L'extension VS Code « oai-compatible-copilot » sérialise une capture reçue dans
un *résultat d'outil* avec JSON.stringify() :

    {"data":{"0":137,"1":80,...},"mimeType":"image/png"}

Le serveur tokenise alors ces octets comme du texte (≈100 000 tokens pour une
capture ⇒ ≈25 s de prefill, ressenti comme un blocage) au lieu de les encoder en
vision (≈1 000 tokens). Le proxy reconvertit ce format en partie « image_url ».

Usage
-----
  venv/bin/python scripts/test_vision_hoisting.py          # test local (hors ligne)
  venv/bin/python scripts/test_vision_hoisting.py --live   # + mesure réelle via le proxy

Le mode --live démarre un proxy temporaire sur le port 1419 (le manager et ses
instances ne sont pas touchés) et interroge l'instance 1 déjà chargée sur 1412.
"""
import argparse
import io
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from src.core import responses_adapter as ra  # noqa: E402

LIVE_PORT = 1419
BACKEND = "http://127.0.0.1:1412/v1/chat/completions"
MODEL = "qwen3.8-27b-swift"


def make_png(width: int, height: int) -> bytes:
    """PNG synthétique réaliste (bruit partiel → taille proche d'une capture)."""
    img = Image.new("RGB", (width, height), (28, 32, 40))
    rnd = random.Random(1234)
    px = img.load()
    for y in range(0, height, 3):
        for x in range(0, width, 3):
            v = rnd.randrange(256)
            px[x, y] = (v, (v * 7) % 256, (v * 13) % 256)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def client_text(raw: bytes, spaced: bool = False) -> str:
    """Texte d'un résultat d'outil tel que l'écrit l'extension cliente."""
    obj = {"data": {str(i): b for i, b in enumerate(raw)}, "mimeType": "image/png"}
    return json.dumps(obj) if spaced else json.dumps(obj, separators=(",", ":"))


def build_body(text: str) -> dict:
    return {
        "model": MODEL,
        "messages": [
            {"role": "user", "content": "analyse cette capture"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "screenshot", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": text},
        ],
        "max_tokens": 16,
    }


def check_offline(raw: bytes) -> None:
    for spaced in (False, True):
        text = client_text(raw, spaced=spaced)
        body = build_body(text)
        notes = ra.hoist_inline_images(body)
        content = body["messages"][2]["content"]
        images = (
            [p for p in content if isinstance(p, dict) and p.get("type") == "image_url"]
            if isinstance(content, list)
            else []
        )
        label = "avec espaces" if spaced else "format client exact"
        print(
            f"  [{label:19}] texte={len(text):>9,} car. → {len(images)} image(s) "
            f"| data URI={len(images[0]['image_url']['url']):,} car. "
            f"| {notes[0] if notes else 'AUCUNE CONVERSION'}"
        )
        assert len(images) == 1, f"échec de la ré-extraction ({label})"


def run_live(image: bytes) -> None:
    import requests

    plain = build_body(client_text(image))
    converted = build_body(client_text(image))  # brut : c'est le proxy qui convertit

    adapter = ra.ResponsesAdapter(
        chat_url=BACKEND,
        port=LIVE_PORT,
        host="127.0.0.1",
        loaded_model=MODEL,
        model_alias=MODEL,
    )
    adapter.start()
    time.sleep(0.5)
    if not adapter.is_running:
        print("❌ proxy de test : port %d indisponible" % LIVE_PORT)
        return

    url = f"http://127.0.0.1:{LIVE_PORT}/v1/chat/completions"
    try:
        for label, target, body in (
            ("SANS conversion (direct 1412)", BACKEND, plain),
            ("AVEC conversion (proxy 1419)", url, converted),
        ):
            t0 = time.time()
            r = requests.post(target, json=body, timeout=300)
            dt = time.time() - t0
            usage = {}
            error = ""
            try:
                payload = r.json()
                usage = payload.get("usage", {}) or {}
                if r.status_code != 200:
                    error = str(payload.get("error", {}).get("code", ""))
            except Exception:
                pass
            print(
                f"  {label:30} HTTP {r.status_code}  "
                f"prompt={usage.get('prompt_tokens')}  {dt:.1f}s  {error}"
            )
    finally:
        adapter.stop()

    print("\nJournal du proxy :")
    for line in adapter.logs:
        if "[vision]" in line or "extraite" in line:
            print("   ", line)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="mesure réelle via un proxy temporaire")
    ap.add_argument("--size", default="1920x1080", help="taille de la capture simulée (LxH)")
    args = ap.parse_args()

    width, height = (int(v) for v in args.size.lower().split("x"))
    raw = make_png(width, height)
    text = client_text(raw)
    print(f"Capture simulée : {width}x{height} PNG = {len(raw):,} octets")
    print(f"Texte envoyé tel quel par le client (JSON d'octets) : {len(text):,} caractères")
    print(f"  → soit ≈ {len(text)/3.1:,.0f} tokens si le serveur le tokenise comme du texte\n")

    print("1) Ré-extraction hors ligne")
    check_offline(raw)

    if not args.live:
        print("\n✅ Ré-extraction OK (relancer avec --live pour la mesure réelle).")
        return 0

    print(f"\n2) Mesure réelle via le proxy 1419 → instance 1 (1412), image 640x480")
    run_live(make_png(640, 480))
    print("\n✅ Terminé.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
