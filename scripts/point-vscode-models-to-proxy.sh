#!/usr/bin/env bash
# Pointe les modèles VS Code (oaicopilot) du port backend (1412) vers le proxy (1413).
#
# Pourquoi : les captures d'écran envoyées par le client arrivent chez le backend
# sous forme de TEXTE base64 (~90 000 tokens pour une seule image => +25 s de
# prefill, ce qui ressemble à un blocage). Le proxy les reconvertit en véritables
# parties "image_url" (puis les compresse) => ~700 tokens.
#
# Sans ce changement, VS Code interroge ninfer directement sur 1412 et le
# contexte explose. Avec ce changement, tout passe par le proxy sur 1413.
#
# Réversible : un backup horodaté de settings.json est créé à chaque exécution.
set -uo pipefail

SETTINGS="${HOME}/.config/Code/User/settings.json"
OLD="http://localhost:1412/v1"
NEW="http://localhost:1413/v1"

[ -f "$SETTINGS" ] || { echo "❌ introuvable : $SETTINGS"; exit 1; }

TS="$(date +%Y%m%d-%H%M%S)"
BACKUP="${SETTINGS}.bak-${TS}"
cp -a "$SETTINGS" "$BACKUP"
echo "✅ Backup : $BACKUP"

python3 - "$SETTINGS" "$OLD" "$NEW" <<'PY'
import json, re, sys

path, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(path, encoding="utf-8").read().splitlines(keepends=True)

inside = False
changed = 0
out = []
for line in lines:
    if '"oaicopilot.models"' in line:
        inside = True
    elif inside and line.strip() == "],":
        inside = False
    if inside and old in line:
        line = line.replace(old, new)
        changed += 1
    out.append(line)

if changed == 0:
    print("ℹ️  aucune occurrence de %s dans oaicopilot.models (déjà fait ?)" % old)
    sys.exit(0)

new_text = "".join(out)

# le fichier est du JSON pur (pas de commentaires) : on refuse d'écrire du JSON cassé
stripped = re.sub(r"(?m)^\s*//.*$", "", new_text)
try:
    json.loads(stripped)
except Exception as exc:                                  # noqa: BLE001
    print("❌ JSON invalide après modification (%s) — rien n'a été écrit" % exc)
    sys.exit(1)

with open(path, "w", encoding="utf-8") as fh:
    fh.write(new_text)

print("✅ %d entrée(s) redirigée(s) : %s -> %s" % (changed, old, new))
PY

echo
echo "=== bloc oaicopilot.models après modification ==="
sed -n '1,30p' "$SETTINGS"
echo
echo "=== vérification du proxy (1413) ==="
curl -s -m 5 http://127.0.0.1:1413/v1/models | head -c 300
echo
echo
echo "➡️  Rechargez la fenêtre VS Code pour appliquer : Ctrl+Shift+P → \"Developer: Reload Window\""
